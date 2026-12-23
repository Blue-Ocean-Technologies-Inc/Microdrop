# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Start/End switch beside the protocol messages button: whether the
Message column's messages show before or after their step or group."""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets

# Microdrop package imports.
from microdrop_application.helpers import is_touch_mode

# Microdrop style imports.
from microdrop_style.colors import INFO_COLOR
from microdrop_style.palette_helpers import css, with_alpha
from microdrop_style.panel_theme import muted_text, theme_palette
from microdrop_style.touch_style import TOUCH_TARGET_PX

# Microdrop utils imports.
from microdrop_utils.status_chip import follow_theme
from microdrop_utils.traitsui_qt_helpers import Toggle

#: Size of the slider, px; Touch mode makes it a full target.
SLIDER_WIDTH = 50
SLIDER_HEIGHT = 30
TOUCH_SLIDER_WIDTH = 70

DISABLED_OPACITY = 0.4


class MessageTimingSwitch(QtWidgets.QWidget):
    """``Messages at:  Start (slider) End``, the side in force in bold."""

    #: The user moved the slider; True for End.
    at_end_chosen = QtCore.Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)

        # Both sides are ordinary choices, so the bar has one colour.
        handle_color = QtGui.QColor(INFO_COLOR).darker(150)
        self.slider = Toggle(
            bar_color=INFO_COLOR,
            checked_color=handle_color,
            handle_color=handle_color,
        )
        self.slider.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.slider.setAccessibleName("Show messages at the end")
        self.slider.toggled.connect(self._restyle)
        self.slider.clicked.connect(self.at_end_chosen)

        # The slider paints itself the same whether enabled or not.
        self._fade = QtWidgets.QGraphicsOpacityEffect(self.slider)
        self._fade.setOpacity(DISABLED_OPACITY)
        self._fade.setEnabled(False)
        self.slider.setGraphicsEffect(self._fade)

        self._start_label = QtWidgets.QLabel("Start")
        self._end_label = QtWidgets.QLabel("End")

        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        for widget in (
            QtWidgets.QLabel("Messages at:"),
            self._start_label,
            self.slider,
            self._end_label,
        ):
            layout.addWidget(widget)

        # Cut off in a narrow pane instead of keeping the pane wide.
        self.setMinimumWidth(1)

        self._fit_touch_mode()
        self._restyle()
        follow_theme(self._restyle)

    def show_timing(self, at_end, tooltip):
        """Show the side in force, without reporting it as a choice."""
        self.slider.setChecked(at_end)
        self.setToolTip(tooltip)

    def event(self, event):
        if event.type() == QtCore.QEvent.Type.StyleChange:
            self._fit_touch_mode()
        elif event.type() == QtCore.QEvent.Type.EnabledChange:
            self._fade.setEnabled(not self.isEnabled())

        return super().event(event)

    def _fit_touch_mode(self):
        """Take a finger's size in Touch mode."""
        if is_touch_mode():
            self.slider.setFixedSize(TOUCH_SLIDER_WIDTH, TOUCH_TARGET_PX)
        else:
            self.slider.setFixedSize(SLIDER_WIDTH, SLIDER_HEIGHT)

    def _restyle(self, *_):
        palette = theme_palette()
        text = palette.color(palette.ColorRole.Text)
        at_end = self.slider.isChecked()

        for label, in_force in (
            (self._start_label, not at_end),
            (self._end_label, at_end),
        ):
            color = text if in_force else muted_text(palette)
            weight = "bold" if in_force else "normal"
            label.setStyleSheet(
                f"QLabel {{ color: {css(color)}; font-weight: {weight}; }}"
                f" QLabel:disabled {{ color: {css(with_alpha(color, 0.4))}; }}"
            )
