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
searchable package table with column headings and installed/update markers, and
a themed details pane with collapsed technical metadata.
"""

# Enthought library imports.
from pyface.qt import QtGui
from traitsui.api import (
    Action,
    ButtonEditor,
    HGroup,
    HSplit,
    HTMLEditor,
    Item,
    Label,
    ListEditor,
    TableEditor,
    TextEditor,
    UItem,
    VGroup,
    View,
    spring,
)

# Microdrop style imports.
from microdrop_style.colors import INFO_COLOR, SUCCESS_COLOR
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.icons.icons import (
    ICON_CHECK,
    ICON_COPY,
    ICON_MORE_VERT,
    ICON_REFRESH,
    ICON_SEARCH,
    ICON_UPGRADE,
)

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import EnumSelectColumn, ObjectColumn

# Local imports.
from .add_channel_dialog import add_channel_view, make_add_channel_view
from .consts import INLINE_STATUS_STYLE_SHEET
from .dialog_styles import (
    icon_button_css,
    icon_label_css,
    muted_label_css,
    outlined_button_css,
    primary_button_css,
    quiet_button_css,
    section_title_css,
    status_label_css,
    subsection_title_css,
)

install_action = Action(
    name="Install",
    action="install_selected",
    enabled_when="object.can_install_selected",
)
close_action = Action(name="Close", action="do_close")


class PackageStatusColumn(ObjectColumn):
    """Read-only Material-glyph status marker: installed or update available."""

    def traits_init(self):
        self.editable = False
        self.horizontal_alignment = "center"
        font = QtGui.QFont(ICON_FONT_FAMILY)
        font.setPixelSize(18)
        self.text_font = font

    def get_value(self, object):
        if object.update_available:
            return ICON_UPGRADE

        if object.installed:
            return ICON_CHECK

        return ""

    def get_text_color(self, object):
        if object.update_available:
            return INFO_COLOR

        if object.installed:
            return SUCCESS_COLOR

        return super().get_text_color(object)

    def get_tooltip(self, object):
        if object.update_available:
            return f"Update to {object.update_target_version}"

        if object.installed:
            ver = object.installed_version or object.version

            return f"Installed {ver}".strip()

        return ""


_packages_table = TableEditor(
    columns=[
        ObjectColumn(name="name", label="Package", editable=False),
        EnumSelectColumn(
            name="version", label="Version", values_name="available_versions"
        ),
        PackageStatusColumn(name="status_text", label="Status", editable=False),
    ],
    selected="selected",
    selection_mode="row",
    editable=True,
    show_column_labels=True,
    auto_size=True,
)


def _channel_header_group():
    """Compact two-line channel identity header."""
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
    """Inline panels for sign-in, browser pending, not found, offline, and
    unrecoverable fetch errors."""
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
                editor=ButtonEditor(label_value="token_toggle_glyph"),
                style_sheet=icon_button_css(20),
                tooltip="Show / Hide access token",
            ),
            UItem(
                "token_toggle_label",
                style="readonly",
                style_sheet=muted_label_css(),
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

    fetch_error_panel = VGroup(
        spring,
        HGroup(
            spring,
            Label("Could not load channel", style_sheet=status_label_css("error")),
            spring,
        ),
        HGroup(
            spring,
            UItem("fetch_error_message", style="readonly"),
            spring,
        ),
        HGroup(
            spring,
            UItem("retry_fetch", style_sheet=outlined_button_css()),
            spring,
        ),
        spring,
        visible_when="has_fetch_error",
    )

    return VGroup(
        auth_panel,
        browser_pending_panel,
        not_found_panel,
        offline_banner,
        fetch_error_panel,
    )


def _package_browser_group():
    """Search bar + loading line + master/detail split with empty states and
    collapsed technical metadata."""
    search_bar = HGroup(
        Label(ICON_SEARCH, style_sheet=icon_label_css(None, pixel_size=18)),
        UItem(
            "search_query",
            editor=TextEditor(placeholder="Search plugins…"),
        ),
        UItem(
            "package_count_label",
            style="readonly",
            style_sheet=muted_label_css(),
        ),
    )

    left_pane = VGroup(
        UItem(
            "filtered_packages",
            editor=_packages_table,
            visible_when="show_table",
        ),
        VGroup(
            spring,
            HGroup(
                spring,
                UItem(
                    "empty_state_message",
                    style="readonly",
                    style_sheet=muted_label_css(),
                ),
                spring,
            ),
            spring,
            visible_when="show_empty_state",
        ),
    )

    right_pane = VGroup(
        VGroup(
            spring,
            HGroup(
                spring,
                Label(
                    "Select a plugin to see its details.",
                    style_sheet=muted_label_css(),
                ),
                spring,
            ),
            spring,
            visible_when="show_no_selection",
        ),
        VGroup(
            HGroup(
                UItem(
                    "install_current",
                    editor=ButtonEditor(label_value="install_button_label"),
                    style_sheet=primary_button_css(),
                    visible_when="can_install_selection",
                    enabled_when="can_install_selection and not busy",
                ),
                spring,
            ),
            UItem(
                "details_summary_html",
                style="custom",
                editor=HTMLEditor(open_externally=True),
            ),
            HGroup(
                UItem(
                    "toggle_metadata",
                    editor=ButtonEditor(label_value="metadata_toggle_glyph"),
                    style_sheet=icon_button_css(20),
                    tooltip="Show / Hide package metadata",
                ),
                Label("Package metadata", style_sheet=muted_label_css()),
                spring,
            ),
            UItem(
                "details_metadata_html",
                style="custom",
                editor=HTMLEditor(open_externally=True),
                visible_when="metadata_expanded",
            ),
            visible_when="has_selection",
        ),
    )

    return VGroup(
        search_bar,
        UItem(
            "loading_message",
            style="readonly",
            visible_when="loading",
            style_sheet=status_label_css("info"),
        ),
        UItem(
            "all_installed_notice",
            style="readonly",
            visible_when="all_installed_notice",
            style_sheet=muted_label_css(),
        ),
        HSplit(left_pane, right_pane),
        visible_when="show_browser_body",
    )


def make_channel_page_view():
    """Build the View for one channel tab (a ``BrowsePluginsModel``)."""
    return View(
        VGroup(
            _channel_header_group(),
            _contextual_banners_group(),
            _package_browser_group(),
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
        width=820,
        height=540,
        resizable=True,
        kind="livemodal",
    )


#: One channel's tab (a BrowsePluginsModel).
channel_page_view = make_channel_page_view()

#: The Browse Plugins window (a BrowseChannelsModel).
browse_view = make_browse_view()

__all__ = [
    "add_channel_view",
    "browse_view",
    "channel_page_view",
    "make_add_channel_view",
    "make_browse_view",
    "make_channel_page_view",
]
