# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A read-only table cell for the status pane's Environment section.

TraitsUI's readonly style is a left-aligned QLabel with no hook for
alignment or a secondary-text colour, so a column of numbers and its
header cannot line up with it. This editor is that QLabel with the
alignment and colour exposed, and with an on/off dot for state cells."""

# Standard library imports.
from html import escape

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traits.api import Bool, Str
from traitsui.api import BasicEditorFactory
from traitsui.qt.editor import Editor as QtEditor

# Microdrop style imports.
from microdrop_style.color_contrast import readable_on
from microdrop_style.colour_roles import DARK, LIGHT, SEVERITY
from microdrop_style.helpers import is_dark_mode
from microdrop_style.palette_helpers import mix

# Local imports.
from ..consts import HEATER_STATE_DOT, HEATER_STATE_OFF, HEATER_STATE_ON

#: How far secondary text moves from the text colour toward the window.
MUTED_MIX = 0.3


def muted_readout_color(palette):
    """Secondary text colour: ``palette``'s text moved toward its window and
    kept readable on it, so it follows the theme whatever the style sheets
    and the palette's own placeholder role do."""
    window = palette.color(palette.ColorRole.Window)
    text = palette.color(palette.ColorRole.WindowText)

    return QtGui.QColor(readable_on(mix(text, window, MUTED_MIX).name(), window.name()))


class _ReadoutLabel(QtWidgets.QLabel):
    """A QLabel that tells its owner when the application palette changes."""

    def __init__(self, on_palette_change):
        super().__init__()

        self._on_palette_change = on_palette_change

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.Type.ApplicationPaletteChange:
            self._on_palette_change()

        super().changeEvent(event)


class _ReadoutCellEditor(QtEditor):
    """A QLabel showing the trait's value, or the factory's fixed ``text``."""

    def init(self, parent):
        self.control = _ReadoutLabel(self._restyle)
        self.control.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.control.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.NoTextInteraction
        )

        horizontal = (
            QtCore.Qt.AlignmentFlag.AlignRight
            if self.factory.align_right
            else QtCore.Qt.AlignmentFlag.AlignLeft
        )
        self.control.setAlignment(horizontal | QtCore.Qt.AlignmentFlag.AlignVCenter)

        self.set_tooltip()
        self._restyle()

    def _restyle(self):
        """Colour a muted cell from the application palette (as a style
        sheet, which beats the palette's roles), and redraw the state dot,
        which carries its own colour."""

        if self.control is None:
            return

        if self.factory.muted:
            muted = muted_readout_color(QtWidgets.QApplication.palette()).name()
            self.control.setStyleSheet(f"color: {muted};")

        self.update_editor()

    def update_editor(self):
        if self.control is None:
            return

        text = self.factory.text or ("" if self.value is None else str(self.value))
        self.control.setText(
            self._state_markup(text) if self.factory.state_dot else escape(text)
        )

    def _state_markup(self, text):
        """The state word behind a dot: warm while on, muted while off;
        anything else (an unreported "-") stays plain."""
        theme = DARK if is_dark_mode() else LIGHT

        if text == HEATER_STATE_ON:
            dot_color = SEVERITY["warning"][theme]
        elif text == HEATER_STATE_OFF:
            dot_color = muted_readout_color(QtWidgets.QApplication.palette()).name()
        else:
            return escape(text)

        return (
            f'<span style="color:{dot_color}">{HEATER_STATE_DOT}</span> {escape(text)}'
        )


class ReadoutCellEditor(BasicEditorFactory):
    """Factory for a read-only table cell::

        UItem("main_heater.now_display", editor=ReadoutCellEditor(align_right=True))

    A header cell passes ``text`` and any trait of the same object as the
    item's name: the trait only satisfies TraitsUI, the cell shows ``text``.
    """

    klass = _ReadoutCellEditor

    #: A fixed label shown in place of the trait's value (header cells).
    text = Str()
    #: Right-align, for the numeric columns and their headers.
    align_right = Bool(False)
    #: Secondary-text colour, for headers.
    muted = Bool(False)
    #: Show "On" / "Off" behind a warm / muted dot.
    state_dot = Bool(False)
