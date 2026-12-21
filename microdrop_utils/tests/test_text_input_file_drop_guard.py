# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the application guard keeping file drags out of text inputs."""

# Standard library imports.
from pathlib import Path

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.qt.QtCore import QCoreApplication, QMimeData, QPoint, QPointF, Qt, QUrl
from pyface.qt.QtGui import QDragEnterEvent, QDropEvent
from pyface.qt.QtWidgets import QApplication, QLineEdit, QVBoxLayout, QWidget

# Microdrop utils imports.
from microdrop_utils.file_drop_filter import (
    FileDropFilter,
    install_text_input_file_drop_guard,
)


@pytest.fixture
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def guard(qapp):
    guard = install_text_input_file_drop_guard(qapp)

    yield guard

    qapp.removeEventFilter(guard)
    guard.setParent(None)


def _url_mime(path):
    """File drag data as file managers publish it: the URL plus the path as
    plain text, which a text input would insert."""
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(path))])
    mime.setText(str(path))

    return mime


def _text_mime(text):
    mime = QMimeData()
    mime.setText(text)

    return mime


def _drag_enter(mime):
    return QDragEnterEvent(
        QPoint(5, 5),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _drop_event(mime):
    return QDropEvent(
        QPointF(5.0, 5.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _host_with_line_edit(loaded):
    host = QWidget()
    line_edit = QLineEdit(host)
    QVBoxLayout(host).addWidget(line_edit)

    host._file_drop_filter = FileDropFilter(
        host,
        validate_file=lambda path: True,
        can_accept=lambda: True,
        on_drop=loaded.append,
    )

    return host, line_edit


def test_install_is_idempotent(qapp, guard):
    assert install_text_input_file_drop_guard(qapp) is guard


def test_file_drop_on_child_line_edit_opens_through_host_filter(qapp, guard, tmp_path):
    path = tmp_path / "assay.json"
    path.write_text("{}", encoding="utf-8")
    loaded = []
    host, line_edit = _host_with_line_edit(loaded)
    mime = _url_mime(path)

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(line_edit, enter)

    assert enter.isAccepted()

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(line_edit, drop)
    qapp.processEvents()

    assert drop.isAccepted()
    assert [Path(loaded_path) for loaded_path in loaded] == [path]
    assert line_edit.text() == ""


def test_file_drop_on_line_edit_without_file_drop_ancestor_is_refused(
    qapp, guard, tmp_path
):
    path = tmp_path / "assay.json"
    path.write_text("{}", encoding="utf-8")
    line_edit = QLineEdit()
    mime = _url_mime(path)

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(line_edit, enter)

    assert not enter.isAccepted()

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(line_edit, drop)
    qapp.processEvents()

    assert not drop.isAccepted()
    assert line_edit.text() == ""


def test_plain_text_drag_onto_line_edit_is_still_accepted(qapp, guard):
    line_edit = QLineEdit()
    mime = _text_mime("hello")

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(line_edit, enter)

    assert enter.isAccepted()

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(line_edit, drop)

    assert drop.isAccepted()
    assert line_edit.text() == "hello"
