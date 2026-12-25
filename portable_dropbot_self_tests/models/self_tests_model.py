# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Portable DropBot hub's state: the shared run tracking with the vendor
parameters, the backend-owned unsaved calibration and the board
diagnostics."""

# Enthought library imports.
from traits.api import Bool, Button, Instance, List, Property, Str, observe

# Microdrop package imports.
from self_test_hub.models.hub_model import BaseSelfTestHubModel

# Local imports.
from ..consts import UNSAVED_CALIBRATION, UNSAVED_TARE
from .consts import (
    CALIBRATION_TEST,
    CHANNELS_TEST,
    MOTORS_TEST,
    UNSAVED_PART_LABELS,
)
from .preflight_model import PreflightModel
from .run_outputs import SelfTestRunOutputs
from .self_test_parameters import SelfTestParameters
from .self_test_provider import PortableSelfTestProvider


class SelfTestHubModel(BaseSelfTestHubModel):
    """The hub state with what only the portable has: calibration parts to
    save to flash, and a diagnostics read."""

    #: The vendor's test parameters of the next run.
    parameters = Instance(SelfTestParameters, ())

    #: The pre-run checklist, with the tray, pads and test board.
    preflight = Instance(PreflightModel, ())

    #: The outputs of the tracked run, with the board diagnostics.
    outputs = Instance(SelfTestRunOutputs)

    #: The summary while an acknowledged run is stopping.
    stopping_text = (
        "Stopping: the current step finishes, then HV off and the pads go back"
    )

    #: What the restore did, when the finished message does not say.
    default_restore_note = "pads restored, HV off"

    save_calibration_button = Button("Save calibration to flash")
    diagnostics_button = Button("Board diagnostics")

    #: Backend-owned: the RAM-only calibration parts a save would keep.
    unsaved = List(Str)

    #: A save-calibration request is waiting on its reply.
    saving_calibration = Bool(False)

    #: The outcome of the last calibration save.
    calibration_status = Str()

    can_save_calibration = Property(
        Bool, observe="unsaved.items, running, saving_calibration"
    )

    #: What the RAM holds unsaved, for the line beside the save button.
    unsaved_text = Property(Str, observe="unsaved.items")

    # ------------------------------------------------------------------ #
    # Defaults and properties                                              #
    # ------------------------------------------------------------------ #

    def _provider_default(self):
        return PortableSelfTestProvider()

    def _outputs_default(self):
        return SelfTestRunOutputs(provider=self.provider)

    def _get_can_save_calibration(self):
        return bool(self.unsaved) and not self.running and not self.saving_calibration

    def _get_unsaved_text(self):
        if not self.unsaved:
            return ""

        parts = " and ".join(UNSAVED_PART_LABELS.get(p, p) for p in self.unsaved)

        return f"{parts[:1].upper()}{parts[1:]} in RAM only (until reboot)"

    @observe("parameters:motors_moves")
    def _show_motor_test_pads(self, event):
        """The motor test wants the pads up only when it moves the axes."""
        row = self._row(MOTORS_TEST)
        row.pads = self.provider.pads_label(MOTORS_TEST, moves=event.new)

    # ------------------------------------------------------------------ #
    # Requests                                                             #
    # ------------------------------------------------------------------ #

    def request_preflight(self, tests, run_all=False):
        """Tell the check whether the motor test of ``tests`` moves the axes."""
        self.preflight.motors_move = self.parameters.motor_moves(tests)

        super().request_preflight(tests, run_all)

    def request_diagnostics(self):
        """Show the Report with a diagnostics read in flight."""
        self._show_live_run()
        self.show_report()
        self.outputs.show_diagnostics(None)

    def save_calibration_request(self):
        """Request the save of the unsaved parts; return its fields."""
        self.saving_calibration = True
        self.calibration_status = "saving ..."

        return {
            "calibration": UNSAVED_CALIBRATION in self.unsaved,
            "tare": UNSAVED_TARE in self.unsaved,
        }

    # ------------------------------------------------------------------ #
    # Backend messages                                                     #
    # ------------------------------------------------------------------ #

    def apply_diag_info(self, diag_info):
        """Show a SelfTestDiagInfo after the report. Any frontend's read
        answers every frontend, so the run state is left alone."""
        self.outputs.show_diagnostics(diag_info)

    def apply_calibration_saved(self, saved):
        """Show a SelfTestCalibrationSaved and mirror a successful save into
        the results, so the regenerated report no longer says RAM only."""
        self.saving_calibration = False
        self.unsaved = list(saved.unsaved)

        if saved.error:
            self.calibration_status = f"Save FAILED: {saved.error}"

            return

        outcomes = []

        if saved.calibration_status == 0:
            outcomes.append("feedback-cap calibration saved")
            self.outputs.mark_saved(CALIBRATION_TEST, "cap_calibrate_saved")

        elif saved.calibration_status is not None:
            detail = saved.calibration_text or f"status {saved.calibration_status}"
            outcomes.append(f"feedback-cap calibration NOT saved ({detail})")

        if saved.tare_ok:
            outcomes.append("electrode tare saved")
            self.outputs.mark_saved(CHANNELS_TEST, "tare_capture", "saved")

        elif saved.tare_ok is not None:
            outcomes.append("electrode tare NOT saved (refused or no reply)")

        text = "; ".join(outcomes) or "nothing to save"
        self.calibration_status = f"{text[:1].upper()}{text[1:]}"

    # ------------------------------------------------------------------ #
    # Device hooks                                                         #
    # ------------------------------------------------------------------ #

    def _take_device_state(self, message):
        """Take the unsaved parts of a SelfTestPreflight or a
        SelfTestFinished."""
        self.unsaved = list(message.unsaved)

    def _reset_for_run(self):
        """Clear the outcome of the last calibration save."""
        self.calibration_status = ""
