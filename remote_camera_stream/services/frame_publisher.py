# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Stream the portable's camera frames to the computer joined to it (host).

The publisher is a device-viewer frame tap (``CAMERA_FRAME_TAPS``). Every
``POLL_INTERVAL_S`` its daemon thread reads whether a computer holds the
join lease and asks for the stream (``CAMERA_VIEWER_KEY``); only while both
hold is the tap ``wanted``, at the viewer's frame rate. The camera panel
hands each due frame over as a QImage into a single latest-wins slot; the
thread scales it to the viewer's width, encodes it as JPEG and adds it to
the capped ``CAMERA_FRAMES_KEY`` stream. When the stream stops, its key is
deleted. A watched camera that delivers no frame for ``CAMERA_OFF_AFTER_S``
is reported once with a status entry.
"""

# Standard library imports.
import threading
import time

# Third-party imports.
from redis.exceptions import RedisError

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    Callable,
    Float,
    HasTraits,
    Instance,
    Int,
    Property,
)

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import (
    CAMERA_FRAMES_KEY,
    CAMERA_FRAMES_MAXLEN,
    CAMERA_OFF_STATUS,
    CAMERA_VIEWER_KEY,
    CameraStreamRequest,
    frame_entry_fields,
    parse_viewer_value,
    status_entry_fields,
)
from microdrop_utils.remote_join_keys import JOIN_LEASE_KEY

# Local imports.
from ..consts import (
    CAMERA_OFF_AFTER_S,
    POLL_INTERVAL_S,
    PUBLISHER_STOP_TIMEOUT_S,
    STATS_LOG_INTERVAL_S,
)
from .jpeg_codec import JpegCodecError, encode_jpeg
from .redis_client import new_redis_client

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class CameraFramePublisher(HasTraits):
    """Encode due camera frames and add them to the stream; see the module
    docstring."""

    #: Returns a new Redis client; injectable for tests.
    client_factory = Callable(new_redis_client)

    #: Returns monotonic seconds; injectable for tests.
    clock = Callable(time.monotonic)

    #: Returns unix time (s), stamped on each frame; injectable for tests.
    wall_clock = Callable(time.time)

    #: Seconds between reads of the viewer and lease keys.
    poll_interval_s = Float(POLL_INTERVAL_S)

    #: What the watching computer asked for; None while nobody watches.
    #: Written by the publishing thread only.
    request = Instance(CameraStreamRequest)

    #: A frame is due now: read by the camera panel for every frame.
    wanted = Property(Bool)

    # --- GUI thread ----------------------------------------------------------

    #: ``clock`` time the next frame is due.
    _next_due = Float()

    #: ``clock`` time a frame was last offered.
    _last_offer = Float()

    # --- Shared, under ``_condition`` ----------------------------------------

    #: The newest offered QImage not yet encoded; None for none.
    _pending = Any()

    _condition = Instance(threading.Condition, ())

    # --- Publishing thread ---------------------------------------------------

    _thread = Instance(threading.Thread)

    _stopping = Instance(threading.Event, ())

    #: The last frame's number in this stream.
    _seq = Int()

    #: Whether the viewer was told the camera delivers nothing.
    _camera_off_sent = Bool(False)

    #: Whether a failure of each kind was logged since its last success.
    _redis_failing = Bool(False)
    _encode_failing = Bool(False)

    #: Frames and bytes sent since ``_stats_since`` (``clock`` time).
    _stats_frames = Int()
    _stats_bytes = Int()
    _stats_since = Float()

    def _get_wanted(self):
        return self.request is not None and self.clock() >= self._next_due

    # --- Public interface ----------------------------------------------------

    def start(self):
        """Start watching for a viewer, and stream while one watches."""

        if self._thread is not None and self._thread.is_alive():
            return

        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._run, name="remote-camera-publisher", daemon=True
        )
        self._thread.start()

    def stop(self):
        """Stop streaming and delete the stream."""

        if self._thread is None:
            return

        self._stopping.set()

        with self._condition:
            self._condition.notify()

        self._thread.join(PUBLISHER_STOP_TIMEOUT_S)

        if self._thread.is_alive():
            logger.warning("The camera stream publisher did not stop in time")

        self._thread = None

    def offer(self, image):
        """Take a due frame's QImage for encoding (GUI thread); it replaces
        one still waiting."""
        request = self.request

        if request is None:
            return

        now = self.clock()
        period = 1.0 / request.fps
        next_due = self._next_due + period

        # On schedule while frames keep up; from now when they fell behind.
        self._next_due = next_due if next_due > now else now + period
        self._last_offer = now

        with self._condition:
            self._pending = image
            self._condition.notify()

    def poll(self, client):
        """Follow the viewer and lease keys: start, change or stop the
        stream, and report a camera that delivers nothing."""

        try:
            pipeline = client.pipeline()
            pipeline.exists(JOIN_LEASE_KEY)
            pipeline.get(CAMERA_VIEWER_KEY)
            lease_count, viewer_value = pipeline.execute()

        except RedisError as exc:
            self._redis_failed("read whether a computer watches the camera", exc)

            return

        self._redis_succeeded()

        if not lease_count:
            self._stop_stream(client, "no computer is joined")

            return

        request = parse_viewer_value(viewer_value)

        if request is None:
            self._stop_stream(client, "the joined computer stopped watching")

            return

        self._follow_request(request)
        self._report_camera_off(client)
        self._log_stats()

    def publish_pending(self, client, timeout_s):
        """Publish the waiting frame; wait up to ``timeout_s`` for one."""

        with self._condition:
            if self._pending is None and not self._stopping.is_set():
                self._condition.wait(timeout_s)

            image, self._pending = self._pending, None

        if image is not None:
            self.publish_image(client, image)

    def publish_image(self, client, image):
        """Encode ``image`` for the viewer and add it to the stream."""
        request = self.request

        if request is None:
            return

        try:
            jpeg, size = encode_jpeg(image, request.width, request.quality)

        except JpegCodecError as exc:
            if not self._encode_failing:
                logger.error(f"Could not encode a camera frame as JPEG: {exc}")
                self._encode_failing = True

            return

        self._encode_failing = False
        self._seq += 1

        fields = frame_entry_fields(
            jpeg,
            self._seq,
            size,
            (image.width(), image.height()),
            self.wall_clock(),
        )

        if not self._add_entry(client, fields, "send a camera frame"):
            return

        if self._camera_off_sent:
            logger.info(f"Camera stream to {request.host}: frames again")
            self._camera_off_sent = False

        self._stats_frames += 1
        self._stats_bytes += len(jpeg)

    # --- Protected interface -------------------------------------------------

    def _run(self):
        client = self.client_factory()

        try:
            # A stream left by an earlier run is stale.
            self._delete_stream(client)
            next_poll = 0.0

            while not self._stopping.is_set():
                if self.clock() >= next_poll:
                    self.poll(client)
                    next_poll = self.clock() + self.poll_interval_s

                self.publish_pending(client, max(0.0, next_poll - self.clock()))

            self._stop_stream(client, "the plugin stopped")

        except Exception:
            logger.exception("The camera stream publisher stopped")

        finally:
            client.close()

    def _follow_request(self, request):
        current = self.request

        if current is None:
            logger.info(
                f"Camera stream to {request.host} started: {request.describe()}"
            )

            self._seq = 0
            self._camera_off_sent = False
            self._reset_stats()

            # Before the request: ``wanted`` reads it first.
            self._last_offer = self.clock()
            self._next_due = 0.0
            self.request = request

            return

        if (request.host, request.settings()) != (current.host, current.settings()):
            logger.info(f"Camera stream to {request.host} now {request.describe()}")

            self.request = request

    def _stop_stream(self, client, reason):
        current = self.request

        if current is None:
            return

        self.request = None

        with self._condition:
            self._pending = None

        logger.info(f"Camera stream to {current.host} stopped: {reason}")
        self._delete_stream(client)

    def _delete_stream(self, client):
        try:
            client.delete(CAMERA_FRAMES_KEY)

        except RedisError as exc:
            # Capped at a few frames, and the next stream replaces it.
            logger.warning(f"Could not delete the camera stream: {exc}")

    def _report_camera_off(self, client):
        idle_s = self.clock() - self._last_offer

        if self._camera_off_sent or idle_s < CAMERA_OFF_AFTER_S:
            return

        fields = status_entry_fields(CAMERA_OFF_STATUS)

        if self._add_entry(client, fields, "report the camera off"):
            logger.info(
                f"Camera stream to {self.request.host}: no frame for "
                f"{idle_s:.0f} s, reported '{CAMERA_OFF_STATUS}'"
            )
            self._camera_off_sent = True

    def _add_entry(self, client, fields, what):
        try:
            client.xadd(
                CAMERA_FRAMES_KEY,
                fields,
                maxlen=CAMERA_FRAMES_MAXLEN,
                approximate=False,
            )

        except RedisError as exc:
            self._redis_failed(what, exc)

            return False

        self._redis_succeeded()

        return True

    def _redis_failed(self, what, exc):
        if not self._redis_failing:
            logger.error(f"Camera stream: could not {what}: {exc}")
            self._redis_failing = True

    def _redis_succeeded(self):
        if self._redis_failing:
            logger.info("Camera stream: Redis answers again")
            self._redis_failing = False

    def _reset_stats(self):
        self._stats_frames = 0
        self._stats_bytes = 0
        self._stats_since = self.clock()

    def _log_stats(self):
        elapsed_s = self.clock() - self._stats_since

        if elapsed_s < STATS_LOG_INTERVAL_S:
            return

        frames = self._stats_frames
        frame_kb = self._stats_bytes / 1024 / frames if frames else 0.0

        logger.debug(
            f"Camera stream to {self.request.host}: {frames / elapsed_s:.1f} fps, "
            f"{frame_kb:.0f} kB/frame, "
            f"{self._stats_bytes / 1024 / elapsed_s:.0f} kB/s"
        )
        self._reset_stats()
