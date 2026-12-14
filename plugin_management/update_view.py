# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TraitsUI layout for the launch update-check dialog: an updates section,
a new-plugins section, and a channels-not-checked section (each hides when
empty) + Update All / Later buttons. Pure presentation — the controller
handles the buttons; the model supplies the HTML row text."""

# Enthought library imports.
from traitsui.api import Action, Group, HTMLEditor, Item, UItem, VGroup, View

# Local imports.
from .consts import INLINE_STATUS_STYLE_SHEET

later_action = Action(name="Later", action="do_close")


def make_update_view(update_count=0):
    """Build the Plugin Updates dialog View with the update count on the
    Update All button."""
    label = f"Update All ({update_count})" if update_count else "Update All"
    update_all_action = Action(
        name=label,
        action="update_all",
        visible_when="object.has_updates",
        enabled_when="not object.busy",
    )

    return View(
        VGroup(
            Group(
                Item(
                    "updates_html",
                    show_label=False,
                    style="custom",
                    editor=HTMLEditor(),
                ),
                label="Updates available",
                show_border=True,
                visible_when="has_updates",
            ),
            Group(
                Item(
                    "new_plugins_html",
                    show_label=False,
                    style="custom",
                    editor=HTMLEditor(),
                ),
                label="New plugins available",
                show_border=True,
                visible_when="has_new",
            ),
            Group(
                Item(
                    "failed_channels_html",
                    show_label=False,
                    style="custom",
                    editor=HTMLEditor(),
                ),
                label="Channels not checked",
                show_border=True,
                visible_when="has_failed_channels",
            ),
            UItem(
                "status_text",
                style="readonly",
                visible_when="busy",
                style_sheet=INLINE_STATUS_STYLE_SHEET,
            ),
        ),
        buttons=[update_all_action, later_action],
        title="Plugin Updates",
        kind="livemodal",
        width=460,
        height=340,
    )


update_view = make_update_view()
