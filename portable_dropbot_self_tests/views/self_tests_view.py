# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The self-test hub panel, after the vendor's self-test tab: the shared hub
view with the pads column, the vendor parameters, the board diagnostics, the
tray and pads checklist, and the calibration save. Instantiable alone
against a SelfTestHubModel (``model.edit_traits(view=self_tests_view)``)."""

# Enthought library imports.
from traitsui.api import HGroup, Item, RangeEditor, UItem, VGroup

# Microdrop package imports.
from self_test_hub.views.hub_view import build_self_tests_view

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import DoubleSpinBoxEditor, ObjectColumn

# Local imports.
from ..models.consts import (
    CALIBRATION_MAX_RAIL_PCT_BOUNDS,
    CALIBRATION_MIN_COUNTS_BOUNDS,
    CALIBRATION_REPLICATES_BOUNDS,
    CHANNELS_REPLICATES_BOUNDS,
    CHANNELS_THRESHOLD_PF_BOUNDS,
    VOLTAGE_POINTS_BOUNDS,
)
from .preflight_view import preflight_view


def build_portable_self_tests_view(
    view_id="portable_dropbot_self_tests.views.self_tests_view",
):
    """Build the hub with fresh Portable DropBot view slots."""

    pads_column = ObjectColumn(name="pads", label="Pads", editable=False)

    parameters_group = VGroup(
        Item(
            "object.parameters.voltage_points",
            label="Voltage: sweep points",
            editor=RangeEditor(
                mode="spinner",
                low=VOLTAGE_POINTS_BOUNDS[0],
                high=VOLTAGE_POINTS_BOUNDS[1],
            ),
            tooltip="Points of the 40-200 V sweep (n)",
        ),
        Item(
            "object.parameters.channels_replicates",
            label="Channels: repeats",
            editor=RangeEditor(
                mode="spinner",
                low=CHANNELS_REPLICATES_BOUNDS[0],
                high=CHANNELS_REPLICATES_BOUNDS[1],
            ),
            tooltip="Replicates of the per-channel sweep (n_reps)",
        ),
        Item(
            "object.parameters.channels_threshold_pf",
            label="Channels: active above (pF)",
            editor=DoubleSpinBoxEditor(
                low=CHANNELS_THRESHOLD_PF_BOUNDS[0],
                high=CHANNELS_THRESHOLD_PF_BOUNDS[1],
                decimals=1,
                step=0.5,
            ),
            tooltip="A channel passes when its capacitance with the all-off "
            "baseline removed is above this",
        ),
        Item(
            "object.parameters.calibration_replicates",
            label="Feedback calibration: repeats",
            editor=RangeEditor(
                mode="spinner",
                low=CALIBRATION_REPLICATES_BOUNDS[0],
                high=CALIBRATION_REPLICATES_BOUNDS[1],
            ),
            tooltip="Replicates per matrix point (n_reps)",
        ),
        Item(
            "object.parameters.calibration_min_counts",
            label="Feedback calibration: valid above (counts)",
            editor=DoubleSpinBoxEditor(
                low=CALIBRATION_MIN_COUNTS_BOUNDS[0],
                high=CALIBRATION_MIN_COUNTS_BOUNDS[1],
                decimals=0,
                step=5.0,
            ),
            tooltip="Low limit: a point whose expected signal (IQR) is below "
            "this many ADC counts is too small to resolve and is not judged",
        ),
        Item(
            "object.parameters.calibration_max_rail_pct",
            label="Feedback calibration: rail below (%)",
            editor=DoubleSpinBoxEditor(
                low=CALIBRATION_MAX_RAIL_PCT_BOUNDS[0],
                high=CALIBRATION_MAX_RAIL_PCT_BOUNDS[1],
                decimals=1,
                step=0.5,
            ),
            tooltip="High limit: a point with more than this % of its samples "
            "on an ADC rail is clipped and not judged",
        ),
        Item(
            "object.parameters.heaters_heat_step",
            label="Heaters: heat step",
            tooltip="Drive each heater that is OFF at 30 % until it rose 1 °C "
            "(at most 60 s, never past 50 °C), then switch it off. Unticked: "
            "sensors and alarms only.",
        ),
        Item(
            "object.parameters.motors_moves",
            label="Motors: short moves (AXES MOVE)",
            tooltip="Off by default. Moves PMT-Y and the filter 1 mm out and "
            "back (homed, fault-free axes, inside their soft limits) and checks "
            "arrival, stall and fault bits. The tray, magnet and pogo pads "
            "never move. Keep hands clear.",
        ),
        show_border=True,
        enabled_when="idle",
    )

    diagnostics_button = UItem(
        "diagnostics_button",
        enabled_when="idle",
        tooltip="Read the signal board's diagnostics (read-only): watchdog "
        "liveness, kernel asserts and thread stacks, shown after the report",
    )

    calibration = HGroup(
        UItem(
            "save_calibration_button",
            enabled_when="can_save_calibration",
            tooltip="Save what the last run left in RAM to the signal board's "
            "flash: the feedback-cap calibration and the electrode tare. Until "
            "then both last until reboot.",
        ),
        VGroup(
            UItem("unsaved_text", style="readonly", resizable=True),
            UItem("calibration_status", style="readonly", resizable=True),
        ),
    )

    return build_self_tests_view(
        title="Portable DropBot® Self Tests",
        intro=(
            "Load the capacitor test board, tick the tests and run. Preparation\n"
            "(the pre-flight check): the tray goes in or out as you choose there\n"
            "(always IN for the motor test and Run all) and the pogo pads press.\n"
            "Run: only the pads move, per test, with the HV off before every move.\n"
            "Cleanup: the pads go back to where they were and the HV is left off."
        ),
        abort_tooltip="Abort between steps: HV off, pads back to where they were",
        save_report_tooltip="HTML report (figures embedded, raw-data JSON beside "
        "it), or Markdown for a .md name",
        row_columns=[pads_column],
        parameters_group=parameters_group,
        run_buttons=[diagnostics_button],
        preflight_view=preflight_view,
        footer=calibration,
        footer_label="Calibration",
        view_id=view_id,
    )


self_tests_view = build_portable_self_tests_view()
