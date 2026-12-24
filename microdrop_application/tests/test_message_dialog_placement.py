# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Where the styled message dialogs open."""

# Enthought library imports.
from pyface.qt import QtWidgets

# Microdrop package imports.
from microdrop_application.dialogs.base_message_dialog import BaseMessageDialog


def test_dialog_centres_on_a_pane_inside_a_window(qapp):
    window = QtWidgets.QWidget()
    area = window.screen().availableGeometry()
    window.setGeometry(area)
    pane = QtWidgets.QWidget(window)
    pane.setGeometry(area.width() // 4, 0, area.width() * 3 // 4, area.height())

    dialog = BaseMessageDialog(parent=pane, message="Remove the chip")
    dialog.resize(400, 300)
    dialog._center_on_parent()

    pane_center = pane.mapToGlobal(pane.rect().center())
    x = min(pane_center.x() - 200, area.right() + 1 - 400)
    y = min(pane_center.y() - 150, area.bottom() + 1 - 300)

    assert (dialog.x(), dialog.y()) == (max(x, area.left()), max(y, area.top()))


def test_dialog_stays_on_the_screen_of_a_pane_at_its_edge(qapp):
    window = QtWidgets.QWidget()
    area = window.screen().availableGeometry()
    window.setGeometry(area.right() - 50, area.top(), 50, 50)

    dialog = BaseMessageDialog(parent=window, message="Remove the chip")
    dialog.resize(400, 300)
    dialog._center_on_parent()

    assert dialog.x() == max(area.left(), area.right() + 1 - 400)
    assert dialog.y() == area.top()
