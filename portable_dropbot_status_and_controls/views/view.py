# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Portable Dropbot status pane, laid out exactly like the
DropBot one (device photo + connection column on the left, a
readback/setter grid on the right) so users move between the two
without relearning anything. The portable's many extra readouts are
folded into chevron-collapsed groups — Environment, Board Status, Alarms —
so the pane shows only the actuation essentials until the user opens
them; deeper controls each have their own pane (calibration, temp &
lighting, PMT, and the advanced-mode power-system / motor-params
panes)."""

# Enthought library imports.
from traitsui.api import (
    EnumEditor,
    HGroup,
    Item,
    Label,
    Spring,
    TextEditor,
    UItem,
    VGrid,
    VGroup,
    View,
)

# Microdrop package imports.
from template_status_and_controls.droplet_readouts import droplet_readout_items

# Microdrop style imports.
from microdrop_style.fonts.fontnames import MDI_ICON_FONT_FAMILY
from microdrop_style.icons.icons import (
    ICON_EJECT,
    ICON_INPUT,
    ICON_LIGHT_OFF,
    ICON_LIGHTBULB,
    ICON_LINK,
    ICON_LINK_OFF,
    ICON_LOCK,
    ICON_LOCK_OPEN,
    ICON_MODE_FAN,
    ICON_MODE_FAN_OFF,
    ICON_REFRESH,
    MDI_ICON_MAGNET,
    MDI_ICON_MAGNET_ON,
)

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import (
    IconButtonEditor,
    IconToggleEditor,
    InPlaceToggleEditor,
    StatusIconEditorFactory,
)

# Local imports.
from .readout_cell_editor import ReadoutCellEditor

# Mechanism quick controls: a glyph toolbar (fluorescence
# image-viewer style) sitting under the device picture. Each toggle's
# glyph reads as the STATE the hardware reports — a closed padlock
# means the chip IS locked — never as the action a click performs;
# the tooltip says what clicking does. The button relief reads as
# on/off: popped-out while the mechanism is ON (light/fan on, magnet
# up, pogo down, tray in), sunken/grey while it is off — hence
# invert_checked on every toggle whose True state is the ON state
# (tray_out's True is the OFF state, so it maps directly). The tray
# glyph moves the tray ONLY, leaving the pogo pushpads where they are;
# clicking the device picture is the full eject/insert macro, which
# releases and presses the pogo pads around the move.
#
# enabled_when sits on each item, not the group: a group-level
# condition makes TraitsUI wrap the row in its own QWidget whose
# layout keeps Qt's default 9px margins, indenting the row ~9px
# relative to the flattened single-item rows above/below it.
mechanism_toolbar = HGroup(
    UItem(
        "chip_locked",
        editor=IconToggleEditor(
            on_glyph=ICON_LOCK,
            off_glyph=ICON_LOCK_OPEN,
            tooltip="Lock/unlock the chip (the pogo pads press/release it)",
        ),
        enabled_when="connected",
    ),
    UItem(
        "tray_out",
        editor=IconToggleEditor(
            on_glyph=ICON_EJECT,
            off_glyph=ICON_INPUT,
            invert_checked=True,
            tooltip="Pull the chip tray out / push it back in — tray only, "
            "the pogo pads stay where they are",
        ),
        enabled_when="connected",
    ),
    UItem(
        "magnet_engaged",
        editor=IconToggleEditor(
            on_glyph=MDI_ICON_MAGNET_ON,
            off_glyph=MDI_ICON_MAGNET,
            font_family=MDI_ICON_FONT_FAMILY,
            tooltip="Magnet up (engage) / down (disengage)",
        ),
        enabled_when="connected",
    ),
    UItem(
        "fan_state",
        editor=IconToggleEditor(
            on_glyph=ICON_MODE_FAN,
            off_glyph=ICON_MODE_FAN_OFF,
            tooltip="Fan on/off — which board's fan is set in Preferences "
            "(state is not read back)",
        ),
        enabled_when="connected",
    ),
    UItem(
        "light_on",
        editor=IconToggleEditor(
            on_glyph=ICON_LIGHTBULB,
            off_glyph=ICON_LIGHT_OFF,
            tooltip="Illumination light on/off (keeps the % setpoint)",
        ),
        enabled_when="connected",
    ),
)

# A single column: device picture, the mechanism toolbar, the
# realtime/HV master toggle, and — in Advanced Mode only — the
# explicit COM-port connect row (the device normally auto-connects;
# the connect toggle's glyph already shows the link state, so the
# old readonly Connection/Chip Status lines are gone).
left = VGroup(
    HGroup(
        Item(
            "icon_path",
            editor=StatusIconEditorFactory(
                fire="tray_toggle_clicked",
                min_size=160,
                # Nothing else in this single column drives the row
                # height — unpinned, the image row collapses and the
                # picture paints over the toolbar.
                fixed_size=True,
            ),
            show_label=False,
            tooltip="Click to eject the tray; click again to bring it back in "
            "(the pogo pads release before the move and press after)",
        ),
    ),
    mechanism_toolbar,
    HGroup(
        UItem(
            "realtime_mode",
            style="custom",
            editor=InPlaceToggleEditor(
                on_label="Realtime On", off_label="Realtime Off"
            ),
            enabled_when="connected and not protocol_running",
            tooltip="Realtime mode is also the HV On/Off: on "
            "enables the HV output (pad-interlocked) for "
            "live actuation; off releases all electrodes "
            "and de-energizes HV",
        ),
    ),
    # The firmware halt latch (STATUS hv_state bit3): HV refuses to come
    # on until the halt is cleared. visible_when per item, as below.
    HGroup(
        Label("HV halt latched", visible_when="halted"),
        UItem(
            "clear_halt_button",
            enabled_when="connected",
            visible_when="halted",
            tooltip="Clear the board's halt latch once its cause is removed",
        ),
    ),
    # visible_when per item, not on the group — same 9px-margin
    # wrapper-widget indent as the mechanism toolbar (see above).
    HGroup(
        UItem(
            "selected_port",
            editor=EnumEditor(name="available_ports"),
            enabled_when="not connected",
            visible_when="advanced_mode",
        ),
        UItem(
            "refresh_ports_button",
            editor=IconButtonEditor(glyph=ICON_REFRESH, tooltip="Refresh ports"),
            visible_when="advanced_mode",
        ),
        UItem(
            "connect_toggle",
            editor=IconToggleEditor(
                on_glyph=ICON_LINK,
                off_glyph=ICON_LINK_OFF,
                tooltip="Connect to the selected port / disconnect",
            ),
            enabled_when="connected or selected_port",
            visible_when="advanced_mode",
        ),
    ),
    # Absorb the column's extra height (the right column is taller) at
    # the bottom — without this the box layout spreads it equally
    # between the rows, blowing the gaps out to ~50px each.
    Spring(),
    id="status_controls",
)

# The actuation essentials stay in sight; everything else lives in
# the chevron-collapsed groups below. Label | value | control rows, with
# Label items rather than Item labels so the droplet readout row can put
# its dropdown in the label column.
grid = VGroup(
    Label("Voltage", show_label=False),
    # Realtime mode is the HV master enable: with it off the reported
    # amplitude still wanders, but none of it reaches the pogo pins,
    # so grey the readback out rather than show a misleading live number.
    UItem(
        "voltage_readback_display",
        style="readonly",
        enabled_when="realtime_mode",
    ),
    UItem("voltage", enabled_when="connected and free_mode and not protocol_running"),
    Label("Frequency", show_label=False),
    UItem("frequency_display", style="readonly"),
    UItem("frequency", enabled_when="connected and free_mode and not protocol_running"),
    Label("Light", show_label=False),
    UItem("light_display", style="readonly"),
    UItem("light_intensity", enabled_when="connected and light_on"),
    Label("Capacitance", show_label=False),
    UItem("capacitance_display", style="readonly"),
    UItem(""),
    *droplet_readout_items(),
    columns=3,
    id="data_grid",
)


def _cell(name, **options):
    """One read-only cell of the Environment table."""
    return UItem(name, style="readonly", editor=ReadoutCellEditor(**options))


def _header(text, **options):
    """A header cell; it needs some trait to hang on, and shows ``text``."""
    return _cell("show_environment", text=text, muted=True, **options)


def _heater_row(name, heater):
    """One heater's row: its name, then Now / Set / PWM / State."""
    return [
        Label(name),
        _cell(f"object.{heater}.now_display", align_right=True),
        _cell(f"object.{heater}.set_display", align_right=True),
        _cell(f"object.{heater}.power_display", align_right=True),
        _cell(f"object.{heater}.state_display", state_dot=True),
    ]


# The heaters, the instrument's own temperature and humidity, and the
# fans that cool it.
environment = VGroup(
    HGroup(
        UItem(
            "show_environment",
            editor=IconToggleEditor(),
            tooltip="Show or hide the heater, instrument and fan readings",
        ),
        Label("Environment"),
    ),
    VGroup(
        VGrid(
            _header("Heater"),
            _header("Now", align_right=True),
            _header("Set", align_right=True),
            _header("PWM", align_right=True),
            _header("State"),
            *_heater_row("Main", "main_heater"),
            *_heater_row("Aux", "aux_heater"),
            columns=5,
        ),
        HGroup(
            Label("Instrument"),
            _cell("device_temp_display", align_right=True),
            Label("|"),
            _cell("device_humidity_display", align_right=True),
        ),
        HGroup(
            Label("Fans"),
            _cell("fan_duty_display"),
        ),
        visible_when="show_environment",
    ),
)
# The remaining signal-board STATUS fields, like the vendor UI's
# Connection/Status tab shows them.
board_status = VGroup(
    HGroup(
        UItem(
            "show_board_status",
            editor=IconToggleEditor(),
            tooltip="Show or hide the signal board's status fields",
        ),
        Label("Board Status"),
    ),
    VGrid(
        Item("chip_pad_status_text", style="readonly", label="Chip Status"),
        Item("mechanisms_display", style="readonly", label="Mechanisms"),
        Item("illumination_display", style="readonly", label="Illumination"),
        Item("chip_short_display", style="readonly", label="Chip Short"),
        Item("chip_res_display", style="readonly", label="Chip Res."),
        Item("cap_match_display", style="readonly", label="Cap Match"),
        Item(
            "hv_setpoint_display",
            style="readonly",
            label="HV Setpoint",
            tooltip="HV setpoint the board reports (any path: host, "
            "calibration, power stages); n/a before MCU firmware 1.0.1.30",
        ),
        Item(
            "faults_display",
            style="readonly",
            label="Faults",
            tooltip="STATUS fault flags; they clear with their alarms. "
            "n/a before MCU firmware 1.0.1.30",
        ),
        Item("firmware_display", style="readonly", label="Firmware"),
        visible_when="show_board_status",
    ),
)

# Recent alarms and errors, newest first. The box keeps a fixed height
# (negative = ignore Qt's size hint) so new entries scroll inside it
# instead of growing the pane.
alarms = VGroup(
    HGroup(
        UItem(
            "show_alarms",
            editor=IconToggleEditor(),
            tooltip="Show or hide recent alarms and errors",
        ),
        Label("Alarms"),
    ),
    VGroup(
        HGroup(
            Item(
                "active_alarms_display",
                style="readonly",
                label="Active",
                tooltip="Board alarms raised and not yet cleared",
            ),
            UItem(
                "clear_alarms_button",
                enabled_when="connected",
                tooltip="Clear every latched alarm on the motor and signal "
                "boards; an alarm whose condition persists stays active",
            ),
        ),
        UItem(
            "alarm_log",
            # Only the custom style is a QTextEdit; the simple one is a
            # QLineEdit that flattens the lines onto one row.
            style="custom",
            editor=TextEditor(multi_line=True, read_only=True),
            height=-120,
        ),
        visible_when="show_alarms",
    ),
)

UnifiedView = View(
    HGroup(left, "12", VGroup(grid, environment, board_status, alarms)),
    resizable=True,
    # Let the dock pane shrink below the grids' natural size — the
    # content then scrolls instead of pinning the pane width.
    scrollable=True,
)


if __name__ == "__main__":
    # Layout preview without the app (no Redis/hardware; the toggles
    # publish nothing here). Run from the src directory:
    #   ..\.pixi\envs\default\python.exe -m portable_dropbot_status_and_controls.views.view  # noqa: E501
    from pyface.qt.QtWidgets import QApplication

    from portable_dropbot_status_and_controls.models.model import (
        PortableDropbotStatusAndControlsModel,
    )

    app = QApplication.instance() or QApplication([])
    from microdrop_style.helpers import style_app

    style_app(app)

    model = PortableDropbotStatusAndControlsModel()
    # Set (not defaulted) so nothing consults the running app, and the
    # connected/advanced-gated rows all show for inspection.
    model.connected = True
    model.advanced_mode = True
    model.configure_traits(view=UnifiedView)
