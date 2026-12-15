# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TraitsUI layout for the Manage Plugins window: a Tabbed view with an
"Available Groups" tab (checkbox-per-group loader) and an "Installed Packages"
tab (a table split with a details pane, like the Browse Plugins window). Pure
presentation — the controller (a Handler) handles the buttons + per-row actions;
the model supplies ``rows`` / ``installed_rows`` / ``installed_details_text``."""

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets
from traitsui.api import (
    Action,
    ButtonEditor,
    CustomEditor,
    Group,
    HGroup,
    HSplit,
    HTMLEditor,
    Item,
    Tabbed,
    TableEditor,
    UItem,
    VGroup,
    View,
    spring,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_BLOCK, ICON_LOCK, ICON_REFRESH

# Microdrop utils imports.
from microdrop_utils.plugin_access_decisions import LOCK_PENDING
from microdrop_utils.traitsui_qt_helpers import (
    CustomCheckboxColumn,
    GlyphActionColumn,
)

# Local imports.
from .access_model import locked_choice_tooltip, pending_tooltip_for_channel
from .dialog_styles import (
    DESKTOP_GLYPH_PX,
    glyph_font,
    icon_button_css,
    muted_cell_color,
    primary_button_css,
    status_label_css,
    styled_label,
)
from .installed_table import (
    LockedRowTextColumn,
    click_lock,
    installed_table_editor,
    sign_in_action_tooltip,
)

# Buttons -> Handler methods of the same `action` name.
install_action = Action(name="Browse Plugins…", action="install_plugin")
close_action = Action(name="Close", action="do_close")


def _make_installed_refresh_toolbar(parent, editor):
    """Tab-scoped icon toolbar carrying the Refresh action, styled by
    ``style_icon_toolbar`` in ``ManagePluginsController.init``."""
    toolbar = QtWidgets.QToolBar()
    toolbar.setMovable(False)
    toolbar.setFloatable(False)
    toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
    toolbar.setContentsMargins(0, 0, 0, 0)

    action = toolbar.addAction(ICON_REFRESH)
    action.setToolTip("Refresh plugins")
    action.setObjectName("refresh_installed_action")
    action.triggered.connect(
        lambda _checked=False: setattr(editor.ui.handler, "refresh_installed_btn", True)
    )
    widget = toolbar.widgetForAction(action)

    if widget is not None:
        widget.setToolTip("Refresh plugins")
        widget.setAccessibleName("Refresh plugins")
        widget.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

    return toolbar


_INSTALLED_HELP = (
    "Installed plugin packages. Open docs, switch the version "
    "(installs that build), upgrade to latest, or uninstall. "
    "Changes apply immediately when they can; otherwise you "
    "are offered a relaunch, with the reason."
)


class GroupCheckboxColumn(CustomCheckboxColumn):
    """Group toggle checkbox using the unified plugin-dialog glyph size and
    state-aware tooltips. A locked group shows a muted crossed-out glyph in
    place of either checkbox state, ignores clicks, and names its frozen
    saved choice in the tooltip."""

    def traits_init(self):
        super().traits_init()
        self.text_font = glyph_font(DESKTOP_GLYPH_PX)

    def get_value(self, object):
        if getattr(object, "locked", False):
            return ICON_BLOCK

        return super().get_value(object)

    def get_text_color(self, object):
        if getattr(object, "locked", False):
            return muted_cell_color()

        return super().get_text_color(object)

    def get_tooltip(self, object):
        name = getattr(object, "label", "") or getattr(object, "name", "group")

        if getattr(object, "lock_kind", "") == LOCK_PENDING:
            return pending_tooltip_for_channel(getattr(object, "channel_url", ""))

        if getattr(object, "locked", False):
            return locked_choice_tooltip(name, getattr(object, "saved_enabled", False))

        return (
            f"Disable {name}" if getattr(object, "enabled", False) else f"Enable {name}"
        )

    def on_click(self, object):
        if getattr(object, "locked", False):
            return

        super().on_click(object)


class GroupLockColumn(GlyphActionColumn):
    """Lock glyph beside locked plugin groups, in the actionable colour: it is
    the row's lock action (Sign in for sign-in locks), kept apart from the
    crossed-out checkbox."""

    def traits_init(self):
        super().traits_init()
        self.text_font = glyph_font(DESKTOP_GLYPH_PX)

    def get_value(self, object):
        return ICON_LOCK if getattr(object, "locked", False) else ""

    def get_tooltip(self, object):
        if not getattr(object, "locked", False):
            return ""

        return sign_in_action_tooltip(object)

    def on_click(self, object):
        if getattr(object, "locked", False):
            click_lock(object)


groups_table = TableEditor(
    columns=[
        GroupCheckboxColumn(
            name="enabled",
            label="Enabled",
            editable=False,
            horizontal_alignment="center",
        ),
        LockedRowTextColumn(name="label", label="Plugin group", editable=False),
        GroupLockColumn(
            name="sign_in",
            label="Access",
            editable=False,
            horizontal_alignment="center",
        ),
    ],
    editable=True,
    sortable=False,
    auto_size=True,  # size columns to their contents so no cell text is clipped
)

manage_plugins_view = View(
    VGroup(
        Tabbed(
            VGroup(
                styled_label(
                    "Tick a group and Apply to load it now; untick to unload. "
                    "Choices persist across launches.",
                    "muted",
                ),
                UItem("rows", editor=groups_table),
                HGroup(
                    spring,
                    UItem(
                        "handler.apply_groups",
                        style_sheet=primary_button_css(),
                        enabled_when="not busy",
                    ),
                ),
                label="Available Groups",
            ),
            VGroup(
                HGroup(
                    UItem(
                        "handler.refresh_installed_btn",
                        editor=CustomEditor(_make_installed_refresh_toolbar),
                        enabled_when="not loading_installed and not busy",
                    ),
                    spring,
                ),
                UItem(
                    "loading_installed_message",
                    style="readonly",
                    visible_when="loading_installed",
                    style_sheet=status_label_css("info"),
                ),
                HSplit(
                    # Left: the table + a chevron button that collapses
                    # the details pane. The controller owns the toggle state and
                    # gap-tightening (ManagePluginsController). Collapsed by default.
                    HGroup(
                        Item(
                            "installed_rows",
                            show_label=False,
                            editor=installed_table_editor,
                            tooltip=_INSTALLED_HELP,
                        ),
                        VGroup(
                            spring,
                            UItem(
                                "handler.toggle_details",
                                editor=ButtonEditor(
                                    label_value="handler.details_btn_label"
                                ),
                                style_sheet=icon_button_css(20),
                                tooltip="Show details",
                            ),
                            spring,
                        ),
                    ),
                    Group(
                        Item(
                            "installed_details_text",
                            show_label=False,
                            style="custom",
                            editor=HTMLEditor(open_externally=True),
                        ),
                        visible_when="handler.details_shown",
                    ),
                ),
                label="Installed Packages",
            ),
        ),
        UItem(
            "status_text",
            style="readonly",
            visible_when="busy",
            style_sheet=status_label_css("info"),
        ),
    ),
    title="Manage Plugins",
    width=760,
    height=420,
    resizable=True,
    buttons=[install_action, close_action],
    kind="livemodal",
)
