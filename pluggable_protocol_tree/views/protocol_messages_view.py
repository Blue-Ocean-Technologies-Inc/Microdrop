# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The mail glyph beside AutoSave and the dialog it opens, where the
protocol's own start and end messages are set."""

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets
from traits.api import Instance
from traitsui.api import Handler, OKCancelButtons, TextEditor, UItem, VGroup, View

# Microdrop package imports.
from microdrop_application.helpers import is_touch_mode
from pluggable_protocol_tree.consts import (
    PROTOCOL_END_MESSAGE_KEY,
    PROTOCOL_START_MESSAGE_KEY,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_MAIL
from microdrop_style.palette_helpers import css, with_alpha
from microdrop_style.panel_theme import (
    icon_button_style,
    link_color,
    readable_accent,
    theme_palette,
)
from microdrop_style.touch_style import TOUCH_TARGET_PX

# Microdrop utils imports.
from microdrop_utils.status_chip import follow_theme
from microdrop_utils.window_placement import fit_window_on_screen

#: Size of the button and of its glyph, px; Touch mode makes it a full target.
BUTTON_WIDTH = 28
BUTTON_HEIGHT = 22
GLYPH_PX = 18

NO_MESSAGES_TOOLTIP = "Set messages to show before and after the protocol"


class ProtocolMessagesDialogHandler(Handler):
    """Opens the dialog over the protocol pane, on whichever screen that is."""

    #: The pane to open over.
    pane = Instance(QtWidgets.QWidget)

    def position(self, info):
        super().position(info)
        fit_window_on_screen(info.ui.control, over=self.pane)


protocol_messages_view = View(
    # One outer group: groups side by side in a View become tabs.
    VGroup(
        VGroup(
            UItem("start_message", style="custom", editor=TextEditor(multi_line=True)),
            label="Before the protocol (on the warm-up screen)",
            show_border=True,
        ),
        VGroup(
            UItem("end_message", style="custom", editor=TextEditor(multi_line=True)),
            label="After the protocol",
            show_border=True,
        ),
    ),
    title="Protocol Messages",
    buttons=OKCancelButtons,
    kind="livemodal",
    resizable=True,
    width=420,
    height=320,
)


class ProtocolMessagesButton(QtWidgets.QToolButton):
    """Outlined mail glyph, accented and tinted once the protocol has a
    message."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self._has_messages = False

        self.setText(ICON_MAIL)
        self._fit_touch_mode()
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.show_messages({})

        follow_theme(self._restyle)

    def event(self, event):
        if event.type() == QtCore.QEvent.Type.StyleChange:
            self._fit_touch_mode()

        return super().event(event)

    def _fit_touch_mode(self):
        """Take a finger's size in Touch mode."""
        if is_touch_mode():
            self.setFixedSize(TOUCH_TARGET_PX, TOUCH_TARGET_PX)
        else:
            self.setFixedSize(BUTTON_WIDTH, BUTTON_HEIGHT)

    def show_messages(self, messages):
        """Show whether ``messages`` (``protocol_messages``) holds any, and
        their text in the tooltip."""
        self._has_messages = bool(messages)
        lines = [
            f"{moment}: {messages[key]}"
            for key, moment in (
                (PROTOCOL_START_MESSAGE_KEY, "Before the protocol"),
                (PROTOCOL_END_MESSAGE_KEY, "After the protocol"),
            )
            if key in messages
        ]
        self.setToolTip("\n".join(lines) or NO_MESSAGES_TOOLTIP)
        self._restyle()

    def _restyle(self, *_):
        palette = theme_palette()
        color = palette.color(palette.ColorRole.Text)
        fill = with_alpha(color, 0)

        if self._has_messages:
            color = readable_accent(link_color(palette), palette)
            fill = with_alpha(color, 0.16)

        style = (
            f"{icon_button_style(palette, GLYPH_PX)}"
            " QToolButton { padding: 0;"
            f" border: 1px solid {css(with_alpha(color, 0.2))}; }}"
            f" QToolButton:enabled {{ color: {css(color)};"
            f" background: {css(fill)};"
            f" border-color: {css(with_alpha(color, 0.45))}; }}"
            f" QToolButton:enabled:hover {{ border-color: {css(color)};"
            f" background: {css(with_alpha(color, 0.1))}; }}"
            f" QToolButton:enabled:pressed {{"
            f" background: {css(with_alpha(color, 0.25))}; }}"
        )

        self.setStyleSheet(style)
