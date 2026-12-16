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


def fit_window_on_screen(window):
    """Resize and position ``window`` inside the active screen's usable area.

    TraitsUI's Qt toolkit positions dialogs from the primary screen size
    without clamping to the screen the app is on, which can open them partly
    or wholly off screen on scaled or multi-monitor displays.
    """
    parent = window.parentWidget()
    anchor = parent.window() if parent is not None else None
    screen = anchor.screen() if anchor is not None else window.screen()

    if screen is None:
        return

    # Not shown yet, so the frame is not in the geometry: move() places
    # the frame, and the title bar adds to the client height.
    title_bar = window.style().pixelMetric(QtWidgets.QStyle.PM_TitleBarHeight)
    area = screen.availableGeometry()

    window.resize(
        window.size().boundedTo(QtCore.QSize(area.width(), area.height() - title_bar))
    )

    frame = QtCore.QRect(0, 0, window.width(), window.height() + title_bar)
    frame.moveCenter((anchor.frameGeometry() if anchor is not None else area).center())

    x = max(area.left(), min(frame.left(), area.right() + 1 - frame.width()))
    y = max(area.top(), min(frame.top(), area.bottom() + 1 - frame.height()))

    window.move(x, y)
