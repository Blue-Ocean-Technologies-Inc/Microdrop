# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The status-bar icon shown while the portable's files are copied here,
its tooltip counting the files and the progress of the current one.

Runs standalone against just the model:
``FetchStatus(queued=2).edit_traits(view=FetchStatusIconView)``.
"""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traitsui.api import Handler, TextEditor, UItem, View

# Microdrop package imports.
from microdrop_status_bar.consts import ICON_PRIORITY_LEFT

# Microdrop style imports.
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.icon_styles import STATUSBAR_ICON_POINT_SIZE

_READONLY_TEXT = TextEditor(readonly_allow_selection=False)


class _StatusIconHost(QtWidgets.QWidget):
    """Status-bar host widget, shown only while it is meant to."""

    def __init__(self):
        super().__init__()
        self._shown = False

    def set_shown(self, shown):
        """Show or hide the icon in the bar.

        Until the bar takes the icon it has no parent, and a parentless
        widget shown is a window of its own: the choice is applied once it
        has one.
        """
        self._shown = shown
        self._apply_shown()

    def event(self, event):
        """Apply the shown state on the event-loop pass after the bar takes
        the icon: applied during ``setParent`` it would be skipped by the
        bar's layout."""

        if (
            event.type() == QtCore.QEvent.Type.ParentChange
            and self.parentWidget() is not None
        ):
            QtCore.QTimer.singleShot(0, self, self._apply_shown)

        return super().event(event)

    def _apply_shown(self):

        if self.parentWidget() is not None:
            self.setVisible(self._shown)


class FetchStatusIconHandler(Handler):
    """Render the icon: glyph font and colour, tooltip and visibility."""

    def init(self, info):
        """Set the glyph font and drop the panel margins."""
        font = QtGui.QFont(ICON_FONT_FAMILY)
        font.setPointSize(STATUSBAR_ICON_POINT_SIZE)
        info.glyph.control.setFont(font)

        layout = info.ui.control.layout()

        if layout is not None:
            layout.setContentsMargins(0, 0, 0, 0)

        return True

    def object_glyph_color_changed(self, info):
        info.glyph.control.setStyleSheet(f"color: {info.object.glyph_color};")

    def object_tooltip_changed(self, info):
        info.ui.control.setToolTip(info.object.tooltip)

    def object_visible_changed(self, info):
        """Show or hide the host widget; the first call, inside
        ``edit_traits``, comes before there is one."""
        host = info.ui.control.parentWidget()

        if isinstance(host, _StatusIconHost):
            host.set_shown(info.object.visible)


FetchStatusIconView = View(
    UItem("glyph", style="readonly", editor=_READONLY_TEXT),
    handler=FetchStatusIconHandler,
)


def build_status_bar_icon(model):
    """Return the copying icon widget for ``model`` and its TraitsUI UI;
    dispose the UI when the icon is withdrawn."""
    icon = _StatusIconHost()
    icon.status_bar_icon_priority = ICON_PRIORITY_LEFT

    ui = model.edit_traits(view=FetchStatusIconView, parent=icon, kind="subpanel")

    layout = QtWidgets.QHBoxLayout(icon)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(ui.control)

    icon.set_shown(model.visible)

    return icon, ui
