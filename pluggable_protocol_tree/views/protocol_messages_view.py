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
from traitsui.api import OKCancelButtons, TextEditor, UItem, VGroup, View

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    PROTOCOL_END_MESSAGE_KEY,
    PROTOCOL_START_MESSAGE_KEY,
)
from pluggable_protocol_tree.views.protocol_dialog_button import ProtocolDialogButton

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_MAIL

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


class ProtocolMessagesButton(ProtocolDialogButton):
    """The mail glyph, accented once the protocol has a message."""

    def __init__(self, parent=None):
        super().__init__(ICON_MAIL, parent)

        self.show_messages({})

    def show_messages(self, messages):
        """Show whether ``messages`` (``protocol_messages``) holds any, and
        their text in the tooltip."""
        lines = [
            f"{moment}: {messages[key]}"
            for key, moment in (
                (PROTOCOL_START_MESSAGE_KEY, "Before the protocol"),
                (PROTOCOL_END_MESSAGE_KEY, "After the protocol"),
            )
            if key in messages
        ]
        self.setToolTip("\n".join(lines) or NO_MESSAGES_TOOLTIP)
        self.set_accented(bool(messages))
