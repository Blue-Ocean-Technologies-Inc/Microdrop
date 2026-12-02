# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    Button,
    Dict,
    Enum,
    Float,
    Instance,
    Int,
    List,
    Range,
    Str,
    observe,
)

# Microdrop package imports.
from microdrop_application.helpers import is_advanced_mode
from portable_dropbot_controller.consts import (
    MOTOR_IDS,
    TEMP_CHANNEL_MAX,
    TEMP_PID_GAIN_BOUNDS,
    TEMP_PID_PERIOD_MS_BOUNDS,
)
from template_status_and_controls.base_model import BaseStatusModel

# Local imports.
from ..consts import PORTABLE_DROPBOT_IMAGE
from .heater_tune_model import HeaterTuneModel


class PortableDropbotAdvancedControlsModel(BaseStatusModel):
    """Qt-free state for the Advanced Controls pane: the power-system
    buzzer, one motor's mechanical tuning struct
    (MOTOR_PARAM_FIELDS wire order), read from the board into the
    field traits below, written back to RAM (live on the motor's next
    idle moment) and presetted to flash, and the heater PID tuning and
    auto-tune of one selected heater channel. Speeds are real µm/s on
    every firmware. Unlocked only in Advanced Mode."""

    DEFAULT_ICON_PATH = PORTABLE_DROPBOT_IMAGE

    #: Follows the Edit-menu Advanced Mode toggle (via the message
    #: handler); the controls stay hidden without it.
    advanced_mode = Bool()

    def _advanced_mode_default(self):
        return is_advanced_mode()

    # ---- Power system ------------------------------------------------
    #: Requested buzzer state, not read back from the device — the
    #: toggle shows what was last asked for. (The fan toggle lives
    #: in the main status pane's mechanism quick controls.)
    buzzer_state = Bool(
        desc="power-system buzzer state as last requested, not read back"
    )

    # ---- Motor params ------------------------------------------------
    selected_motor = Enum(
        *MOTOR_IDS, desc="motor whose params are shown; switching re-reads them"
    )

    # ---- The param struct fields, named exactly as on the wire ------
    nl_pos = Float(desc="negative soft limit (µm)")
    pl_pos = Float(desc="positive soft limit (µm)")
    round_len = Float(desc="lead per motor revolution (µm)")
    origin_offset = Float(desc="home offset (µm)")
    origin_area = Float(desc="home flag length (µm)")
    step_len = Float(desc="distance per microstep (µm)")
    motor_polarity = Int(
        desc=(
            "direction polarity, 1 = as wired, 0 = mirrored; one setting with "
            "home direction: change both together or homing runs away, and a "
            "change un-homes the axis (motor firmware 1.0.0.28+)"
        )
    )
    I_hold = Int(desc="hold current, 0–31")
    I_run = Int(desc="run current, 0–31")
    subdiv = Int(desc="microsteps per full step, a power of two up to 256")
    run_sgt = Int(desc="StallGuard threshold while running, -64 to 63")
    rst_sgt = Int(desc="StallGuard threshold while homing, -64 to 63")
    bspd = Int(
        desc=(
            "homing speed in real µm/s on every motor firmware (the board "
            "converts for firmware before layout 2.0)"
        )
    )
    rspd = Int(
        desc=(
            "default run speed in real µm/s on every motor firmware (the "
            "board converts for firmware before layout 2.0)"
        )
    )
    acc_run = Int(desc="acceleration ramp factor while running, 0–64 (0 = legacy 6)")
    acc_rst = Int(desc="acceleration ramp factor while homing, 0–64 (0 = legacy 6)")
    stealthchop = Int(
        desc="StealthChop enable, 0 or 1 (homing always runs SpreadCycle)"
    )
    home_dir = Int(
        desc=(
            "home direction: 0 = flag at the near / negative side, 1 = far / "
            "positive side; pairs with the direction polarity, and a change "
            "un-homes the axis"
        )
    )

    #: The fields the last read actually returned (each older firmware
    #: generation serves a shorter prefix) — a write sends back exactly
    #: these, and Write stays disabled until a read has succeeded.
    loaded_fields = List(Str)
    #: The values the board holds as last read or written: the baseline
    #: the home direction / polarity pairing warning compares against.
    board_values = Dict(Str, Any)
    params_loaded = Bool(False)
    #: The blob size the board served and its speed units, from the read.
    params_layout = Str("-", desc="blob size and speed units of the last read")

    read_button = Button("Read")
    write_button = Button("Write (RAM, live)")
    preset_button = Button("Preset to Flash")
    reboot_button = Button("Reboot Motor Board")
    params_status = Str("-", desc="Last read/write/preset/reboot outcome")

    # ---- Heater tuning (own heater selector: 0 = Main, 1 = Aux; the
    # Heater pane drives both at once, so the panes share no state) ------
    heater_channel = Range(
        0,
        TEMP_CHANNEL_MAX,
        0,
        mode="spinner",
        desc="heater tuned here: channel 0 is the Main heater, channel 1 the Aux",
    )

    # ---- PID tuning (chevron-collapsed) ------------------------------
    show_pid = Bool(False)
    #: The gains start empty and are filled from the board (read on connect
    #: and on a channel switch), as in the vendor UI: there is no safe
    #: default set, and Apply refuses the Kp = Ki = 0 the firmware refuses.
    pid_kp = Range(*TEMP_PID_GAIN_BOUNDS, 0.0, desc="heater PID proportional gain")
    pid_ki = Range(*TEMP_PID_GAIN_BOUNDS, 0.0, desc="heater PID integral gain")
    pid_kd = Range(*TEMP_PID_GAIN_BOUNDS, 0.0, desc="heater PID derivative gain")
    pid_period_ms = Range(
        *TEMP_PID_PERIOD_MS_BOUNDS,
        1000,
        mode="spinner",
        desc="heater PID control period (ms)",
    )
    pid_status = Str("-", desc="last PID read / apply outcome")
    read_pid_button = Button("Read PID")
    apply_pid_button = Button("Apply PID")

    # ---- Heater auto-tune (chevron-collapsed) ------------------------
    show_auto_tune = Bool(False)
    #: Tunes the selected channel; Apply writes the channel it fitted.
    heater_tune = Instance(HeaterTuneModel, ())

    @observe("connected")
    def _end_heater_tune_on_disconnect(self, event):
        # The backend ends a tune on a lost link; its done may never arrive.
        if not event.new:
            self.heater_tune.running = False
