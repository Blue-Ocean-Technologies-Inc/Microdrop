# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TraitsUI layout for the Browse Plugins window: permanent channel tab strip,
compact per-channel header with contextual inline authentication/status panels,
package table + details pane. Pure presentation — the controller handles
actions and the models supply the data.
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
    UItem,
    VGroup,
    View,
    spring,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_COPY, ICON_MORE_VERT, ICON_REFRESH

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import EnumSelectColumn, ObjectColumn

# Local imports.
from .consts import CHANNEL_URL_TOOLTIP, INLINE_STATUS_STYLE_SHEET
from .dialog_styles import (
    icon_button_css,
    link_button_css,
    muted_label_css,
    outlined_button_css,
    primary_button_css,
    quiet_button_css,
    section_title_css,
    status_label_css,
    subsection_title_css,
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
    editable=True,
    show_column_labels=False,
)


def _channel_header_group():
    """Compact two-line channel identity header: title + status + actions on
    line 1, muted URL + copy icon on line 2."""
    return VGroup(
        HGroup(
            UItem("title", style="readonly", style_sheet=section_title_css()),
            UItem(
                "status_line",
                style="readonly",
                visible_when="status_is_muted",
                style_sheet=status_label_css(None),
            ),
            UItem(
                "status_line",
                style="readonly",
                visible_when="status_is_success",
                style_sheet=status_label_css("success"),
            ),
            UItem(
                "status_line",
                style="readonly",
                visible_when="status_is_warning",
                style_sheet=status_label_css("warning"),
            ),
            UItem(
                "status_line",
                style="readonly",
                visible_when="status_is_error",
                style_sheet=status_label_css("error"),
            ),
            UItem(
                "status_line",
                style="readonly",
                visible_when="status_is_info",
                style_sheet=status_label_css("info"),
            ),
            spring,
            UItem(
                "refresh_channel",
                editor=ButtonEditor(label=ICON_REFRESH),
                style_sheet=icon_button_css(18),
                enabled_when="not signing_in and not browser_sign_in_pending",
                tooltip="Refresh the plugin list from this channel",
            ),
            UItem(
                "open_menu",
                editor=ButtonEditor(label=ICON_MORE_VERT),
                style_sheet=icon_button_css(18),
                tooltip="Channel actions (copy URL, sign out, remove)",
            ),
        ),
        HGroup(
            UItem("channel_url", style="readonly", style_sheet=muted_label_css()),
            spring,
            UItem(
                "copy_url",
                editor=ButtonEditor(label=ICON_COPY),
                style_sheet=icon_button_css(15),
                tooltip="Copy channel URL",
            ),
        ),
    )


def _contextual_banners_group():
    """Inline panels shown only when a channel needs sign-in, is waiting on
    browser sign-in, was not found, or is showing cached offline data."""
    auth_panel = VGroup(
        Label("Sign in to access this channel", style_sheet=subsection_title_css()),
        UItem(
            "access_message",
            style="readonly",
            visible_when="credentials_rejected",
            style_sheet=status_label_css("error"),
        ),
        HGroup(
            UItem(
                "sign_in_with_browser",
                style_sheet=primary_button_css(),
                enabled_when="not signing_in",
            ),
            UItem(
                "toggle_token_panel",
                editor=ButtonEditor(label_value="token_toggle_label"),
                style_sheet=link_button_css(),
            ),
            spring,
            visible_when="browser_sign_in_available",
        ),
        HGroup(
            Item("token", label="Access token", enabled_when="not signing_in"),
            UItem(
                "sign_in",
                style_sheet=primary_button_css(),
                enabled_when="not signing_in",
                visible_when="not browser_sign_in_available",
            ),
            UItem(
                "sign_in",
                style_sheet=outlined_button_css(),
                enabled_when="not signing_in",
                visible_when="browser_sign_in_available",
            ),
            visible_when="show_token_input",
        ),
        UItem(
            "auth_scope_note",
            style="readonly",
            visible_when="auth_scope_note",
            style_sheet=muted_label_css(),
        ),
        show_border=True,
        visible_when="show_auth_panel",
    )

    browser_pending_panel = HGroup(
        Label(
            "Finish signing in in your browser…",
            style_sheet=status_label_css("info"),
        ),
        spring,
        UItem("cancel_browser_sign_in", style_sheet=quiet_button_css()),
        show_border=True,
        visible_when="show_browser_pending_banner",
    )

    not_found_panel = VGroup(
        Label("Channel not found", style_sheet=status_label_css("error")),
        UItem("access_message", style="readonly", visible_when="access_message"),
        UItem("not_found_guidance", style="readonly", style_sheet=muted_label_css()),
        HGroup(
            UItem(
                "remove_channel",
                style_sheet=outlined_button_css(),
                visible_when="removable",
            ),
            spring,
        ),
        show_border=True,
        visible_when="show_not_found_banner",
    )

    offline_banner = HGroup(
        Label(
            "Showing cached packages (offline)",
            style_sheet=status_label_css("warning"),
        ),
        spring,
        UItem("retry_fetch", style_sheet=outlined_button_css()),
        show_border=True,
        visible_when="show_offline_banner",
    )

    return VGroup(auth_panel, browser_pending_panel, not_found_panel, offline_banner)


def make_channel_page_view():
    """Build the View for one channel tab (a ``BrowsePluginsModel``)."""
    return View(
        VGroup(
            _channel_header_group(),
            _contextual_banners_group(),
            HSplit(
                UItem("packages", editor=_packages_table),
                UItem(
                    "details_text",
                    style="custom",
                    editor=HTMLEditor(open_externally=True),
                ),
            ),
        )
    )


def make_browse_view():
    """Build the Browse Plugins window View (a ``BrowseChannelsModel``)."""
    return View(
        VGroup(
            UItem(
                "tabs",
                style="custom",
                editor=ListEditor(
                    use_notebook=True,
                    page_name=".tab_label",
                    selected="selected_tab",
                    view=make_channel_page_view(),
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
        buttons=[install_action, close_action],
        title="Browse Plugins",
        width=780,
        height=520,
        resizable=True,
        kind="livemodal",
    )


#: One channel's tab (a BrowsePluginsModel).
channel_page_view = make_channel_page_view()

#: The Browse Plugins window (a BrowseChannelsModel).
browse_view = make_browse_view()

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
