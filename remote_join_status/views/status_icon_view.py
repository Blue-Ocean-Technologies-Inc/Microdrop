# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The remote-join icon for the app status bar.

On the portable it shows while a computer mirrors it, with a lock glyph
while that computer locked its inputs; on a joined computer it always
shows. A left click (or touch tap) calls an injected callback, which the
plugin uses to open the details dialog.

Runs standalone against just the model:
``RemoteJoinStatus().edit_traits(view=RemoteJoinIconView)``.
"""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traitsui.api import Handler, TextEditor, UItem, View

# Microdrop package imports.
from microdrop_status_bar.consts import ICON_PRIORITY_LEFT

# Microdrop style imports.
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.icon_styles import STATUSBAR_ICON_POINT_SIZE

# Local imports.
from ..consts import ICON_PLACEMENT_LOG_DELAY_MS

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# Plain labels let presses through to the clickable host widget; selectable
# ones would swallow them.
_UNSELECTABLE_TEXT = TextEditor(readonly_allow_selection=False)


class _ClickableIcon(QtWidgets.QWidget):
    """Status-bar host widget that calls ``on_click`` on a left press, and
    shows only while it is meant to.

    Qt synthesises a left press from an unhandled touch tap, so a tap on
    the touch panel counts as a click.
    """

    def __init__(self, on_click=None):
        super().__init__()
        self._on_click = on_click
        self._shown = True

        if on_click is not None:
            self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

    def set_shown(self, shown):
        """Show or hide the icon in the bar.

        Until the bar takes it the icon has no parent, and a parentless
        widget shown is a window of its own: the choice is applied once it
        has one.
        """
        self._shown = shown
        self._apply_shown()

    def event(self, event):
        """Apply the shown state once the bar has taken the icon.

        Not here: shown while ``setParent`` is still running, the icon
        ends up visible yet flagged hidden, so the bar's layout skips it
        and never gives it a geometry. The next event-loop pass applies it.
        """

        if (
            event.type() == QtCore.QEvent.Type.ParentChange
            and self.parentWidget() is not None
        ):
            QtCore.QTimer.singleShot(0, self, self._apply_shown)

            logger.info(
                f"Remote join icon placed in the status bar: parent "
                f"{type(self.parentWidget()).__name__}, shown {self._shown}"
            )
            QtCore.QTimer.singleShot(
                ICON_PLACEMENT_LOG_DELAY_MS, self, self._log_placement
            )

        return super().event(event)

    def _apply_shown(self):
        """Show or hide the icon as meant, once the bar has it."""

        if self.parentWidget() is not None:
            self.setVisible(self._shown)

    def _log_placement(self):
        """Say where the bar laid the icon out, and whether it can be seen."""
        geometry = self.geometry()
        size_hint = self.sizeHint()
        window = self.window()

        parent = self.parentWidget()
        layout = parent.layout() if parent is not None else None
        slot = layout.indexOf(self) if layout is not None else -1

        logger.info(
            f"Remote join icon placement: shown {self._shown}, visible "
            f"{self.isVisible()}, hidden {self.isHidden()}, visible to user "
            f"{not self.visibleRegion().isEmpty()}, geometry {geometry.x()},"
            f"{geometry.y()} {geometry.width()}x{geometry.height()}, size hint "
            f"{size_hint.width()}x{size_hint.height()}, layout "
            f"{type(layout).__name__} slot {slot}, window "
            f"{type(window).__name__} visible {window.isVisible()}"
        )

    def mousePressEvent(self, event):
        """Call ``on_click`` for a left press; pass anything else on."""
        if self._on_click is None or event.button() != QtCore.Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        event.accept()
        self._on_click()


class RemoteJoinIconHandler(Handler):
    """Render the icon: glyph font, tooltip and visibility.

    The ``object_<trait>_changed`` hooks run once at init and on every
    change, and TraitsUI unhooks them when the UI is disposed.
    """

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
        """Colour the glyph, so an active join stands out in the bar."""
        info.glyph.control.setStyleSheet(f"color: {info.object.glyph_color};")

    def object_tooltip_changed(self, info):
        """Show the details on hover anywhere over the icon."""
        info.ui.control.setToolTip(info.object.tooltip)

    def object_visible_changed(self, info):
        """Show or hide the host widget in the status bar.

        The first call, inside ``edit_traits``, comes before the host takes
        the UI's control; ``build_status_bar_icon`` applies that one.
        """
        host = info.ui.control.parentWidget()

        if isinstance(host, _ClickableIcon):
            host.set_shown(info.object.visible)


RemoteJoinIconView = View(
    UItem("glyph", style="readonly", editor=_UNSELECTABLE_TEXT),
    handler=RemoteJoinIconHandler,
)


def build_status_bar_icon(model, on_click=None):
    """Return the remote-join icon widget for ``model`` and its TraitsUI UI.

    TraitsUI only builds a bare subpanel (no dialog) inside a parent, so the
    widget hosts the UI's control. Dispose the UI when the icon is withdrawn
    so its handler stops observing the model.

    ``on_click``, a zero-argument callable, runs on each left click or tap.
    """
    icon = _ClickableIcon(on_click)
    icon.status_bar_icon_priority = ICON_PRIORITY_LEFT

    ui = model.edit_traits(view=RemoteJoinIconView, parent=icon, kind="subpanel")

    layout = QtWidgets.QHBoxLayout(icon)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.addWidget(ui.control)

    # The handler's first visibility call found no host yet.
    icon.set_shown(model.visible)

    return icon, ui
