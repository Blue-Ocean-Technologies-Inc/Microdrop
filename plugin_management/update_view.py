# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TraitsUI layout for the launch update-check dialog: an updates section
("name  2.0 → 2.1  channel" rows), a new-plugins section, and a channels-not-
checked section with a Sign in recovery button per failed channel (each hides
when empty) + "Update N plugins" / Later buttons."""

# Enthought library imports.
from traitsui.api import (
    Action,
    HGroup,
    HTMLEditor,
    InstanceEditor,
    Item,
    Label,
    ListEditor,
    UItem,
    VGroup,
    View,
    spring,
)

# Local imports.
from .consts import INLINE_STATUS_STYLE_SHEET
from .dialog_styles import (
    banner_style_sheet,
    icon_label_css,
    outlined_button_css,
    status_label_css,
    subsection_title_css,
)
from .update_model import format_update_button_label

later_action = Action(name="Later", action="do_close")


def _failed_channel_row_view():
    """Single failed-channel line with an inline Sign in button when needed."""
    return View(
        HGroup(
            UItem(
                "status_glyph",
                style="readonly",
                style_sheet=icon_label_css("warning", pixel_size=18),
            ),
            UItem(
                "message",
                style="readonly",
                style_sheet=status_label_css("warning"),
            ),
            spring,
            UItem(
                "sign_in",
                style_sheet=outlined_button_css(),
                visible_when="access_refused",
            ),
        )
    )


def make_update_view(update_count=0):
    """Build the Plugin Updates dialog View with the update count on the
    primary Update button."""
    label = format_update_button_label(update_count)
    update_all_action = Action(
        name=label,
        action="update_all",
        visible_when="object.has_updates",
        enabled_when="not object.busy",
    )

    return View(
        VGroup(
            VGroup(
                UItem(
                    "updates_heading",
                    style="readonly",
                    style_sheet=subsection_title_css(),
                ),
                Item(
                    "updates_html",
                    show_label=False,
                    style="custom",
                    editor=HTMLEditor(),
                ),
                visible_when="has_updates",
            ),
            VGroup(
                Label("New plugins available", style_sheet=subsection_title_css()),
                Item(
                    "new_plugins_html",
                    show_label=False,
                    style="custom",
                    editor=HTMLEditor(),
                ),
                visible_when="has_new",
            ),
            VGroup(
                UItem(
                    "failed_channel_rows",
                    style="custom",
                    editor=ListEditor(
                        style="custom",
                        mutable=False,
                        editor=InstanceEditor(view=_failed_channel_row_view()),
                    ),
                ),
                id="status_banner",
                style_sheet=banner_style_sheet("warning"),
                visible_when="has_failed_channels",
            ),
            UItem(
                "status_text",
                style="readonly",
                visible_when="busy",
                style_sheet=INLINE_STATUS_STYLE_SHEET,
            ),
        ),
        buttons=[later_action, update_all_action],
        title="Plugin Updates",
        kind="livemodal",
        width=520,
        height=360,
        resizable=True,
    )


update_view = make_update_view()
