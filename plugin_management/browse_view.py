# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TraitsUI layout for the Browse Plugins window: one tab per channel, each
a table of the channel's packages (name/version) + a read-only details panel
that fills automatically for the selected row, plus — for an added channel —
its URL, a sign-in prompt when it refused access ("Sign in with browser" on
prefix.dev, an access token everywhere) or a note when nothing is at its
address, and a Remove button. Pure
presentation — the controller handles the buttons; the models supply the
data.
"""

# Enthought library imports.
from traitsui.api import (
    Action,
    ButtonEditor,
    HGroup,
    HSplit,
    HTMLEditor,
    Item,
    Label,
    ListEditor,
    OKCancelButtons,
    TableEditor,
    ToolBar,
    UItem,
    VGroup,
    View,
    spring,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_MORE_VERT, ICON_REFRESH

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import EnumSelectColumn, ObjectColumn

# Local imports.
from .consts import CHANNEL_URL_TOOLTIP, INLINE_STATUS_STYLE_SHEET

# The Refresh action's label is the Material Symbols refresh glyph; the
# controller renders it by applying the icon font to the toolbar.
refresh_action = Action(
    name=ICON_REFRESH,
    action="refresh",
    tooltip="Refresh the plugin list from the channel",
    enabled_when="not object.selected_tab_signing_in",
)
install_action = Action(
    name="Install", action="install_selected", enabled_when="not object.busy"
)
close_action = Action(name="Close", action="do_close")

_packages_table = TableEditor(
    columns=[
        ObjectColumn(name="name", label="Name", editable=False),
        EnumSelectColumn(
            name="version", label="Version", values_name="available_versions"
        ),
    ],
    selected="selected",
    selection_mode="row",
    editable=True,  # the version cell edits into a dropdown
    show_column_labels=False,
)

#: One channel's tab (a BrowsePluginsModel).
channel_page_view = View(
    VGroup(
        HGroup(
            Item(
                "channel_url",
                label="Channel",
                style="readonly",
                visible_when="removable",
            ),
            spring,
            UItem(
                "open_menu",
                editor=ButtonEditor(label=ICON_MORE_VERT),
                tooltip="Channel actions (copy URL, sign out, remove)",
            ),
        ),
        UItem(
            "loading_message",
            style="readonly",
            visible_when="loading",
            style_sheet=INLINE_STATUS_STYLE_SHEET,
        ),
        UItem(
            "stale_message",
            style="readonly",
            visible_when="stale_message",
            style_sheet=INLINE_STATUS_STYLE_SHEET,
        ),
        UItem("access_message", style="readonly", visible_when="access_message"),
        VGroup(
            HGroup(
                UItem("sign_in_with_browser"),
                spring,
                visible_when="browser_sign_in_available",
            ),
            Label("Use a token instead:", visible_when="browser_sign_in_available"),
            HGroup(
                Item("token", label="Access token", enabled_when="not signing_in"),
                UItem("sign_in", enabled_when="not signing_in"),
            ),
            visible_when="needs_sign_in",
        ),
        HSplit(
            UItem("packages", editor=_packages_table),
            UItem(
                "details_text",
                style="custom",
                editor=HTMLEditor(open_externally=True),
            ),
        ),
    ),
)

#: The Browse Plugins window (a BrowseChannelsModel).
browse_view = View(
    VGroup(
        UItem(
            "tabs",
            style="custom",
            editor=ListEditor(
                use_notebook=True,
                page_name=".tab_label",
                selected="selected_tab",
                view=channel_page_view,
                deletable=False,
            ),
        ),
        UItem(
            "status_text",
            style="readonly",
            visible_when="busy",
            style_sheet=INLINE_STATUS_STYLE_SHEET,
        ),
    ),
    toolbar=ToolBar(refresh_action, show_tool_names=True),
    buttons=[install_action, close_action],
    title="Browse Plugins",
    kind="livemodal",
)

#: The Add Channel dialog (a ChannelUrlEntry).
add_channel_view = View(
    Item(
        "url",
        label="Channel URL",
        tooltip=CHANNEL_URL_TOOLTIP,
    ),
    buttons=OKCancelButtons,
    title="Add Plugin Channel",
    kind="livemodal",
    width=480,
)
