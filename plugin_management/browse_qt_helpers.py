# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Isolated Qt helpers for the Browse Plugins window.

Handles the small places where TraitsUI cannot reach directly:
- channel tab icons, tooltips, thin selection underline, and corner Add Channel
  button on the notebook's ``QTabWidget``
- the per-channel overflow (⋮) menu
- copying a channel URL to the system clipboard
"""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets

# Microdrop style imports.
from microdrop_style import colour_roles, panel_theme
from microdrop_style.colors import PRIMARY_COLOR
from microdrop_style.icons.icons import (
    ICON_ADD,
    ICON_CHECK_CIRCLE,
    ICON_ERROR,
    ICON_LINK_OFF,
    ICON_LOCK,
    ICON_PLAYLIST_REMOVE,
    ICON_PUBLIC,
    ICON_SYNC,
    ICON_SYNC_PROBLEM,
)
from microdrop_style.palette_helpers import css, glyph_pixmap

# Local imports.
from .consts import (
    BUILTIN_CHANNEL_TOOLTIP,
    CHANNEL_ACCESS_BROWSER_PENDING,
    CHANNEL_ACCESS_CREDENTIALS_REJECTED,
    CHANNEL_ACCESS_FETCHING,
    CHANNEL_ACCESS_NOT_FOUND,
    CHANNEL_ACCESS_OFFLINE,
    CHANNEL_ACCESS_PUBLIC,
    CHANNEL_ACCESS_SIGN_IN_REQUIRED,
    CHANNEL_ACCESS_SIGNED_IN,
)

#: Tab badge (glyph, severity key or None for muted) per channel access state.
_TAB_BADGES = {
    CHANNEL_ACCESS_PUBLIC: (ICON_PUBLIC, None),
    CHANNEL_ACCESS_SIGNED_IN: (ICON_CHECK_CIRCLE, "success"),
    CHANNEL_ACCESS_SIGN_IN_REQUIRED: (ICON_LOCK, "warning"),
    CHANNEL_ACCESS_CREDENTIALS_REJECTED: (ICON_LOCK, "error"),
    CHANNEL_ACCESS_BROWSER_PENDING: (ICON_SYNC, "info"),
    CHANNEL_ACCESS_NOT_FOUND: (ICON_ERROR, "error"),
    CHANNEL_ACCESS_OFFLINE: (ICON_SYNC_PROBLEM, "warning"),
    CHANNEL_ACCESS_FETCHING: (ICON_SYNC, "info"),
}

#: Human-readable tooltip suffix per non-public access state.
_STATE_TOOLTIPS = {
    CHANNEL_ACCESS_SIGNED_IN: "Signed in",
    CHANNEL_ACCESS_SIGN_IN_REQUIRED: "Sign-in required",
    CHANNEL_ACCESS_CREDENTIALS_REJECTED: "Credentials rejected",
    CHANNEL_ACCESS_BROWSER_PENDING: "Finish signing in in your browser",
    CHANNEL_ACCESS_NOT_FOUND: "Channel not found",
    CHANNEL_ACCESS_OFFLINE: "Offline — showing cached packages",
    CHANNEL_ACCESS_FETCHING: "Refreshing…",
}


def find_channel_tab_widget(control):
    """Return the notebook ``QTabWidget`` inside ``control``, or None."""
    if control is None:
        return None

    widgets = control.findChildren(QtWidgets.QTabWidget)

    return widgets[0] if widgets else None


def _tab_strip_style_sheet(palette):
    """Lightweight tab-strip style with a thin PRIMARY_COLOR selection underline."""
    border = css(panel_theme.card_border(palette))
    muted = css(panel_theme.muted_text(palette))
    text = css(palette.color(QtGui.QPalette.ColorRole.Text))

    return (
        "QTabWidget::pane {"
        f" border: none; border-top: 1px solid {border};"
        " }"
        " QTabBar::tab {"
        f" color: {muted}; background: transparent; border: none;"
        " border-bottom: 2px solid transparent;"
        " padding: 6px 12px; margin-right: 2px;"
        " }"
        " QTabBar::tab:selected {"
        f" color: {text}; font-weight: 600;"
        f" border-bottom: 2px solid {PRIMARY_COLOR};"
        " }"
        " QTabBar::tab:hover:!selected {"
        f" color: {text};"
        " }"
    )


def configure_channel_tab_strip(tab_widget, on_add_channel):
    """Style ``tab_widget`` as a permanent channel strip with a corner Add
    Channel button. Safe to call once from ``Handler.init``."""
    if tab_widget is None:
        return None

    palette = panel_theme.theme_palette()
    tab_widget.setTabBarAutoHide(False)
    tab_widget.setDocumentMode(True)
    tab_widget.setUsesScrollButtons(True)
    tab_widget.setStyleSheet(_tab_strip_style_sheet(palette))

    add_btn = QtWidgets.QToolButton(tab_widget)
    add_btn.setText(ICON_ADD)
    add_btn.setObjectName("add_channel_button")
    add_btn.setStyleSheet(
        panel_theme.icon_button_style(palette, pixel_size=20, selector="QToolButton")
    )
    add_btn.setToolTip("Add channel")
    add_btn.setAccessibleName("Add channel")
    add_btn.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
    add_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    add_btn.clicked.connect(lambda _checked=False: on_add_channel())

    corner = QtWidgets.QWidget(tab_widget)
    layout = QtWidgets.QHBoxLayout(corner)
    layout.setContentsMargins(4, 2, 4, 2)
    layout.addWidget(add_btn)
    tab_widget.setCornerWidget(corner, QtCore.Qt.Corner.TopRightCorner)

    return add_btn


def _tab_badge_icon(access_state, palette):
    """Return a QIcon for ``access_state``."""
    spec = _TAB_BADGES.get(access_state)

    if spec is None:
        return QtGui.QIcon()

    glyph, severity = spec

    if severity is None:
        color = panel_theme.muted_text(palette)
    else:
        color = panel_theme.role_color(palette, colour_roles.SEVERITY[severity])

    return QtGui.QIcon(glyph_pixmap(glyph, 16, color))


def _tab_tooltip(tab):
    """Tooltip text for ``tab`` on the tab strip."""
    if tab.is_public:
        return BUILTIN_CHANNEL_TOOLTIP

    status = _STATE_TOOLTIPS.get(tab.access_state, "")

    if status:
        return f"{tab.channel_url}\n{status}"

    return tab.channel_url


def sync_channel_tabs(tab_widget, tabs):
    """Update tab icons and tooltips on ``tab_widget`` to match ``tabs``."""
    if tab_widget is None:
        return

    palette = panel_theme.theme_palette()
    count = min(tab_widget.count(), len(tabs))

    for index in range(count):
        tab = tabs[index]
        tab_widget.setTabIcon(index, _tab_badge_icon(tab.access_state, palette))
        tab_widget.setTabToolTip(index, _tab_tooltip(tab))


def copy_to_clipboard(text):
    """Copy ``text`` to the system clipboard."""
    clipboard = QtWidgets.QApplication.clipboard()

    if clipboard is not None:
        clipboard.setText(text or "")


def find_tab_button_by_glyph(tab_widget, tab_index, glyphs):
    """Return the first ``QPushButton`` inside ``tab_widget``'s page
    ``tab_index`` whose text is in ``glyphs``, or None."""
    if tab_widget is None or tab_index < 0 or tab_index >= tab_widget.count():
        return None

    page = tab_widget.widget(tab_index)

    if page is None:
        return None

    for button in page.findChildren(QtWidgets.QPushButton):
        if button.text() in glyphs:
            return button

    return None


def show_channel_overflow_menu(
    tab,
    *,
    parent=None,
    on_sign_out=None,
    on_remove_channel=None,
    anchor=None,
):
    """Pop up the overflow menu for ``tab``, anchored to its trigger button."""
    if not tab.removable:
        return

    menu = QtWidgets.QMenu(parent)
    palette = panel_theme.theme_palette()
    icon_color = panel_theme.muted_text(palette)

    sign_out_action = menu.addAction(
        QtGui.QIcon(glyph_pixmap(ICON_LINK_OFF, 18, icon_color)),
        f"Sign out of {tab.host}…",
    )
    sign_out_action.setEnabled(not tab.signing_in)

    if on_sign_out is not None:
        sign_out_action.triggered.connect(lambda _checked=False: on_sign_out(tab))

    remove_action = menu.addAction(
        QtGui.QIcon(glyph_pixmap(ICON_PLAYLIST_REMOVE, 18, icon_color)),
        "Remove channel…",
    )

    if on_remove_channel is not None:
        remove_action.triggered.connect(lambda _checked=False: on_remove_channel(tab))

    pos = (
        anchor.mapToGlobal(QtCore.QPoint(0, anchor.height()))
        if anchor is not None
        else QtGui.QCursor.pos()
    )
    menu.exec(pos)
