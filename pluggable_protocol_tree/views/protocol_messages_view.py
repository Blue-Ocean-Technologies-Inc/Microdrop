# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The mail glyph beside Repeat Protocol and the dialog it opens, where the
protocol's own start and end messages are set."""

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets
from traitsui.api import OKCancelButtons, TextEditor, UItem, VGroup, View

# Microdrop package imports.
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

# Microdrop utils imports.
from microdrop_utils.status_chip import follow_theme

#: Side of the button and size of its glyph, px; the status row is 20 high.
BUTTON_SIDE = 22
GLYPH_PX = 18

NO_MESSAGES_TOOLTIP = "Set messages to show before and after the protocol"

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
    """Mail glyph, accented and tinted once the protocol has a message."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self._has_messages = False

        self.setText(ICON_MAIL)
        self.setFixedSize(BUTTON_SIDE, BUTTON_SIDE)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.show_messages({})

        follow_theme(self._restyle)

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
        style = f"{icon_button_style(palette, GLYPH_PX)} QToolButton {{ padding: 0; }}"

        if self._has_messages:
            accent = readable_accent(link_color(palette), palette)
            style += (
                f" QToolButton:enabled {{ color: {css(accent)};"
                f" background: {css(with_alpha(accent, 0.16))}; }}"
            )

        self.setStyleSheet(style)
