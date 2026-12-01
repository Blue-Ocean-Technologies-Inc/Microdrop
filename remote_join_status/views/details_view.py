# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The details dialog the remote-join icon opens when clicked.

A live view, so the open dialog follows every poll. On the portable it
says who mirrors it and whether its inputs are locked, and carries the
"Allow new computers to connect" switch; on a joined
computer what was joined, and it carries the "Lock portable inputs"
toggle.

TraitsUI places a dialog by its parent, which put it below the status-bar
icon and off the screen; the handler turns it into a popup above the icon
instead, kept on the screen, closed by a tap anywhere outside it.

Runs standalone against just the model:
``RemoteJoinStatus(role="client").edit_traits(view=ClientDetailsView)``.
"""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traitsui.api import Handler, InstanceEditor, Item, OKButton, VGroup, View

# Local imports.
from ..consts import DETAILS_SCREEN_MARGIN_PX, DETAILS_TITLE, ROLE_HOST
from .new_computers_view import NewComputersView

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class _AnchorPressReplayBlocker(QtCore.QObject):
    """Keep the press that closes the popup from reopening it.

    Qt replays a press that closes a popup to the widget underneath, so a
    tap on the icon would close the popup and open a fresh one; a press on
    the anchor itself is not replayed, making the icon a toggle.
    """

    def eventFilter(self, watched, event):
        """Mark presses on the anchor widget as not to be replayed."""
        anchor = watched.parentWidget()

        if anchor is not None and event.type() == QtCore.QEvent.Type.MouseButtonPress:
            point = anchor.mapFromGlobal(event.globalPosition().toPoint())

            if anchor.rect().contains(point):
                watched.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoMouseReplay)

        return False


class _KeepOnScreen(QtCore.QObject):
    """Place the popup again once it has its real size, and whenever a
    live update resizes it, so its whole frame stays on the screen."""

    def eventFilter(self, watched, event):
        """Re-place the popup when it is shown or resized."""

        if event.type() in (QtCore.QEvent.Type.Show, QtCore.QEvent.Type.Resize):
            place_above_anchor(watched)

        return False


def place_above_anchor(panel):
    """Move ``panel`` just above its parent widget, or below it without
    room, with its whole frame inside the available area of the anchor's
    screen."""
    anchor = panel.parentWidget()

    if anchor is None:
        return

    # Before the first show the frame is only the default size.
    if not panel.isVisible():
        panel.adjustSize()

    frame = panel.frameGeometry()
    size = frame.size()

    anchor_top_left = anchor.mapToGlobal(QtCore.QPoint(0, 0))
    anchor_centre = anchor.mapToGlobal(anchor.rect().center())
    screen = (
        QtGui.QGuiApplication.screenAt(anchor_centre)
        or anchor.screen()
        or QtGui.QGuiApplication.primaryScreen()
    )
    margin = DETAILS_SCREEN_MARGIN_PX
    available = screen.availableGeometry().adjusted(margin, margin, -margin, -margin)

    x = anchor_top_left.x()
    y = anchor_top_left.y() - size.height()

    if y < available.top():
        y = anchor_top_left.y() + anchor.height()

    x = max(available.left(), min(x, available.right() + 1 - size.width()))
    y = max(available.top(), min(y, available.bottom() + 1 - size.height()))

    if frame.topLeft() == QtCore.QPoint(x, y):
        return

    # A top-level move() places the frame, decoration included.
    panel.move(x, y)

    logger.info(
        f"Remote join details placed at ({x}, {y}), {size.width()}x"
        f"{size.height()}, on a {available.width()}x{available.height()} screen"
    )


class RemoteJoinDetailsHandler(Handler):
    """Show the live dialog as a popup anchored to its parent widget."""

    def init(self, info):
        """Make the dialog a popup: frameless, closed by a tap outside, its
        values wrapped rather than widening it off the screen."""
        panel = info.ui.control
        panel.setWindowFlags(QtCore.Qt.WindowType.Popup)
        panel.installEventFilter(_AnchorPressReplayBlocker(panel))
        panel.installEventFilter(_KeepOnScreen(panel))

        for label in panel.findChildren(QtWidgets.QLabel):
            label.setWordWrap(True)

        return True

    def position(self, info):
        """Open just above the icon, on the screen."""
        place_above_anchor(info.ui.control)


def _readonly(name, label):
    return Item(name, label=label, style="readonly")


HostDetailsView = View(
    VGroup(
        _readonly("lease_text", "Mirrored by"),
        _readonly("lease_since_text", "Since"),
        _readonly("lock_text", "Inputs"),
        Item("error", label="Status", style="readonly", visible_when="error"),
        show_border=True,
        label="Mirrored from another computer",
    ),
    # Fixed at start: only on a portable.
    Item(
        "enrollment",
        show_label=False,
        style="custom",
        editor=InstanceEditor(view=NewComputersView),
        visible_when="enrollment.supported",
    ),
    title=DETAILS_TITLE,
    kind="live",
    resizable=False,
    buttons=[OKButton],
    handler=RemoteJoinDetailsHandler,
)

ClientDetailsView = View(
    VGroup(
        _readonly("pi_text", "Portable"),
        _readonly("versions_text", "MicroDrop"),
        _readonly("tunnel_text", "Tunnel"),
        _readonly("connected_since_text", "Connected"),
        _readonly("lease_text", "Join lease"),
        show_border=True,
        label="Joined portable",
    ),
    VGroup(
        Item("lock_inputs", label="Lock portable inputs"),
        Item(
            "lock_notice",
            show_label=False,
            style="readonly",
            visible_when="lock_notice",
        ),
        _readonly("lock_text", "Lock"),
        show_border=True,
        label="Portable's own inputs",
    ),
    Item("error", label="Status", style="readonly", visible_when="error"),
    title=DETAILS_TITLE,
    kind="live",
    resizable=False,
    buttons=[OKButton],
    handler=RemoteJoinDetailsHandler,
)


def show_details(model, parent, details_ui=None):
    """Open the details dialog of ``model``'s role over ``parent``.

    Pass the UI a previous call returned as ``details_ui``: while that
    dialog is still open it is placed at the icon again, raised and
    returned instead of stacking a second one.

    Returns
    -------
    UI
        The open dialog's TraitsUI UI.
    """

    if details_ui is not None and details_ui.control is not None:
        place_above_anchor(details_ui.control)
        details_ui.control.raise_()

        return details_ui

    view = HostDetailsView if model.role == ROLE_HOST else ClientDetailsView

    return model.edit_traits(view=view, parent=parent, kind="live")
