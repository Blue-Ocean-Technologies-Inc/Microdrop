# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""One heater as a slim card, standalone against a ``HeaterChannelModel``
(``model.edit_traits(view=HeaterCardView)``). A flame tab on the left edge,
then the heater's name over its PWM, a column of the live reading over the
target field (a [-] / [+] stepper in Touch mode), and a 2x2 grid of preset
buttons with the one equal to the target highlighted. The flame tab is the
only on/off control (the card body is inert, so a stray touch does nothing);
it is filled and the card gets a warm tint and border while the heater is on.

TraitsUI cannot express a tinted card or a 2x2 grid, so the card
is one small custom editor over raw Qt (through ``pyface.qt``); it only
mirrors the model and sets its traits, all behaviour stays in the model and
controller."""

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets
from traits.api import HasTraits, Instance, observe
from traitsui.api import BasicEditorFactory, UItem, View
from traitsui.qt.editor import Editor as QtEditor

# Microdrop package imports.
from portable_dropbot_controller.consts import TEMP_TARGET_C_BOUNDS

# Microdrop style imports.
from microdrop_style.color_contrast import blend, label_on, readable_on
from microdrop_style.colors import ACCENT_COLOR, WARNING_COLOR, WHITE
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.icons.icons import ICON_MODE_HEAT
from microdrop_style.palette_helpers import mix

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import format_preset

#: Card box: tight vertical and horizontal padding, small gaps between parts.
CARD_PADDING_VERTICAL_PX = 6
CARD_PADDING_HORIZONTAL_PX = 10
CARD_GAP_PX = 10
CARD_BORDER_PX = 2
CARD_RADIUS_PX = 8
ID_COLUMN_WIDTH_PX = 58
FLAME_TAB_WIDTH_PX = 56
FLAME_GLYPH_PX = 28
#: The divider between the flame tab and the card body.
FLAME_DIVIDER_PX = 2
NAME_TEXT_PX = 14
POWER_TEXT_PX = 11
READING_TEXT_PX = 36
READING_COLUMN_WIDTH_PX = 180
READING_HEIGHT_PX = 40
PRESET_GRID_GAP_PX = 4
PRESET_MIN_HEIGHT_PX = 40
#: Held in code so the touch style keeps the card slim.
PRESET_MAX_HEIGHT_PX = 44
PRESET_TEXT_PX = 16
PRESET_COLUMNS = 2
#: The tint of an on card: the warning colour at this opacity.
ON_TINT_ALPHA = 0.22
#: How far the PWM label sits from the text colour towards the background.
MUTED_MIX = 0.3

TARGET_STEP_C = 0.5
TARGET_DECIMALS = 1
TARGET_SUFFIX = " °C"
PRESET_DECIMALS = 1


def card_style(palette):
    """The card's style sheet, with every colour derived from ``palette`` (the
    application's, which the card's own style sheet cannot feed back into, so
    light and dark themes both work) and checked for contrast
    on the surface it sits on: the plain card, and the warm on tint."""
    window = palette.color(palette.ColorRole.Window).name()
    text = palette.color(palette.ColorRole.WindowText).name()
    button = palette.color(palette.ColorRole.Button).name()
    button_text = palette.color(palette.ColorRole.ButtonText).name()
    border = palette.color(palette.ColorRole.Mid).name()
    pressed = palette.color(palette.ColorRole.Midlight).name()

    off_surface = window
    on_surface = blend(WARNING_COLOR, window, ON_TINT_ALPHA)

    off_text = readable_on(text, off_surface)
    on_text = readable_on(text, on_surface)
    muted = mix(text, window, MUTED_MIX).name()
    off_muted = readable_on(muted, off_surface)
    on_muted = readable_on(muted, on_surface)

    return f"""
QFrame#heaterCard {{
    border: {CARD_BORDER_PX}px solid {border};
    border-radius: {CARD_RADIUS_PX}px;
}}
QFrame#heaterCard[on="true"] {{
    border-color: {WARNING_COLOR};
    background: rgba(245, 166, 35, {ON_TINT_ALPHA});
}}
QWidget#heaterHolder {{ background: transparent; }}
QLabel {{ background: transparent; border: none; color: {off_text}; }}
QFrame#heaterCard[on="true"] QLabel {{ color: {on_text}; }}
QLabel#heaterName {{ font-size: {NAME_TEXT_PX}px; font-weight: 500; }}
QLabel#heaterPower {{ font-size: {POWER_TEXT_PX}px; color: {off_muted}; }}
QFrame#heaterCard[on="true"] QLabel#heaterPower {{ color: {on_muted}; }}
QLabel#heaterReading {{ font-size: {READING_TEXT_PX}px; font-weight: 500; }}
QPushButton#heaterFlame {{
    font-family: "{ICON_FONT_FAMILY}";
    font-size: {FLAME_GLYPH_PX}px;
    color: {off_muted};
    background: {button};
    border: none;
    border-right: {FLAME_DIVIDER_PX}px solid {border};
    border-top-left-radius: {CARD_RADIUS_PX - CARD_BORDER_PX}px;
    border-bottom-left-radius: {CARD_RADIUS_PX - CARD_BORDER_PX}px;
}}
QPushButton#heaterFlame[on="true"] {{
    color: {label_on(WARNING_COLOR)};
    background: {WARNING_COLOR};
    border-right-color: {WARNING_COLOR};
}}
QPushButton#heaterPreset {{
    font-size: {PRESET_TEXT_PX}px;
    font-weight: 500;
    color: {button_text};
    background: {button};
    border: 1px solid {border};
    border-radius: 4px;
}}
QPushButton#heaterPreset:pressed {{ background: {pressed}; }}
QPushButton#heaterPreset[active="true"] {{
    color: {WHITE};
    background: {ACCENT_COLOR};
    border: 2px solid {ACCENT_COLOR};
}}
"""


class _TargetSpinBox(QtWidgets.QDoubleSpinBox):
    """The target field: commits on Enter, or on leaving it after an edit,
    never when it merely lost focus untouched."""

    #: The value to send as the heater's target.
    committed = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setRange(*TEMP_TARGET_C_BOUNDS)
        self.setDecimals(TARGET_DECIMALS)
        self.setSingleStep(TARGET_STEP_C)
        self.setSuffix(TARGET_SUFFIX)
        self.setKeyboardTracking(False)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        # A wheel turn over an unfocused field would silently retarget it.
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

        #: The value last shown or sent; an unchanged value is not re-sent.
        self._settled_value = self.value()
        self._enter_pressed = False
        #: Whether the user changed the field since it was last committed.
        self._edited = False

        self.valueChanged.connect(self._mark_edited)
        self.lineEdit().textEdited.connect(self._mark_edited)
        self.editingFinished.connect(self._on_editing_finished)

    def _mark_edited(self, *_args):
        self._edited = True

    def show_value(self, value):
        """Show the model's target without committing it; a target the user is
        typing in the focused field is left alone."""
        if self.hasFocus() and self._edited:
            return

        self._settled_value = value

        blocker = QtCore.QSignalBlocker(self)
        self.setValue(value)
        blocker.unblock()

    def keyPressEvent(self, event):
        # Enter re-sends even an unchanged value, e.g. the untouched default.
        self._enter_pressed = event.key() in (
            QtCore.Qt.Key.Key_Return,
            QtCore.Qt.Key.Key_Enter,
        )

        super().keyPressEvent(event)

    def _on_editing_finished(self):
        self.interpretText()

        value = self.value()
        self._edited = False

        if self._enter_pressed or value != self._settled_value:
            self._settled_value = value
            self.committed.emit(value)


class HeaterCardWidget(QtWidgets.QFrame):
    """The card's widgets; shows what it is told and reports taps."""

    #: The flame tab was tapped.
    toggled = QtCore.Signal()
    #: A target was committed in the field.
    target_committed = QtCore.Signal(float)
    #: A preset button was tapped, with its value.
    preset_chosen = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setObjectName("heaterCard")

        #: The style sheet last applied, so a palette change that yields the
        #: same one does not restyle (and so never loops).
        self._applied_style = ""

        self._name = QtWidgets.QLabel(objectName="heaterName")
        self._power = QtWidgets.QLabel(objectName="heaterPower")
        self._reading = QtWidgets.QLabel(objectName="heaterReading")
        self._field = _TargetSpinBox()
        self._flame = QtWidgets.QPushButton(ICON_MODE_HEAT, objectName="heaterFlame")

        #: ``(button, preset value)`` per preset button, in grid order.
        self._preset_buttons = []
        self._preset_grid = QtWidgets.QGridLayout()

        self._field.committed.connect(self.target_committed)
        self._field.setToolTip("Target temperature; press Enter to set it")

        self._flame.setFixedWidth(FLAME_TAB_WIDTH_PX)
        self._flame.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding
        )
        self._flame.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._flame.clicked.connect(self.toggled)

        self._reading.setWordWrap(False)
        self._reading.setFixedHeight(READING_HEIGHT_PX)
        self._reading.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)

        self._build_layout()
        self._restyle()

    def _restyle(self):
        """Apply the style sheet derived from the current palette."""
        style = card_style(QtWidgets.QApplication.palette())

        if style != self._applied_style:
            self._applied_style = style
            self.setStyleSheet(style)

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.Type.ApplicationPaletteChange:
            self._restyle()

        super().changeEvent(event)

    def _build_layout(self):
        ids = QtWidgets.QVBoxLayout()
        ids.setContentsMargins(0, 0, 0, 0)
        ids.setSpacing(0)
        ids.addStretch(1)
        ids.addWidget(self._name)
        ids.addWidget(self._power)
        ids.addStretch(1)

        ids_holder = QtWidgets.QWidget(objectName="heaterHolder")
        ids_holder.setLayout(ids)
        ids_holder.setFixedWidth(ID_COLUMN_WIDTH_PX)

        self._preset_grid.setContentsMargins(0, 0, 0, 0)
        self._preset_grid.setSpacing(PRESET_GRID_GAP_PX)

        # The reading over the setter. A floor, not a fixed width: in Touch
        # mode the touch style widens the field for its [-] and [+] steppers
        # and the column follows, the preset grid giving up the width.
        value_column = QtWidgets.QVBoxLayout()
        value_column.setContentsMargins(0, 0, 0, 0)
        value_column.setSpacing(0)
        value_column.addStretch(1)
        value_column.addWidget(self._reading)
        value_column.addWidget(self._field)
        value_column.addStretch(1)

        value_holder = QtWidgets.QWidget(objectName="heaterHolder")
        value_holder.setLayout(value_column)
        value_holder.setMinimumWidth(READING_COLUMN_WIDTH_PX)

        body = QtWidgets.QWidget(objectName="heaterHolder")

        row = QtWidgets.QHBoxLayout(body)
        row.setContentsMargins(
            CARD_PADDING_HORIZONTAL_PX,
            CARD_PADDING_VERTICAL_PX,
            CARD_PADDING_HORIZONTAL_PX,
            CARD_PADDING_VERTICAL_PX,
        )
        row.setSpacing(CARD_GAP_PX)

        row.addWidget(ids_holder)
        row.addWidget(value_holder)
        # All the spare width goes to the preset grid.
        row.addLayout(self._preset_grid, 1)

        # The flame tab fills the card's full height inside its border.
        card = QtWidgets.QHBoxLayout(self)
        card.setContentsMargins(0, 0, 0, 0)
        card.setSpacing(0)

        card.addWidget(self._flame)
        card.addWidget(body, 1)

    def show_state(self, name, on, reading, power, active_preset):
        """Show the heater's name, on state, reading, PWM and active preset."""
        self._name.setText(name)
        self._power.setText(power)
        self._reading.setText(reading)

        verb = "Stop" if on else "Start"
        self._flame.setToolTip(f"{verb} heating {name}")

        self.setProperty("on", on)
        self._flame.setProperty("on", on)

        # Descendant selectors on the card's "on" need their targets repolished.
        for widget in (self, self._flame, self._name, self._power, self._reading):
            self._repolish(widget)

        for button, value in self._preset_buttons:
            button.setProperty("active", value == active_preset)
            self._repolish(button)

    def show_target(self, value):
        """Show the model's target in the field."""
        self._field.show_value(value)

    def show_presets(self, values, active_preset):
        """Rebuild the 2x2 grid of preset buttons from ``values``."""

        for button, _value in self._preset_buttons:
            self._preset_grid.removeWidget(button)
            button.setParent(None)
            button.deleteLater()

        self._preset_buttons = []

        for index, value in enumerate(values):
            button = QtWidgets.QPushButton(
                format_preset(value, decimals=PRESET_DECIMALS),
                objectName="heaterPreset",
            )
            button.setMinimumHeight(PRESET_MIN_HEIGHT_PX)
            button.setMaximumHeight(PRESET_MAX_HEIGHT_PX)
            button.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding,
                QtWidgets.QSizePolicy.Policy.Expanding,
            )
            button.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
            button.setToolTip(f"Set the target to {value:g} °C now")
            button.setProperty("active", value == active_preset)
            button.clicked.connect(
                lambda _checked=False, preset=value: self.preset_chosen.emit(preset)
            )

            self._preset_grid.addWidget(
                button, index // PRESET_COLUMNS, index % PRESET_COLUMNS
            )
            self._preset_buttons.append((button, value))

        for column in range(PRESET_COLUMNS):
            self._preset_grid.setColumnStretch(column, 1)

    @staticmethod
    def _repolish(widget):
        """Re-apply the stylesheet after a property it selects on changed."""
        widget.style().unpolish(widget)
        widget.style().polish(widget)


class _HeaterCardEditor(QtEditor):
    """Binds a card to the edited ``HeaterChannelModel`` (``name``,
    ``enabled``, ``reading_display``, ``power_display``, ``active_preset_c``,
    ``temp_target_c``, ``temperature_presets``, ``request_target``)."""

    #: The heater model the card mirrors and writes to.
    heater = Instance(HasTraits)

    def init(self, parent):
        self.control = HeaterCardWidget()

        self.control.toggled.connect(self._on_toggled)
        self.control.target_committed.connect(self._on_target_committed)
        self.control.preset_chosen.connect(self._on_target_committed)

        self.heater = self.object

        # The one full render; the observers below keep the card current.
        heater = self.heater

        self.control.show_presets(heater.temperature_presets, heater.active_preset_c)
        self.control.show_target(heater.temp_target_c)
        self.control.show_state(
            heater.name,
            heater.enabled,
            heater.reading_display,
            heater.power_display,
            heater.active_preset_c,
        )

    # The board's STATUS stream sets the model's traits on a Dramatiq worker
    # thread, so every observer that touches a widget dispatches to the GUI
    # thread; one queued before ``dispose`` may still run after it.
    @observe(
        "heater:[name,enabled,reading_display,power_display,active_preset_c]",
        post_init=True,
        dispatch="ui",
    )
    def _show_state(self, event):
        heater = self.heater

        if heater is None:
            return

        self.control.show_state(
            heater.name,
            heater.enabled,
            heater.reading_display,
            heater.power_display,
            heater.active_preset_c,
        )

    @observe("heater:temp_target_c", post_init=True, dispatch="ui")
    def _show_target(self, event):
        if self.heater is None:
            return

        self.control.show_target(self.heater.temp_target_c)

    @observe("heater:temperature_presets.items", post_init=True, dispatch="ui")
    def _show_presets(self, event):
        if self.heater is None:
            return

        self.control.show_presets(
            self.heater.temperature_presets, self.heater.active_preset_c
        )

    def _on_toggled(self):
        self.heater.enabled = not self.heater.enabled

    def _on_target_committed(self, value):
        self.heater.request_target(value)

    def update_editor(self):
        """Do nothing: TraitsUI calls this on every change of the bound
        ``enabled``, and a rebuild would reset the preset buttons and
        overwrite a target being typed; the observers update what changed."""

    def dispose(self):
        # Detaches the heater observers while the widget still exists.
        self.heater = None

        super().dispose()


class HeaterCardEditor(BasicEditorFactory):
    """Factory for the heater card over a ``HeaterChannelModel``::

        UItem("enabled", editor=HeaterCardEditor())

    The named trait only gives the editor its object; the card reads and
    writes the whole model.
    """

    klass = _HeaterCardEditor


#: One heater's card; shown for the Main and the Aux model alike.
HeaterCardView = View(UItem("enabled", editor=HeaterCardEditor()))
