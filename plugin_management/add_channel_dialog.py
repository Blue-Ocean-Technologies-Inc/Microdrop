# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Add Plugin Channel dialog: focused URL field with Paste, live validation
preview, examples, and 'Open existing channel' for duplicates."""

# Enthought library imports.
from pyface.qt import QtWidgets
from traitsui.api import (
    Action,
    ButtonEditor,
    Handler,
    HGroup,
    Label,
    TextEditor,
    UItem,
    VGroup,
    View,
    spring,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_PASTE

# Local imports.
from .consts import CHANNEL_URL_EXAMPLE, CHANNEL_URL_TOOLTIP
from .dialog_styles import (
    icon_button_css,
    muted_label_css,
    outlined_button_css,
    status_label_css,
    subsection_title_css,
)

_EXAMPLES_TEXT = (
    "https://prefix.dev/acme/tools\nhttps://prefix.dev/channels/@acme/tools"
)


class AddChannelHandler(Handler):
    """Focuses the URL input, pastes from the clipboard, and closes on
    Add / Cancel / Open existing channel."""

    def init(self, info):
        control = getattr(info.ui, "control", None)

        if control is not None:
            edits = control.findChildren(QtWidgets.QLineEdit)

            if edits:
                edits[0].setFocus()

        return True

    def object_paste_url_changed(self, info):
        clipboard = QtWidgets.QApplication.clipboard()

        if clipboard is not None:
            text = clipboard.text().strip()

            if text:
                info.object.url = text

    def object_open_existing_changed(self, info):
        info.object.open_existing_requested = True
        info.ui.result = False
        info.ui.dispose()

    def do_add(self, info):
        if not info.object.is_valid:
            return

        info.ui.result = True
        info.ui.dispose()

    def do_cancel(self, info):
        info.ui.result = False
        info.ui.dispose()


def make_add_channel_view():
    """Build the Add Plugin Channel dialog View (a ``ChannelUrlEntry``)."""
    cancel_action = Action(name="Cancel", action="do_cancel")
    add_action = Action(
        name="Add Channel",
        action="do_add",
        enabled_when="object.is_valid",
    )

    return View(
        VGroup(
            Label("Channel URL", style_sheet=subsection_title_css()),
            HGroup(
                UItem(
                    "url",
                    editor=TextEditor(auto_set=True, placeholder=CHANNEL_URL_EXAMPLE),
                    tooltip=CHANNEL_URL_TOOLTIP,
                ),
                UItem(
                    "paste_url",
                    editor=ButtonEditor(label=ICON_PASTE),
                    style_sheet=icon_button_css(16),
                    tooltip="Paste URL from clipboard",
                ),
            ),
            UItem(
                "validation_message",
                style="readonly",
                visible_when="is_neutral",
                style_sheet=muted_label_css(),
            ),
            VGroup(
                UItem(
                    "validation_message",
                    style="readonly",
                    style_sheet=status_label_css("success"),
                ),
                UItem(
                    "normalized_url",
                    style="readonly",
                    style_sheet=muted_label_css(),
                ),
                visible_when="is_valid",
            ),
            VGroup(
                UItem(
                    "validation_message",
                    style="readonly",
                    style_sheet=status_label_css("warning"),
                ),
                UItem(
                    "normalized_url",
                    style="readonly",
                    style_sheet=muted_label_css(),
                ),
                HGroup(
                    UItem("open_existing", style_sheet=outlined_button_css()),
                    spring,
                ),
                visible_when="is_duplicate",
            ),
            UItem(
                "validation_message",
                style="readonly",
                visible_when="is_error",
                style_sheet=status_label_css("error"),
            ),
            Label("Examples", style_sheet=subsection_title_css()),
            Label(_EXAMPLES_TEXT, style_sheet=muted_label_css()),
        ),
        handler=AddChannelHandler(),
        buttons=[cancel_action, add_action],
        title="Add Plugin Channel",
        kind="livemodal",
        width=520,
        resizable=True,
    )


#: The Add Channel dialog (a ChannelUrlEntry).
add_channel_view = make_add_channel_view()
