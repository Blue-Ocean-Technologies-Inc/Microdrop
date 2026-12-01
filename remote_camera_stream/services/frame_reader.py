# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pull the portable's camera frames on the joined computer (client).

A daemon thread, on its own Redis client through the join's forward, keeps
``CAMERA_VIEWER_KEY`` set (refreshed every ``CAMERA_VIEWER_REFRESH_S``)
and blocks on ``XREAD`` of ``CAMERA_FRAMES_KEY`` for the entries after the
last one it took. Of each batch only the newest entry counts, so a slow
link drops frames instead of queueing them. A frame is decoded on the
thread and handed on as a QImage; a status entry, or no entry for
``FEED_STALE_S``, stops the stream's display. Stopping deletes the viewer
key, compared against this reader's own value.
"""

# Standard library imports.
import threading
import time

# Third-party imports.
from redis.exceptions import RedisError, ResponseError

# Enthought library imports.
from traits.api import Bool, Callable, Float, HasTraits, Instance, Int, Str

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import (
    CAMERA_FRAMES_KEY,
    CAMERA_FRAMES_MAXLEN,
    CAMERA_OFF_STATUS,
    CAMERA_VIEWER_KEY,
    CAMERA_VIEWER_REFRESH_S,
    CAMERA_VIEWER_TTL_S,
    CameraStreamRequest,
    parse_stream_entry,
)
from microdrop_utils.remote_join_keys import COMPARE_AND_DELETE_SCRIPT

# Local imports.
from ..consts import (
    FEED_STALE_S,
    READ_RETRY_S,
    STATS_LOG_INTERVAL_S,
    STATUS_CAMERA_OFF,
    STATUS_LINK_DOWN,
    STATUS_NO_PICTURE,
    STATUS_STREAMING,
    STATUS_WAITING,
    XREAD_BLOCK_MS,
)
from .jpeg_codec import JpegCodecError, decode_jpeg
from .redis_client import new_stream_reader_client

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The stream id that reads only entries added after the read starts.
NEW_ENTRIES_ID = "$"


class CameraFrameReader(HasTraits):
    """Ask for the portable's camera stream and pull its newest frames; see
    the module docstring."""

    #: Returns a new Redis client; injectable for tests.
    client_factory = Callable(new_stream_reader_client)

    #: Returns monotonic seconds; injectable for tests.
    clock = Callable(time.monotonic)

    #: What this computer asks the portable for; replaced on the GUI thread
    #: when the preset changes (see ``refresh_now``).
    request = Instance(CameraStreamRequest)

    #: Called on the reader thread with each new frame's QImage.
    on_frame = Callable()

    #: Called on the reader thread when frames start or stop arriving.
    on_streaming = Callable()

    #: Called on the reader thread with each new status line.
    on_status = Callable()

    #: Called on the reader thread, once, when the stream cannot work at
    #: all (the portable's Redis has no streams); the reader then stops.
    on_fatal = Callable()

    # --- Reader thread -------------------------------------------------------

    _thread = Instance(threading.Thread)

    _stopping = Instance(threading.Event, ())

    #: Whether frames are arriving, and the status line last reported.
    _streaming = Bool(False)
    _status = Str()

    #: The id of the last entry taken; NEW_ENTRIES_ID before the first.
    _last_id = Str(NEW_ENTRIES_ID)

    #: ``clock`` time of the last entry taken (or of the start).
    _last_entry = Float()

    #: ``clock`` time the viewer key is next refreshed.
    _next_refresh = Float()

    #: The viewer key value this reader last wrote; "" for none.
    _written_value = Str()

    #: Whether a failure of each kind was logged since its last success.
    _link_failing = Bool(False)
    _decode_failing = Bool(False)

    #: Frames and bytes taken since ``_stats_since`` (``clock`` time).
    _stats_frames = Int()
    _stats_bytes = Int()
    _stats_since = Float()

    # --- Public interface ----------------------------------------------------

    def start(self):
        """Ask for the stream and pull it until stopped."""

        if self._thread is not None and self._thread.is_alive():
            return

        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._run, name="remote-camera-reader", daemon=True
        )
        self._thread.start()

    def stop(self):
        """Stop pulling; the thread withdraws the request as it ends, within
        one blocked read, without the caller waiting for it."""
        self._stopping.set()
        self._thread = None

    def refresh_now(self):
        """Write the (changed) request at the next pass of the thread."""
        self._next_refresh = 0.0

    def begin(self):
        """Reset the stream state for a new run of the thread."""
        self._last_id = NEW_ENTRIES_ID
        self._last_entry = self.clock()
        self._next_refresh = 0.0
        self._streaming = False
        self._report_status(STATUS_WAITING)
        self._reset_stats()

    def read_from_new_entries(self):
        """Take only the entries added from now on: the portable's stream was
        recreated (its MicroDrop restarted), and its new ids may sort below
        the last one taken. Any thread may call it."""
        self._last_id = NEW_ENTRIES_ID

    def run_once(self, client):
        """Refresh the request when due, then take the newest entry."""

        if self.clock() >= self._next_refresh:
            self.refresh_request(client)

        self.read_once(client)

    def refresh_request(self, client):
        """Write this computer's request, expiring ``CAMERA_VIEWER_TTL_S``
        after this write."""
        value = self.request.to_value()

        try:
            client.set(CAMERA_VIEWER_KEY, value, ex=CAMERA_VIEWER_TTL_S)

        except RedisError as exc:
            self._link_failed("ask the portable for its camera", exc)

            return

        self._written_value = value
        self._next_refresh = self.clock() + CAMERA_VIEWER_REFRESH_S

    def read_once(self, client):
        """Wait up to ``XREAD_BLOCK_MS`` for entries and take the newest."""

        try:
            reply = client.xread(
                {CAMERA_FRAMES_KEY: self._last_id},
                count=CAMERA_FRAMES_MAXLEN,
                block=XREAD_BLOCK_MS,
            )

        except ResponseError as exc:
            message = f"The portable cannot stream its camera: {exc}"

            logger.error(message)
            self._stopping.set()
            self.on_fatal(message)

            return

        except RedisError as exc:
            self._link_failed("read the portable's camera stream", exc)
            self._stopping.wait(READ_RETRY_S)

            return

        self._link_succeeded()

        if reply:
            _key, entries = reply[0]
            entry_id, fields = entries[-1]

            self._last_id = (
                entry_id.decode() if isinstance(entry_id, bytes) else str(entry_id)
            )
            self._last_entry = self.clock()
            self._take_entry(parse_stream_entry(fields))

        else:
            self._check_stale()

        self._log_stats()

    def withdraw(self, client):
        """Delete the viewer key while it still holds this reader's value."""

        if not self._written_value:
            return

        try:
            release = client.register_script(COMPARE_AND_DELETE_SCRIPT)
            release(keys=[CAMERA_VIEWER_KEY], args=[self._written_value])

        except RedisError as exc:
            # It expires CAMERA_VIEWER_TTL_S after the last refresh anyway.
            logger.warning(f"Could not withdraw the camera stream request: {exc}")

        self._written_value = ""

    # --- Protected interface -------------------------------------------------

    def _run(self):
        stopping = self._stopping
        client = self.client_factory()

        try:
            self.begin()

            while not stopping.is_set():
                self.run_once(client)

            self.withdraw(client)

        except Exception:
            logger.exception("The portable camera reader stopped")

        finally:
            client.close()

    def _take_entry(self, entry):
        # A read that ends after the stop is not shown.
        if self._stopping.is_set():
            return

        if entry.status:
            status = STATUS_CAMERA_OFF if entry.status == CAMERA_OFF_STATUS else ""

            self._set_streaming(False, status or f"Portable: {entry.status}")

            return

        try:
            image = decode_jpeg(entry.jpeg)

        except JpegCodecError as exc:
            if not self._decode_failing:
                logger.error(f"Could not decode a portable camera frame: {exc}")
                self._decode_failing = True

            return

        self._decode_failing = False
        self._stats_frames += 1
        self._stats_bytes += len(entry.jpeg)

        self.on_frame(image)
        self._set_streaming(True, STATUS_STREAMING)

    def _check_stale(self):
        if self.clock() - self._last_entry < FEED_STALE_S:
            return

        # Read anew from now: the stream may have been recreated meanwhile.
        self._last_id = NEW_ENTRIES_ID
        self._set_streaming(False, STATUS_NO_PICTURE)

    def _set_streaming(self, streaming, status):
        self._report_status(status)

        if streaming == self._streaming:
            return

        self._streaming = streaming

        if streaming:
            logger.info("Portable camera stream: frames arriving")

        else:
            logger.info(f"Portable camera stream paused: {status}")

        self.on_streaming(streaming)

    def _report_status(self, status):
        if status != self._status:
            self._status = status
            self.on_status(status)

    def _link_failed(self, what, exc):
        if not self._link_failing:
            logger.error(f"Could not {what}: {exc}")
            self._link_failing = True

        self._set_streaming(False, STATUS_LINK_DOWN)

    def _link_succeeded(self):
        if self._link_failing:
            logger.info("The portable's camera stream is reachable again")
            self._link_failing = False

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
            f"Portable camera stream: {frames / elapsed_s:.1f} fps, "
            f"{frame_kb:.0f} kB/frame, "
            f"{self._stats_bytes / 1024 / elapsed_s:.0f} kB/s"
        )
        self._reset_stats()
