# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Connection greying and "pane follows step" (both inherited — see
capture_pane_message_handler.py) plus the Fluorescence Capture pane's
capture progress and outcome, the camera's exposure readback, and the
manual frame grab's saved file."""

# Standard library imports.
import json
from pathlib import Path, PurePosixPath

# Enthought library imports.
from traits.api import Instance

# Microdrop package imports.
from device_viewer.consts import CameraControlsApplied
from portable_dropbot_controller.consts import (
    FluorescenceCaptureDone,
    FluorescenceCaptureProgress,
    filter_label,
)
from portable_dropbot_protocol_controls.consts import (
    FLUORESCENCE_CAPTURE_COLUMN_ID,
    PMT_CAPTURE_COLUMN_ID,
)

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote

# Local imports.
from ..consts import MANUAL_FRAME_PROGRESS
from ..models.fluorescence_capture_model import PortableDropbotFluorescenceCaptureModel
from .capture_pane_message_handler import CapturePaneMessageHandler

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class PortableDropbotFluorescenceCaptureMessageHandler(CapturePaneMessageHandler):
    STEP_COLUMN_ID = FLUORESCENCE_CAPTURE_COLUMN_ID
    EXCLUSIVE_COLUMN_ID = PMT_CAPTURE_COLUMN_ID

    model = Instance(PortableDropbotFluorescenceCaptureModel)

    def _on_fluorescence_capture_progress_triggered(self, body):
        p = FluorescenceCaptureProgress.model_validate_json(str(body))

        self.capture_progressed(
            p.filter_position,
            f"Filter {filter_label(p.filter_position)} ({p.index + 1}/{p.total}): "
            f"{p.stage} {p.detail}".rstrip(),
        )

    def _on_fluorescence_capture_done_triggered(self, body):
        done = FluorescenceCaptureDone.model_validate_json(str(body))

        self.capture_finished(done)

        if done.final_filter_position is not None:
            self.model.sync_filter_position(done.final_filter_position)

        if done.error:
            self.model.progress = f"FAILED: {done.error}"
        elif done.ok:
            self.model.progress = f"{len(done.frames)} frame(s) saved"
        else:
            self.model.progress = "FAILED: aborted"

    # ------------------------------------------------------------------ #
    # Manual controls (device_viewer's camera topics: last segments        #
    # "controls_applied" and "media_captured")                             #
    # ------------------------------------------------------------------ #

    def _on_controls_applied_triggered(self, body):
        """Any exposure readback — the manual controls' or a
        capture's — so the pane shows what the camera actually took."""
        applied = CameraControlsApplied.model_validate_json(str(body))

        self.model.show_camera_readback(applied)

    def _on_media_captured_triggered(self, body):
        """The saved file of the manual frame grab in flight; every other
        capture's file is not ours."""
        # Read raw: MediaCaptureMessageModel wants the file to exist here,
        # and the joined portable's does not.
        captured = json.loads(str(body))

        if not self.model.finish_manual_capture(captured.get("request_id", "")):
            return

        # A capture started meanwhile has its own status on the line.
        status_is_ours = self.model.progress == MANUAL_FRAME_PROGRESS

        if is_joined_remote():
            name = PurePosixPath(captured["path"]).name

            if status_is_ours:
                self.model.progress = f"manual frame saved on the portable: {name}"

            return

        path = Path(captured["path"])
        self.model.results_directory = str(path.parent)
        self.model.add_manual_frame(path)

        if status_is_ours:
            self.model.progress = f"manual frame saved: {path.name}"
