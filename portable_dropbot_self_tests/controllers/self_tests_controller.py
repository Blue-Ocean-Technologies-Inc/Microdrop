# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Portable DropBot hub panel's controller: the shared run, pre-flight
and report actions, plus the board diagnostics, the tray and pogo pad
buttons, the calibration save and the confirm before the motor test moves
axes."""

# Enthought library imports.
from pyface.api import YES
from traits.api import observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import confirm
from portable_dropbot_controller.consts import LOCK_CHIP, move_tray_publisher
from self_test_hub.controllers.hub_controller import BaseSelfTestHubController

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Local imports.
from ..consts import SELF_TEST_DIAG_INFO_READ, self_test_save_calibration_publisher
from ..models.consts import UNSAVED_PART_LABELS

#: The vendor tab's extra confirm before the motor test moves axes.
MOTOR_MOVES_CONFIRM = (
    "The motor test will MOVE PMT-Y and the filter 1 mm out and back. "
    "Keep hands clear of the instrument. Continue?"
)


class SelfTestHubController(BaseSelfTestHubController):
    """The hub controller with the portable's own buttons."""

    def _panel_view_default(self):
        # Imported here: the plugin makes the controller in its start(),
        # before the GUI needs the panel's editors.
        from ..views.self_tests_view import self_tests_view

        return self_tests_view

    # ------------------------------------------------------------------ #
    # Run                                                                  #
    # ------------------------------------------------------------------ #

    def _confirm_run(self, tests):
        """The vendor's extra confirm when the motor test will move axes."""

        if not self.model.parameters.motor_moves(tests):
            return True

        answer = confirm(
            self._parent_control(),
            MOTOR_MOVES_CONFIRM,
            title="Self-test: motor moves",
        )

        if answer != YES:
            self.model.summary = "Self-test not started (motor moves not confirmed)"

            return False

        return True

    @observe("model:diagnostics_button")
    def _read_diagnostics(self, event):
        self.model.request_diagnostics()
        publish_message(topic=SELF_TEST_DIAG_INFO_READ, message="")

    # ------------------------------------------------------------------ #
    # Pre-flight                                                           #
    # ------------------------------------------------------------------ #

    @observe("model:preflight:tray_in_button")
    def _tray_in(self, event):
        move_tray_publisher.publish({"direction": "in", "actuate_pogos": False})

    @observe("model:preflight:tray_out_button")
    def _tray_out(self, event):
        move_tray_publisher.publish({"direction": "out", "actuate_pogos": False})

    @observe("model:preflight:pads_press_button")
    def _pads_press(self, event):
        publish_message(topic=LOCK_CHIP, message="True")

    @observe("model:preflight:pads_release_button")
    def _pads_release(self, event):
        publish_message(topic=LOCK_CHIP, message="False")

    # ------------------------------------------------------------------ #
    # Calibration                                                          #
    # ------------------------------------------------------------------ #

    @observe("model:save_calibration_button")
    def _save_calibration(self, event):
        parts = " and the ".join(
            UNSAVED_PART_LABELS.get(p, p) for p in self.model.unsaved
        )
        answer = confirm(
            self._parent_control(),
            f"Save the {parts} from the last self-test to the signal board's "
            "flash now? It replaces the saved one.",
            title="Save calibration to flash",
        )

        if answer != YES:
            return

        self_test_save_calibration_publisher.publish(
            self.model.save_calibration_request()
        )
