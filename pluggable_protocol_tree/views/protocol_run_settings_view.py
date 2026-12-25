# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The gear beside the messages button and the dialog it opens, where the
settings of how the protocol runs are set."""

# Enthought library imports.
from traitsui.api import Item, OKCancelButtons, VGroup, View

# Microdrop package imports.
from pluggable_protocol_tree.views.protocol_dialog_button import ProtocolDialogButton

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_SETTINGS

protocol_run_settings_view = View(
    # One outer group: groups side by side in a View become tabs.
    VGroup(
        VGroup(
            Item("step_message_timing", label="Show a step's message"),
            Item("group_message_timing", label="Show a group's message"),
            label="Message Column",
            show_border=True,
        ),
    ),
    title="Protocol Run Settings",
    buttons=OKCancelButtons,
    kind="livemodal",
    resizable=True,
    width=340,
)


class ProtocolRunSettingsButton(ProtocolDialogButton):
    """The gear, with the settings in force in its tooltip."""

    def __init__(self, parent=None):
        super().__init__(ICON_SETTINGS, parent)

    def show_settings(self, step_message_timing, group_message_timing):
        self.setToolTip(
            "Protocol run settings\n"
            f"Step messages: {step_message_timing.lower()}\n"
            f"Group messages: {group_message_timing.lower()}"
        )
