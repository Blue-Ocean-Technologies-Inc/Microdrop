# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keep top-level windows inside the screen the app is on."""

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets


def fit_window_on_screen(window, max_fraction=1.0, keep_position=False, over=None):
    """Resize and position ``window`` inside the active screen's usable area.

    TraitsUI's Qt toolkit positions dialogs from the primary screen size
    without clamping to the screen the app is on, which can open them partly
    or wholly off screen on scaled or multi-monitor displays.

    Parameters
    ----------
    window : QWidget
        The top-level window.
    max_fraction : float
        The largest part of the usable width and height it may take.
    keep_position : bool
        Move the window only as far as it is off its own screen, instead of
        centring it on its parent or the screen.
    over : QWidget, optional
        Centre the window on this widget (a pane, say) instead of on its
        parent's window.
    """
    parent = over if over is not None else window.parentWidget()
    anchor = parent.window() if parent is not None and not keep_position else None
    screen = anchor.screen() if anchor is not None else window.screen()

    if screen is None:
        return

    area = screen.availableGeometry()

    if window.isVisible():
        frame_padding = window.frameGeometry().size() - window.size()
    else:
        # Before show(), estimate the title bar for callers in Handler.position.
        title_bar = window.style().pixelMetric(QtWidgets.QStyle.PM_TitleBarHeight)
        frame_padding = QtCore.QSize(0, title_bar)

    largest = QtCore.QSize(
        int(area.width() * max_fraction),
        int(area.height() * max_fraction),
    )
    window.resize(
        window.size().boundedTo(largest.boundedTo(area.size() - frame_padding))
    )

    frame = QtCore.QRect(window.pos(), window.size() + frame_padding)

    if not keep_position:
        around = anchor.frameGeometry() if anchor is not None else area

        if over is not None:
            around = QtCore.QRect(over.mapToGlobal(QtCore.QPoint()), over.size())

        frame.moveCenter(around.center())

    x = max(area.left(), min(frame.left(), area.right() + 1 - frame.width()))
    y = max(area.top(), min(frame.top(), area.bottom() + 1 - frame.height()))

    window.move(x, y)
