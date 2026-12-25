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
    Bool,
    Button,
    Dict,
    Event,
    List,
    Property,
    Range,
    Str,
    observe,
)

# Microdrop package imports.
from microdrop_application.helpers import is_advanced_mode
from portable_dropbot_controller.consts import (
    DEFAULT_FREQUENCY,
    DEFAULT_LIGHT_INTENSITY,
    DEFAULT_VOLTAGE,
    FREQUENCY_BOUNDS,
    LIGHT_INTENSITY_BOUNDS,
    VOLTAGE_BOUNDS,
)
from template_status_and_controls.base_model import BaseStatusModel
from template_status_and_controls.droplet_readouts import DropletReadoutsModelMixin

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import (
    RangeWithSteppedSpinViewHint,
)

# Local imports.
from ..consts import PORTABLE_DROPBOT_IMAGE


class PortableDropbotStatusAndControlsModel(DropletReadoutsModelMixin, BaseStatusModel):
    """Model for the Portable Dropbot status display and controls.

    Connection/mode/icon traits and their observers are inherited, as are
    the droplet readouts; this adds the HV setpoints and the
    portable-specific readouts.
    """

    DEFAULT_ICON_PATH = PORTABLE_DROPBOT_IMAGE

    # ---- HV setpoints (Int end-to-end, published by the controller;
    # stepped spin boxes exactly like the DropBot pane's) -------------
    voltage = RangeWithSteppedSpinViewHint(
        *VOLTAGE_BOUNDS,
        value=DEFAULT_VOLTAGE,
        suffix=" V",
        desc="HV amplitude setpoint (V)",
    )
    frequency = RangeWithSteppedSpinViewHint(
        *FREQUENCY_BOUNDS,
        value=DEFAULT_FREQUENCY,
        step=100,
        suffix=" Hz",
        desc="HV frequency setpoint (Hz)",
    )
    #: The setpoints the backend reports it holds (ActuationSetpointsUpdated),
    #: fired by the message handler. An event, so a reconnect reporting the
    #: same values again still corrects a pane edited in between.
    setpoints_reported = Event()
    light_intensity = Range(
        *LIGHT_INTENSITY_BOUNDS,
        DEFAULT_LIGHT_INTENSITY,
        mode="spinner",
        desc="Light brightness (%), driving the "
        "fluorescence LED — the LED that "
        "lights this instrument",
    )
    light_on = Bool(
        True, desc="Light switch; off drives the LED to 0 keeping the % setpoint"
    )
    #: True while a LIGHT_FAN_STATE_UPDATED report is written into light_on
    #: and fan_state: those changes show the backend's state and are not
    #: sent back. Every other change of either is the user's toggle.
    applying_light_fan_report = Bool(False)

    # ---- Chevron-collapsed group toggles: only the actuation
    # essentials stay visible; the rest opens on demand (the raw
    # lighting controls live in the Temp & Lighting pane) --------------
    show_environment = Bool(False)
    show_board_status = Bool(False)
    show_alarms = Bool(False)

    #: Fired by clicking the device picture: eject the tray, click
    #: again to bring it back in (the original pane's gesture).
    tray_toggle_clicked = Event()

    #: Follows the Edit-menu Advanced Mode toggle (via the message
    #: handler); the explicit COM-port connect row hides without it.
    advanced_mode = Bool()

    def _advanced_mode_default(self):
        return is_advanced_mode()

    # ---- Explicit COM-port connect -----------------------------------
    # The backend owns port enumeration (it may sit on another
    # machine); the handler fills available_ports from PORTS_UPDATED.
    available_ports = List(Str, desc="Serial ports the backend reported")
    selected_port = Str(desc="Port chosen for an explicit connect")
    refresh_ports_button = Button("Refresh Ports")
    #: Connect/Disconnect toggle: mirrors the actual connection state
    #: (see _sync_connect_toggle); a click that contradicts it is the
    #: user's request, which the controller publishes.
    connect_toggle = Bool(False)

    @observe("connected")
    def _sync_connect_toggle(self, event):
        self.connect_toggle = bool(event.new)

    # ---- Mechanism quick controls ------------------------------------
    #: Fan state. The board does not read it back: the backend reports the
    #: state it last set (fan_state_reported), which a refused or unknown
    #: set shows again. Which board's fan it drives is the backend's
    #: fan-board preference.
    fan_state = Bool()
    fan_state_reported = Bool()
    # The mechanism toggles mirror what the motor snapshot reports
    # (the *_reported traits, written by the message handler); a click
    # CONTRADICTING the reported state is the user's request, which
    # the controller publishes — same scheme as connect_toggle.
    chip_locked = Bool()
    chip_locked_reported = Bool()
    tray_out = Bool()
    tray_out_reported = Bool()
    magnet_engaged = Bool()
    magnet_engaged_reported = Bool()

    @observe("chip_locked_reported")
    def _sync_chip_locked_toggle(self, event):
        self.chip_locked = bool(event.new)

    @observe("tray_out_reported")
    def _sync_tray_out_toggle(self, event):
        self.tray_out = bool(event.new)

    @observe("magnet_engaged_reported")
    def _sync_magnet_toggle(self, event):
        self.magnet_engaged = bool(event.new)

    # ---- Readouts written by the message handler ---------------------
    # Named like the DropBot pane's displays so the two panes read the
    # same; each sits beside its setter in the view's grid.
    chip_status_text = Str("No Chip Detected")
    voltage_readback_display = Str("-", desc="HV amplitude the board reports")
    frequency_display = Str("-", desc="HV frequency the board reports")
    light_display = Str(
        "-",
        desc="Light brightness the board reports "
        "(the fluorescence LED, as % of its "
        "16-bit range)",
    )
    capacitance_display = Str("-", desc="Chip capacitance reading")
    chip_temp_display = Str("-", desc="Heater 1 (channel 0) current/target (°C)")
    device_temp_display = Str("-", desc="Instrument internal temperature")
    device_humidity_display = Str("-", desc="Instrument internal relative humidity")
    mechanisms_display = Str("-", desc="Tray/magnet/filter/pogo states")
    last_alarm = Str("-", desc="Most recent decoded alarm or error")
    #: Timestamped, one per line; the handler trims it to ALARM_LOG_LENGTH.
    alarm_log = Str("-", desc="Recent alarms and errors, newest first")
    #: Board alarms raised and not yet cleared: code -> title. A board
    #: clear (AlarmReport active 0) retires its code.
    active_alarms = Dict(Str, Str)
    active_alarms_display = Property(Str, observe="active_alarms.items")
    #: Clears every latched alarm on both boards (CLEAR_ALARMS); alarms
    #: whose condition persists stay active. No confirm: not destructive.
    clear_alarms_button = Button("Clear Alarms")

    def _get_active_alarms_display(self):
        if not self.active_alarms:
            return "None"

        return "; ".join(
            f"[{code}] {title}" for code, title in sorted(self.active_alarms.items())
        )

    # ---- Board health -------------------------------------------------
    #: Running firmware tags, read once per connect.
    firmware_display = Str("-", desc="Board firmware versions (MCU, motor)")
    #: The STATUS tail (MCU firmware 1.0.1.30+); n/a on older firmware.
    hv_setpoint_display = Str("n/a", desc="HV setpoint the board reports")
    faults_display = Str("n/a", desc="STATUS fault flags, by name")
    #: Clears the firmware halt latch (``halted``), after a confirm.
    clear_halt_button = Button("Clear Halt")

    @observe("connected")
    def _forget_board_health(self, event):
        # Per-connection knowledge: the next connect reads it afresh.
        if not event.new:
            self.firmware_display = "-"
            self.active_alarms = {}

    @observe("halted")
    def _restore_icon_after_halt_clear(self, event):
        # The base model paints the halt colour; a cleared halt goes back
        # to the chip colour.
        if not event.new and self.connected:
            self.icon_color = (
                self.CONNECTED_COLOR
                if self.chip_inserted
                else self.CONNECTED_NO_DEVICE_COLOR
            )

    # ---- The rest of the signal board's STATUS fields, mirroring
    # the vendor UI's Connection/Status tab -----------------------------
    #: Decoded from the raw chip_on_pad contact mask, unlike the base
    #: model's chip_status_text which only says detected or not.
    chip_pad_status_text = Str("-", desc="Which pogo pads are on the chip")
    out_power_display = Str("-", desc="Heater 1 (channel 0) output power (%)")
    #: Heater channel 1, from the STATUS tail; n/a before MCU 1.0.1.33.
    heater2_temp_display = Str("-", desc="Heater 2 (channel 1) current/target (°C)")
    heater2_power_display = Str("-", desc="Heater 2 (channel 1) output power (%)")
    heater_on_display = Str("-", desc="Heater loops running (temp_onoff)")
    fan_duty_display = Str("-", desc="Which cooling fans are commanded on")
    illumination_display = Str(
        "-", desc="Illumination LED brightness the board reports"
    )
    chip_short_display = Str("-", desc="Chip short-circuit flag")
    chip_res_display = Str("-", desc="Chip resistance reading")
    cap_match_display = Str("-", desc="Capacitance-match flag")

    def _update_chip_display(self, inserted: bool) -> None:
        self.chip_status_text = "Chip Detected" if inserted else "No Chip Detected"
