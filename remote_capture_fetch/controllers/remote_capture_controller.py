# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The joined computer's side of the portable's announcements.

A finished capture or recording (DEVICE_VIEWER_MEDIA_CAPTURED) or self-test
result (SELF_TEST_RESULT) of the portable's is queued for copying here; a
recording's sidecars go with it. Once a capture or recording is
complete here it is announced as a local capture is: images to the image
viewer through ``media_capture_event_model``, and both to the camera panel
(its Captures card) through ``remote_capture_state``. The portable's
recording state (DEVICE_VIEWER_RECORDING_STATE) is kept there for this
computer's record button, and its camera on/off (DEVICE_VIEWER_CAMERA_STATE)
announced there for its camera button.

DEVICE_VIEWER_MEDIA_CAPTURED is read raw: its model's path must exist,
which a portable path does not here. The same topic also carries this
computer's own captures (of a camera of its own), which are skipped.
"""

# Standard library imports.
import json
from pathlib import Path, PurePosixPath

# Third-party imports.
import dramatiq

# Enthought library imports.
from pyface.api import GUI
from traits.api import Callable, HasTraits, Instance, Str

# Microdrop package imports.
from device_viewer.consts import (
    RECORDING_OVERLAY_SIDECAR_SUFFIX,
    RECORDING_TRANSFORM_SIDECAR_SUFFIX,
    media_capture_event_model,
)
from microdrop_application.helpers import get_current_experiment_directory

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    basic_listener_actor_routine,
    generate_class_method_dramatiq_listener_actor,
    unregister_dramatiq_listener_actor,
)

# Local imports.
from ..consts import (
    LISTENER_NAME,
    MEDIA_TYPE_IMAGE,
    MEDIA_TYPE_SELF_TEST,
    MEDIA_TYPE_VIDEO,
    REMOTE_CAPTURE_REQUEST_PREFIX,
)
from ..models.fetch_status import FetchJob, FetchStatus
from ..models.remote_capture_state import RemoteCaptureState
from ..services.mirror_paths import mirror_location

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The sidecars written beside a recording before it is announced, which
#: the recording viewer reads.
RECORDING_SIDECAR_SUFFIXES = (
    RECORDING_TRANSFORM_SIDECAR_SUFFIX,
    RECORDING_OVERLAY_SIDECAR_SUFFIX,
)


class RemoteCaptureController(HasTraits):
    """Queues the portable's announced files and announces them here once
    copied."""

    #: Unique Dramatiq listener name; ACTOR_TOPIC_DICT routes to it.
    name = Str(LISTENER_NAME)

    dramatiq_listener_actor = Instance(dramatiq.Actor)

    #: The copies, as the status-bar icon shows them.
    status = Instance(FetchStatus)

    #: Shared with the camera panel.
    state = Instance(RemoteCaptureState)

    #: ``enqueue(job)`` queues a FetchJob for copying; any thread. None
    #: when the join gave no way to copy files.
    enqueue = Callable()

    #: This computer's copy of the portable's experiments folder, where
    #: Sync Remote Experiments copies them too.
    mirror_root = Instance(Path)

    #: Returns this computer's current experiment folder, named after the
    #: portable's experiment.
    experiment_folder = Callable(get_current_experiment_directory)

    def traits_init(self):
        logger.info(f"Starting message listener: {self.name!r}")
        self.dramatiq_listener_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=self.name, class_method=self.listener_actor_routine
        )

    def teardown(self):
        """Release the listener actor, so a re-loaded plugin can register
        the name again."""
        logger.info(f"Stopping message listener: {self.name!r}")
        unregister_dramatiq_listener_actor(self.name)
        self.dramatiq_listener_actor = None

    def listener_actor_routine(self, message, topic):
        return basic_listener_actor_routine(self, message, topic)

    # ------------------------------------------------ announcements

    def _on_media_captured_triggered(self, message):
        announcement = _json_object(message)
        path = str(announcement.get("path", ""))
        media_type = announcement.get("type")

        if media_type not in (MEDIA_TYPE_IMAGE, MEDIA_TYPE_VIDEO):
            logger.debug(f"Remote capture fetch: ignoring {media_type!r} {path!r}")

            return

        if not _announced_by_portable(path):
            logger.debug(f"Remote capture fetch: {path!r} is this computer's own")

            return

        logger.info(f"Remote capture fetch: portable announced {media_type} {path}")

        request_id = str(announcement.get("request_id", ""))
        pop_up = request_id.startswith(REMOTE_CAPTURE_REQUEST_PREFIX)
        job = self._job(path, media_type, pop_up=pop_up)

        if job is None:
            return

        if media_type == MEDIA_TYPE_VIDEO:
            recording = PurePosixPath(job.relative_path)

            for suffix in RECORDING_SIDECAR_SUFFIXES:
                self._queue(
                    FetchJob(
                        remote_root=job.remote_root,
                        local_root=job.local_root,
                        relative_path=str(recording.with_suffix(suffix)),
                        optional=True,
                    )
                )

        self._queue(job)

    def _on_self_test_result_triggered(self, message):
        path = str(_json_object(message).get("results_path", ""))

        if not path or not _announced_by_portable(path):
            return

        logger.info(f"Remote capture fetch: portable announced self-test {path}")

        job = self._job(path, MEDIA_TYPE_SELF_TEST)

        if job is not None:
            self._queue(job)

    def _on_recording_state_triggered(self, message):
        recording = bool(_json_object(message).get("state", False))

        GUI.invoke_later(self.set_portable_recording, recording)

    def set_portable_recording(self, recording):
        """Keep the portable's recording state for the record button."""

        if self.state.portable_recording != recording:
            logger.info(f"Remote capture fetch: portable recording {recording}")

        self.state.portable_recording = recording

    def _on_state_triggered(self, message):
        """The portable's DEVICE_VIEWER_CAMERA_STATE, for the camera button."""
        active = bool(_json_object(message).get("active", False))

        GUI.invoke_later(self._announce_portable_camera, active)

    def _announce_portable_camera(self, active):
        self.state.portable_camera_active = active

    # ------------------------------------------------ copies

    def job_finished(self, job, ok):
        """Count a finished copy; announce a complete capture or recording
        here as a local one is. GUI thread."""
        self.status.job_finished(ok)

        if not ok or job.media_type not in (MEDIA_TYPE_IMAGE, MEDIA_TYPE_VIDEO):
            return

        pop_up = job.pop_up

        if job.media_type == MEDIA_TYPE_VIDEO:
            pop_up = self.state.recording_requested
            self.state.recording_requested = False

        else:
            media_capture_event_model.captured = str(job.local_path)

        self.state.capture_fetched = {
            "path": str(job.local_path),
            "type": job.media_type,
            "pop_up": pop_up,
        }

    def _job(self, remote_path, media_type, pop_up=False):
        """Return the FetchJob of a portable file, or None (logged) when it
        has no place here."""
        experiment_name = self.experiment_folder().name

        try:
            remote_root, local_root, relative_path = mirror_location(
                remote_path, self.mirror_root, experiment_name
            )

        except ValueError as exc:
            logger.error(f"Remote capture fetch: not copying {remote_path}: {exc}")

            return None

        return FetchJob(
            remote_root=remote_root,
            local_root=local_root,
            relative_path=relative_path,
            media_type=media_type,
            pop_up=pop_up,
        )

    def _queue(self, job):

        if self.enqueue is None:
            logger.warning(
                f"Remote capture fetch: cannot copy {job.remote_path}: the join "
                "gave no file transfer"
            )

            return

        self.enqueue(job)


def _json_object(message):
    """Return ``message`` parsed as a JSON object; {} (logged) otherwise."""

    try:
        parsed = json.loads(message)

    except (TypeError, ValueError):
        logger.warning(f"Remote capture fetch: not JSON: {message!r}")

        return {}

    return parsed if isinstance(parsed, dict) else {}


def _announced_by_portable(path):
    """Whether ``path`` is a portable's file: a POSIX absolute path that is
    not a file of this computer's (whose own captures come on the same
    topic)."""
    return PurePosixPath(path).is_absolute() and not Path(path).is_file()
