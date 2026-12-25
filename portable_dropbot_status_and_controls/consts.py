# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import os
from pathlib import Path

# Microdrop package imports.
from device_viewer.consts import (
    DEVICE_VIEWER_CAMERA_CONTROLS_APPLIED,
    DEVICE_VIEWER_MEDIA_CAPTURED,
    DEVICE_VIEWER_VOLUME_ESTIMATE,
    PROTOCOL_GRID_DISPLAY_STATE,
    PROTOCOL_RUNNING,
)
from microdrop_application.consts import ADVANCED_MODE_CHANGE
from pluggable_protocol_tree.consts import PROTOCOL_TREE_ROW_SELECTED
from portable_dropbot_controller.consts import (
    AUX_HEATER_CHANNEL,
    CHIP_DETECT_RULE_ANY_POGO,
    CHIP_DETECT_RULE_BOTH_POGOS,
    CHIP_DETECT_RULE_PRESENCE,
    CHIP_ENGAGE_MODE_CLASSIC,
    CHIP_ENGAGE_MODE_SMART,
    FLUORESCENCE_CAPTURE_DONE,
    FLUORESCENCE_CAPTURE_PROGRESS,
    HEATER_TUNE_APPLIED,
    HEATER_TUNE_DONE,
    HEATER_TUNE_PROGRESS,
    HEATER_TUNE_VERIFY_DONE,
    MAGNET_ENGAGE_UPDATED,
    MAIN_HEATER_CHANNEL,
    MOTOR_PARAMS_UPDATED,
    PMT_ACQUIRE_DONE,
    PMT_ADC_UPDATED,
    PMT_CAPTURE_DONE,
    PMT_CAPTURE_PROGRESS,
    PMT_SPOTS_UPDATED,
    PMT_STREAM_UPDATED,
    PORTABLE_DROPBOT_CONNECTED,
    PORTABLE_DROPBOT_DISCONNECTED,
    STATUS_UPDATED,
    TEMP_UPDATED,
)

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

#: The View-menu block every dock pane of this plugin lists under, apart
#: from the other panes (see microdrop_utils.dock_pane_toggle_groups).
VIEW_MENU_GROUP = PKG

current_folder_path = os.path.dirname(os.path.abspath(__file__))

#: Help > Tutorials page, built from resources/portable_capture.src.html.
PORTABLE_CAPTURE_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "portable_capture.html"
)

#: Placeholder device photo (a DropBot image) until the portable
#: instrument has its own.
PORTABLE_DROPBOT_IMAGE = os.path.join(
    current_folder_path, "images", "portable_dropbot.png"
)

#: Help > Tutorials page, built from resources/portable_status.src.html.
PORTABLE_STATUS_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "portable_status.html"
)

#: Portable DropBot Settings preferences: display text for each choice,
#: keyed by the backend's own values.
FAN_BOARD_LABELS = {
    "signal": "MCU board fan",
    "motor": "Motor board fans",
}
CHIP_DETECT_RULE_LABELS = {
    CHIP_DETECT_RULE_PRESENCE: "The chip sensor detects it (vendor default)",
    CHIP_DETECT_RULE_BOTH_POGOS: "Both pogo pads touching the chip (raw)",
    CHIP_DETECT_RULE_ANY_POGO: "At least one pogo pad touching the chip (raw)",
}
CHIP_ENGAGE_MODE_LABELS = {
    CHIP_ENGAGE_MODE_CLASSIC: "Classic",
    CHIP_ENGAGE_MODE_SMART: "Smart",
}
#: Magnet engage position preference until a value is read from the board
#: or entered (mm); the vendor's bench box engages at 14 mm.
DEFAULT_MAGNET_ENGAGE_MM = 14.0

#: Display Scale (Tools menu): slider bounds as a percentage of the
#: panel's native scale — below 100% the interface shrinks and more
#: panes fit. Applied only on the dialog's Apply/Reset buttons.
DISPLAY_SCALE_MIN_PERCENT = 50
DISPLAY_SCALE_MAX_PERCENT = 200
DISPLAY_SCALE_DEFAULT_PERCENT = 100

#: Each pane gets its own listener so the panes mount and unmount
#: independently.
MOTORS_LISTENER = f"{PKG}_motors_listener"
CALIBRATION_LISTENER = f"{PKG}_calibration_listener"
HEATER_LISTENER = f"{PKG}_heater_listener"
ADVANCED_CONTROLS_LISTENER = f"{PKG}_advanced_controls_listener"
PMT_CAPTURE_LISTENER = f"{PKG}_pmt_capture_listener"
FLUORESCENCE_CAPTURE_LISTENER = f"{PKG}_fluorescence_capture_listener"
#: Not a pane's: the plugin owns this listener for the whole session, so
#: the preferences tab (rebuilt on every dialog open) can show replies.
MAGNET_ENGAGE_LISTENER = f"{PKG}_magnet_engage_listener"

# Topics the actors declared by this plugin subscribe to.
ACTOR_TOPIC_DICT = {
    f"{PKG}_listener": [
        "portable_dropbot/signals/#",
        "hardware/signals/#",
        #: The readings grid's droplet readouts (volume, fill, covered area).
        DEVICE_VIEWER_VOLUME_ESTIMATE,
        PROTOCOL_RUNNING,
        PROTOCOL_GRID_DISPLAY_STATE,
        #: The connect row shows only in Advanced Mode.
        ADVANCED_MODE_CHANGE,
    ],
    MOTORS_LISTENER: [
        PORTABLE_DROPBOT_CONNECTED,
        PORTABLE_DROPBOT_DISCONNECTED,
        #: chip_on_pad gates the magnet macros — the firmware only
        #: moves the magnet with a chip on the pad.
        STATUS_UPDATED,
    ],
    # Routed only while its pane is mounted (see plugin.py): with the pane
    # disabled the actor is never declared, so every routed message
    # would be dead-lettered.
    # CALIBRATION_LISTENER: [
    #     PORTABLE_DROPBOT_CONNECTED,
    #     PORTABLE_DROPBOT_DISCONNECTED,
    #     CALIBRATION_UPDATED,
    # ],
    HEATER_LISTENER: [
        PORTABLE_DROPBOT_CONNECTED,
        PORTABLE_DROPBOT_DISCONNECTED,
        #: The cards' readings, PWM, target and on/off ride in the stream.
        STATUS_UPDATED,
        #: A reading in answer to a TEMP_READ_INFO; the fallback source.
        TEMP_UPDATED,
    ],
    PMT_CAPTURE_LISTENER: [
        PORTABLE_DROPBOT_CONNECTED,
        PORTABLE_DROPBOT_DISCONNECTED,
        PMT_SPOTS_UPDATED,
        PMT_CAPTURE_PROGRESS,
        PMT_CAPTURE_DONE,
        PMT_STREAM_UPDATED,
        PMT_ADC_UPDATED,
        PMT_ACQUIRE_DONE,
        #: "Pane follows step" (#601 increment 2): loads/clears the attached
        #: step's PMT setup and locks editing while a protocol runs.
        PROTOCOL_TREE_ROW_SELECTED,
        PROTOCOL_RUNNING,
    ],
    FLUORESCENCE_CAPTURE_LISTENER: [
        PORTABLE_DROPBOT_CONNECTED,
        PORTABLE_DROPBOT_DISCONNECTED,
        FLUORESCENCE_CAPTURE_PROGRESS,
        FLUORESCENCE_CAPTURE_DONE,
        #: Manual controls: the camera's exposure/focus readback, and the
        #: manual frame grab's saved file.
        DEVICE_VIEWER_CAMERA_CONTROLS_APPLIED,
        DEVICE_VIEWER_MEDIA_CAPTURED,
        #: "Pane follows step", same mechanism as the PMT capture pane.
        PROTOCOL_TREE_ROW_SELECTED,
        PROTOCOL_RUNNING,
    ],
    #: The advanced-only pane also tracks the Edit-menu Advanced Mode
    #: toggle, which is what unlocks its controls, and carries the heater
    #: PID tuning (TEMP_UPDATED's PID readbacks) and auto-tune (progress,
    #: result, apply outcome and verify run outcome).
    ADVANCED_CONTROLS_LISTENER: [
        PORTABLE_DROPBOT_CONNECTED,
        PORTABLE_DROPBOT_DISCONNECTED,
        MOTOR_PARAMS_UPDATED,
        ADVANCED_MODE_CHANGE,
        TEMP_UPDATED,
        HEATER_TUNE_PROGRESS,
        HEATER_TUNE_DONE,
        HEATER_TUNE_APPLIED,
        HEATER_TUNE_VERIFY_DONE,
    ],
    MAGNET_ENGAGE_LISTENER: [MAGNET_ENGAGE_UPDATED],
}

#: Alarms/errors kept in the status pane's Alarms box; older ones drop off.
ALARM_LOG_LENGTH = 20

#: STATUS dev_temp / dev_hum raw value while the humidity sensor (HDC1080)
#: is not answering (alarm 05004); the driver scales it to 655.35.
HUMIDITY_SENSOR_DEAD_RAW = 0xFFFF
#: STATUS fan_duty is a bitmask of the fans commanded on, not a duty cycle:
#: bit0 fan 1 (every board), bit1 fan 2 (MCU05 boards only).
FAN_DUTY_BITS = {"Fan 1": 0x01, "Fan 2": 0x02}
#: STATUS temp_onoff is a bitmask of the heater loops running: bit0 channel 0
#: (Heater 1), bit1 channel 1 (Heater 2), the Heater pane naming.
HEATER_ONOFF_BITS = {"Heater 1": 0x01, "Heater 2": 0x02}
#: The STATUS fields each heater channel reads from, and its temp_onoff bit:
#: (current temp, target temp, output power %, on/off bit). Channel 1's
#: fields ride in the STATUS tail (MCU 1.0.1.33+), absent on older boards.
HEATER_STATUS_FIELDS = {
    MAIN_HEATER_CHANNEL: (
        "cur_temp",
        "target_temp",
        "out_power",
        HEATER_ONOFF_BITS["Heater 1"],
    ),
    AUX_HEATER_CHANNEL: (
        "cur_temp1",
        "target_temp1",
        "out_power1",
        HEATER_ONOFF_BITS["Heater 2"],
    ),
}
#: A preset counts as the heater's active one when its value is within this
#: of the heater's target (°C), so float noise cannot hide the highlight; a
#: reported target within it also counts as the one a request asked for.
HEATER_PRESET_MATCH_TOLERANCE_C = 0.05
#: How long (s) a requested on/off state or target is awaited from the board
#: before its report wins even if it still shows the old value, so a refused
#: or failed request snaps the card back to the truth.
HEATER_REQUEST_PENDING_S = 3.0

#: Rolling window of live PMT stream values kept for the plot and stats.
PMT_LIVE_WINDOW_SAMPLES = 3000

#: How often the PMT status line's exposure countdown refreshes; it shows
#: tenths of a second.
PMT_COUNTDOWN_TICK_S = 0.1

#: Heater auto-tune live plot: the readings kept (a capture's longest
#: record at 1 Hz is 10 s baseline + 3600 s step + 30 s cool-down), the
#: canvas height (px), and the time step of the fitted model's simulation
#: (s), fine enough to place the dead time between 1 s readings.
HEATER_TUNE_PLOT_MAX_SAMPLES = 4000
HEATER_TUNE_PLOT_HEIGHT = 260
HEATER_TUNE_MODEL_SIM_STEP_S = 0.1
#: The verify set point suggested after a run: this far above the last
#: reading (°C), held below the cap minus the run margin.
HEATER_TUNE_VERIFY_SETPOINT_STEP_C = 10.0

#: Capture panes (PMT, fluorescence): the results table's minimum height
#: (px); the row table hugs its rows instead.
CAPTURE_RESULTS_TABLE_MIN_HEIGHT = 190

#: The live plot keeps a fixed height so toggling other groups never resizes
#: it; its width fills the pane down to this minimum (px).
PMT_LIVE_PLOT_HEIGHT = 220
PMT_LIVE_PLOT_MIN_WIDTH = 320

#: The spot table's exposure slider moves in these steps (s); finer
#: precision means nothing for a PMT exposure.
PMT_EXPOSURE_S_STEP = 0.1
#: Spans the exposure slider can cover (label -> upper bound, s): a narrow
#: span makes the 0.1 s notches easy to hit, the widest reaches the bound.
PMT_EXPOSURE_RANGES = {
    "1–10 s": 10.0,
    "1–60 s": 60.0,
    "1–600 s": 600.0,
}
DEFAULT_PMT_EXPOSURE_RANGE = "1–60 s"

FLUORESCENCE_EXPOSURE_MS_STEP = 0.1
#: Spans the fluorescence exposure slider can cover (label -> upper bound,
#: ms), up to FLUORESCENCE_EXPOSURE_MS_BOUNDS' cap.
FLUORESCENCE_EXPOSURE_RANGES = {
    "0.1–20 ms": 20.0,
    "0.1–200 ms": 200.0,
}
DEFAULT_FLUORESCENCE_EXPOSURE_RANGE = "0.1–200 ms"

#: The motor firmware moves in 0.001 mm integer units; the panel's
#: Manual Move fields take mm, like the driver's own test UI.
MM_TO_FIRMWARE_UNITS = 1000

#: Manual Move bounds (mm) — the vendor test UI's distance spin-box
#: range (negative = the other direction on relative moves).
MOVE_DISTANCE_MM_BOUNDS = (-1000.0, 1000.0)

#: Preset quick-pick buttons (Portable DropBot Settings preferences):
#: the default comma-separated values, and the most buttons one row
#: shows — extra values are ignored.
DEFAULT_GAIN_PRESETS = "64, 128, 192, 255"
DEFAULT_TEMPERATURE_PRESETS = "25, 37, 55, 95"
DEFAULT_MOVE_PRESETS = "-10, -1, -0.1, 0.1, 1, 10"
PRESET_SLOTS_MAX = 8

#: Runtime run-speed bounds in REAL µm/s (the driver converts for motor
#: firmware before layout 2.0): the vendor Motors tab's range, up to its
#: MOTOR_SPEED_SET ceiling (param_layout.MOTOR_SPEED_MAX_REAL_UM_S); it
#: defaults to 1000. The old ~40 mm/s clean ceiling (42 stalled) was
#: measured in the old nominal units, about 28.6 mm/s real. The speed
#: lasts until the motor board reboots and homing's leave-origin phase
#: runs at it too (the driver's setMotorSpeed CAUTION; see the tooltip).
MOTOR_SPEED_UM_PER_S_BOUNDS = (1, 143_000)

#: Macro-button labels per target motor for the motor panel, in the
#: original portable pane's dynamic-button style: the buttons relabel
#: as the selection changes, and an empty label hides its button
#: (pmt has no macros — only Home and manual moves apply).
#: The pogo pushpads move as a coordinated pair — the hardware has no
#: per-side mechanism command (a single pad moves only via the raw
#: per-motor manual moves/home), so either pogo selection offers the
#: same Press/Release pair, labeled as the vendor's own test UI does.
#: (The driver's magnet press/release are pure aliases of
#: engage/disengage, so only the latter appear here.)
MOTOR_MACRO_LABELS = {
    "tray": ("In", "Out"),
    "pmt": ("", ""),
    "magnet": ("Engage", "Disengage"),
    "filter": ("Prev Pos", "Next Pos"),
    "pogo_left": ("Press (both)", "Release (both)"),
    "pogo_right": ("Press (both)", "Release (both)"),
}
