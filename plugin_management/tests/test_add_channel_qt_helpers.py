# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Offscreen Qt tests for Owner-field paste helpers in Add Plugin Channel."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets

# Microdrop package imports.
from plugin_management.add_channel_qt_helpers import (
    AddChannelEventFilter,
    build_owner_context_menu,
    find_paste_action,
)
from plugin_management.channel_url_entry import ChannelUrlEntry


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_build_owner_context_menu_rewires_paste_and_preserves_other_actions(qapp):
    qapp.clipboard().setText("acme/tools")
    edit = QtWidgets.QLineEdit()
    entry = ChannelUrlEntry()
    menu = build_owner_context_menu(
        edit, lambda: entry.apply_paste(qapp.clipboard().text())
    )

    paste_action = find_paste_action(menu)

    assert paste_action is not None
    assert paste_action.isEnabled() is True

    action_names = [a.objectName() for a in menu.actions() if a.objectName()]

    assert "edit-copy" in action_names
    assert "select-all" in action_names

    paste_action.trigger()

    assert edit.text() == ""
    assert entry.owner == "acme"
    assert entry.channel_name == "tools"
    assert entry.is_valid is True

    menu.deleteLater()
    edit.deleteLater()


def _make_drop_event(text):
    mime = QtCore.QMimeData()
    mime.setText(text)
    event = QtGui.QDropEvent(
        QtCore.QPointF(1.0, 1.0),
        QtCore.Qt.DropAction.CopyAction,
        mime,
        QtCore.Qt.MouseButton.LeftButton,
        QtCore.Qt.KeyboardModifier.NoModifier,
    )

    return event, mime


def test_owner_drop_splits_and_other_fields_keep_native_drop(qapp):
    entry = ChannelUrlEntry()
    control = QtWidgets.QWidget()
    owner_edit = QtWidgets.QLineEdit(control)
    owner_edit.setProperty("_add_channel_field", "owner")
    channel_edit = QtWidgets.QLineEdit(control)
    channel_edit.setProperty("_add_channel_field", "channel")
    url_edit = QtWidgets.QLineEdit(control)
    url_edit.setProperty("_add_channel_field", "url")

    info = SimpleNamespace(object=entry)
    event_filter = AddChannelEventFilter(handler=None, info=info, control=control)

    drop_names, _mime_names = _make_drop_event("acme/tools")

    assert event_filter.eventFilter(owner_edit, drop_names) is True
    assert drop_names.isAccepted() is True
    assert entry.mode == "names"
    assert entry.owner == "acme"
    assert entry.channel_name == "tools"

    drop_url, _mime_url = _make_drop_event("https://conda.anaconda.org/conda-forge")

    assert event_filter.eventFilter(owner_edit, drop_url) is True
    assert entry.mode == "url"
    assert entry.url == "https://conda.anaconda.org/conda-forge"

    drop_channel, _mime_channel = _make_drop_event("acme/tools")
    drop_url_field, _mime_url_field = _make_drop_event("acme/tools")

    assert event_filter.eventFilter(channel_edit, drop_channel) is False
    assert event_filter.eventFilter(url_edit, drop_url_field) is False

    control.deleteLater()
