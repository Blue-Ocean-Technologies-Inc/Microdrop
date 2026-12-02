# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Advanced Controls pane, unlocked only in Advanced Mode (Edit
menu): the power-system buzzer, per-motor mechanical tuning laid
out like the vendor UI's Motor Params tab, and the heater PID tuning
and auto-tune of one selected channel. Params workflow: Read →
edit → Write (RAM; live on the motor's next idle moment, lost on
reboot) → Preset to Flash. A motor-board reboot is only needed for
boot-only settings: the board re-runs its boot homing after it."""

# Enthought library imports.
from traitsui.api import (
    EnumEditor,
    HGroup,
    InstanceEditor,
    Item,
    Label,
    TextEditor,
    UItem,
    VGrid,
    VGroup,
    View,
)

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    HEATER_CHANNEL_LABELS,
    TEMP_PID_GAIN_BOUNDS,
)

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import (
    DoubleSpinBoxEditor,
    IconToggleEditor,
    InPlaceToggleEditor,
)

# Local imports.
from .heater_tune_view import HeaterTuneView

locked_hint = VGroup(
    Label("Enable Advanced Mode (Edit menu) to use the advanced controls."),
    visible_when="not advanced_mode",
)

#: The home direction / polarity pairing confirm fires once per finished
#: edit (Enter or focus out), not per keystroke.
_home_pair_editor = TextEditor(auto_set=False, enter_set=True, evaluate=int)

buzzer = HGroup(
    UItem(
        "buzzer_state",
        editor=InPlaceToggleEditor(on_label="Buzzer On", off_label="Buzzer Off"),
    ),
    label="Buzzer",
    show_border=True,
)


#: Plain text fields on purpose: these are expert tuning values with
#: motor-specific magnitudes, so spinner steps would be arbitrary. Row
#: labels are the vendor UI's; the full description is each tooltip. The
#: fields older firmware does not serve are hidden.
fields = VGrid(
    Item("nl_pos", label="Neg. limit (µm)"),
    Item("pl_pos", label="Pos. limit (µm)"),
    Item("round_len", label="Lead / rev (µm)"),
    Item("origin_offset", label="Home offset (µm)"),
    Item("origin_area", label="Home flag (µm)"),
    Item("step_len", label="Step (µm/µstep)"),
    Item("motor_polarity", label="Direction (1=wired)", editor=_home_pair_editor),
    Item("I_hold", label="Hold current (0-31)"),
    Item("I_run", label="Run current (0-31)"),
    Item("subdiv", label="Microsteps"),
    Item("run_sgt", label="StallGuard, run"),
    Item("rst_sgt", label="StallGuard, home"),
    Item("bspd", label="Home speed (real µm/s)"),
    Item("rspd", label="Run speed (real µm/s)"),
    Item("acc_run", label="Accel, run", visible_when="'acc_run' in loaded_fields"),
    Item("acc_rst", label="Accel, home", visible_when="'acc_rst' in loaded_fields"),
    Item(
        "stealthchop",
        label="StealthChop (0/1)",
        visible_when="'stealthchop' in loaded_fields",
    ),
    Item(
        "home_dir",
        label="Home direction (0/1)",
        visible_when="'home_dir' in loaded_fields",
        editor=_home_pair_editor,
    ),
    enabled_when="params_loaded",
)

motor_params = VGroup(
    HGroup(
        Item("selected_motor", label="Motor"),
        UItem("read_button", tooltip="Read the selected motor's params from the board"),
        UItem(
            "write_button",
            enabled_when="params_loaded",
            tooltip="Send the edited params to the board's RAM: they apply "
            "on the motor's next idle moment and are lost on reboot unless "
            "preset to flash",
        ),
        UItem(
            "preset_button",
            enabled_when="params_loaded",
            tooltip="Save the motor's current on-board params to "
            "flash so they survive a reboot",
        ),
        UItem(
            "reboot_button",
            tooltip="Soft-reset the motor board, only needed for boot-only "
            "settings; it re-runs boot homing (all axes move)",
        ),
    ),
    fields,
    Item("params_layout", style="readonly", label="Board"),
    Item("params_status", style="readonly", label="Status"),
    Label(
        "Write is RAM-only and applies live; Preset persists to flash. "
        "Home direction and polarity change together; a change of either "
        "un-homes the axis (polarity: motor firmware 1.0.0.28+) and is "
        "refused while it moves — re-home it after the write."
    ),
    label="Motor Params",
    show_border=True,
)

#: traitsui sorts a mapping by label; the "1:" / "2:" prefixes keep Main
#: first and are stripped from what the selector shows.
HEATER_CHANNEL_CHOICES = {
    channel: f"{position}:{label}"
    for position, (channel, label) in enumerate(HEATER_CHANNEL_LABELS.items(), 1)
}

_pid_spin_box = DoubleSpinBoxEditor(
    low=TEMP_PID_GAIN_BOUNDS[0],
    high=TEMP_PID_GAIN_BOUNDS[1],
    decimals=3,
    step=0.1,
)

heater_tuning = VGroup(
    Item(
        "heater_channel",
        label="Heater",
        style="custom",
        editor=EnumEditor(values=HEATER_CHANNEL_CHOICES, cols=2),
        tooltip="Main heater (channel 0, under the chip) or Aux heater "
        "(channel 1, on the side)",
    ),
    VGroup(
        HGroup(
            UItem(
                "show_pid",
                editor=IconToggleEditor(),
                tooltip="Show or hide the heater PID tuning",
            ),
            Label("PID Tuning"),
        ),
        VGroup(
            Item("pid_kp", label="Kp", editor=_pid_spin_box),
            Item("pid_ki", label="Ki", editor=_pid_spin_box),
            Item("pid_kd", label="Kd", editor=_pid_spin_box),
            Item("pid_period_ms", label="Period (ms)"),
            HGroup(
                UItem(
                    "read_pid_button",
                    tooltip="Read the selected channel's PID settings",
                ),
                UItem(
                    "apply_pid_button",
                    tooltip="Write these PID settings to the selected "
                    "channel; gains 0–100, Kp and Ki not both 0",
                ),
            ),
            Item("pid_status", style="readonly", label="Status"),
            visible_when="show_pid",
        ),
    ),
    VGroup(
        HGroup(
            UItem(
                "show_auto_tune",
                editor=IconToggleEditor(),
                tooltip="Show or hide the heater auto-tune",
            ),
            Label("Auto-tune"),
        ),
        VGroup(
            UItem(
                "heater_tune",
                style="custom",
                editor=InstanceEditor(view=HeaterTuneView),
            ),
            visible_when="show_auto_tune",
        ),
    ),
    label="Heater Tuning",
    show_border=True,
)

controls = VGroup(
    buzzer,
    motor_params,
    heater_tuning,
    visible_when="advanced_mode",
    enabled_when="connected",
)

AdvancedControlsView = View(
    VGroup(locked_hint, controls),
    resizable=True,
    scrollable=True,
)
