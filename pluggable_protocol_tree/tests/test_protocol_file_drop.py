# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for protocol JSON schema validation and external file drag-and-drop."""

# Standard library imports.
import json

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.qt.QtCore import QCoreApplication, QMimeData, QPoint, QPointF, Qt, QUrl
from pyface.qt.QtGui import QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent
from pyface.qt.QtWidgets import QWidget

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import NO, YES
from pluggable_protocol_tree.builtins.duration_column import make_duration_column
from pluggable_protocol_tree.builtins.id_column import make_id_column
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.builtins.type_column import make_type_column
from pluggable_protocol_tree.consts import PROTOCOL_ROW_PATHS_DRAG_MIME
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.persistence import (
    is_valid_protocol_file,
    validate_protocol_schema,
)
from pluggable_protocol_tree.views import protocol_tree_pane as ptp
from pluggable_protocol_tree.views.protocol_tree_pane import ProtocolTreePane


def _columns():
    return [
        make_type_column(),
        make_id_column(),
        make_name_column(),
        make_duration_column(),
    ]


def _sample_protocol_dict():
    manager = RowManager(columns=_columns())
    group = manager.add_group(name="Wash")
    manager.add_step(parent_path=group, values={"name": "Mix", "duration_s": 2.0})
    manager.add_step(values={"name": "Hold", "duration_s": 1.5})

    return manager.to_json()


def _write_protocol_file(tmp_path, name="assay.json", payload=None):
    path = tmp_path / name
    data = _sample_protocol_dict() if payload is None else payload
    path.write_text(json.dumps(data), encoding="utf-8")

    return path


def _url_mime(*urls):
    mime = QMimeData()
    mime.setUrls(list(urls))

    return mime


def _drag_enter(mime):
    return QDragEnterEvent(
        QPoint(10, 10),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _drag_move(mime):
    return QDragMoveEvent(
        QPoint(12, 12),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


def _drop_event(mime):
    return QDropEvent(
        QPointF(10.0, 10.0),
        Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )


# --- schema validation ---


def test_validate_protocol_schema_accepts_serialized_tree():
    validate_protocol_schema(_sample_protocol_dict())


def test_validate_protocol_schema_accepts_empty_rows():
    manager = RowManager(columns=_columns())
    validate_protocol_schema(manager.to_json())


@pytest.mark.parametrize(
    "bad_payload",
    [
        [],
        "not a dict",
        {"voltage": 100},
        {"schema_version": True, "columns": [], "fields": [], "rows": []},
        {"schema_version": 999, "columns": [], "fields": [], "rows": []},
        {
            "schema_version": 1,
            "columns": "bad",
            "fields": ["depth", "uuid", "type", "name"],
            "rows": [],
        },
        {
            "schema_version": 1,
            "columns": [{"id": "duration_s"}],
            "fields": ["depth", "uuid", "type", "name", "duration_s"],
            "rows": [],
        },
        {
            "schema_version": 1,
            "columns": [],
            "fields": ["depth", "uuid", "type"],
            "rows": [],
        },
        {
            "schema_version": 1,
            "columns": [],
            "fields": ["depth", "uuid", "type", "name"],
            "rows": [[0, "u1", "step"]],
        },
        {
            "schema_version": 1,
            "columns": [],
            "fields": ["depth", "uuid", "type", "name"],
            "rows": [[1, "u1", "step", "Orphan"]],
        },
        {
            "schema_version": 1,
            "columns": [],
            "fields": ["depth", "uuid", "type", "name"],
            "rows": [
                [0, "u1", "step", "ParentStep"],
                [1, "u2", "step", "IllegalChild"],
            ],
        },
        {
            "schema_version": 1,
            "columns": [],
            "fields": ["depth", "uuid", "type", "name"],
            "rows": [[0, "u1", "unknown_kind", "BadType"]],
        },
        {
            "schema_version": 1,
            "columns": [],
            "fields": ["depth", "uuid", "type", "name"],
            "rows": [],
            "protocol_metadata": ["not", "a", "dict"],
        },
        {
            "schema_version": 1,
            "columns": [],
            "fields": ["depth", "uuid", "type", "name"],
            "rows": [],
            "row_flags": "not-a-dict",
        },
    ],
)
def test_validate_protocol_schema_rejects_invalid_payloads(bad_payload):
    with pytest.raises(ValueError):
        validate_protocol_schema(bad_payload)


def test_is_valid_protocol_file_checks_extension_size_and_schema(tmp_path):
    valid = _write_protocol_file(tmp_path, "valid.json")
    non_protocol = _write_protocol_file(tmp_path, "config.json", {"voltage": 100})
    wrong_ext = _write_protocol_file(tmp_path, "valid.txt")
    broken_json = tmp_path / "broken.json"
    broken_json.write_text("{not json", encoding="utf-8")
    folder = tmp_path / "folder.json"
    folder.mkdir()

    assert is_valid_protocol_file(valid)
    assert not is_valid_protocol_file(non_protocol)
    assert not is_valid_protocol_file(wrong_ext)
    assert not is_valid_protocol_file(broken_json)
    assert not is_valid_protocol_file(folder)
    assert not is_valid_protocol_file(tmp_path / "missing.json")
    assert not is_valid_protocol_file(valid, max_bytes=10)


# --- drag-and-drop on ProtocolTreePane ---


@pytest.mark.parametrize("target_attr", ["pane", "viewport"])
def test_drop_valid_protocol_loads_into_pane(qapp, tmp_path, target_attr):
    pane = ProtocolTreePane(_columns())
    pane.manager.add_step(values={"name": "Old"})
    pane.protocol_state_tracker.reseed_baseline(pane.manager)

    proto_path = _write_protocol_file(tmp_path, "dropped.json")
    mime = _url_mime(QUrl.fromLocalFile(str(proto_path)))
    target = pane if target_attr == "pane" else pane.widget.tree.viewport()

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(target, enter)
    assert enter.isAccepted()

    move = _drag_move(mime)
    QCoreApplication.sendEvent(target, move)
    assert move.isAccepted()

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(target, drop)
    assert drop.isAccepted()

    # Load is deferred with QTimer.singleShot(0, ...) so OS file managers unblock.
    qapp.processEvents()

    assert [row.name for row in pane.manager.root.children] == ["Wash", "Hold"]
    assert pane.protocol_state_tracker.loaded_protocol_path == str(proto_path)
    assert not pane.protocol_state_tracker.is_modified


def test_drag_enter_rejects_non_protocol_files_immediately(qapp, tmp_path):
    pane = ProtocolTreePane(_columns())
    non_protocol = _write_protocol_file(tmp_path, "heater.json", {"kp": 1.0})
    txt_file = _write_protocol_file(tmp_path, "notes.txt")
    valid_a = _write_protocol_file(tmp_path, "a.json")
    valid_b = _write_protocol_file(tmp_path, "b.json")
    folder = tmp_path / "dir.json"
    folder.mkdir()

    rejected_mimes = [
        _url_mime(QUrl.fromLocalFile(str(non_protocol))),
        _url_mime(QUrl.fromLocalFile(str(txt_file))),
        _url_mime(QUrl.fromLocalFile(str(folder))),
        _url_mime(QUrl.fromLocalFile(str(valid_a)), QUrl.fromLocalFile(str(valid_b))),
        _url_mime(QUrl("https://example.com/protocol.json")),
    ]

    for mime in rejected_mimes:
        for target in (pane, pane.widget.tree.viewport()):
            enter = _drag_enter(mime)
            QCoreApplication.sendEvent(target, enter)
            assert not enter.isAccepted()


def test_drop_rejected_when_pane_is_structurally_locked(qapp, tmp_path):
    pane = ProtocolTreePane(_columns())
    pane.manager.add_step(values={"name": "RunningStep"})
    pane.widget.set_editable(False, structural=False)

    proto_path = _write_protocol_file(tmp_path, "dropped.json")
    mime = _url_mime(QUrl.fromLocalFile(str(proto_path)))

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(pane, enter)
    assert not enter.isAccepted()

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(pane, drop)
    assert not drop.isAccepted()

    qapp.processEvents()

    assert [row.name for row in pane.manager.root.children] == ["RunningStep"]


def test_drop_still_accepted_in_touch_multi_select_mode_when_idle(qapp, tmp_path):
    pane = ProtocolTreePane(_columns())
    pane.widget.set_multi_select(True)

    proto_path = _write_protocol_file(tmp_path, "dropped.json")
    mime = _url_mime(QUrl.fromLocalFile(str(proto_path)))

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(pane, enter)
    assert enter.isAccepted()


def test_drop_prompts_on_unsaved_changes_and_respects_cancel(
    qapp, tmp_path, monkeypatch
):
    pane = ProtocolTreePane(_columns())
    pane.manager.add_step(values={"name": "Unsaved"})
    pane.protocol_state_tracker.is_modified = True

    proto_path = _write_protocol_file(tmp_path, "dropped.json")
    mime = _url_mime(QUrl.fromLocalFile(str(proto_path)))

    prompts = []

    def drag_and_drop():
        # Qt routes a Drop only to the widget that accepted the latest
        # DragEnter (QDragManager's current target), so every drop needs its
        # own DragEnter, exactly as a real drag sends.
        enter = _drag_enter(mime)
        QCoreApplication.sendEvent(pane, enter)
        assert enter.isAccepted()

        drop = _drop_event(mime)
        QCoreApplication.sendEvent(pane, drop)
        assert drop.isAccepted()

        qapp.processEvents()

    monkeypatch.setattr(ptp, "confirm", lambda *a, **k: prompts.append(NO) or NO)
    drag_and_drop()

    assert prompts == [NO]
    assert [row.name for row in pane.manager.root.children] == ["Unsaved"]

    monkeypatch.setattr(ptp, "confirm", lambda *a, **k: prompts.append(YES) or YES)
    drag_and_drop()

    assert prompts == [NO, YES]
    assert [row.name for row in pane.manager.root.children] == ["Wash", "Hold"]


def test_drop_dialogs_are_parented_to_the_panes_window(qapp, tmp_path, monkeypatch):
    # A dialog centres on its parent's geometry, which is in screen
    # coordinates only for a top-level window, never for the docked pane.
    window = QWidget()
    pane = ProtocolTreePane(_columns(), parent=window)
    pane.protocol_state_tracker.is_modified = True

    proto_path = _write_protocol_file(tmp_path, "dropped.json")
    mime = _url_mime(QUrl.fromLocalFile(str(proto_path)))
    parents = []

    monkeypatch.setattr(ptp, "confirm", lambda parent, *a, **k: parents.append(parent))

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(pane, enter)
    assert enter.isAccepted()

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(pane, drop)
    assert drop.isAccepted()

    qapp.processEvents()

    assert parents == [window]


def test_load_protocol_from_path_invalid_file_shows_error_without_dirty_prompt(
    qapp, tmp_path, monkeypatch
):
    pane = ProtocolTreePane(_columns())
    pane.protocol_state_tracker.is_modified = True

    bad_file = _write_protocol_file(tmp_path, "not_a_protocol.json", {"foo": "bar"})
    errors = []
    prompted = []

    monkeypatch.setattr(
        ptp,
        "error_dialog",
        lambda *a, **k: errors.append(k.get("message", "")),
    )
    monkeypatch.setattr(ptp, "confirm", lambda *a, **k: prompted.append(True) or YES)

    result = pane.load_protocol_from_path(str(bad_file))

    assert result is None
    assert len(errors) == 1
    assert prompted == []


def test_internal_row_drag_is_not_intercepted_by_file_drop_filter(qapp):
    pane = ProtocolTreePane(_columns())
    pane.manager.add_step(values={"name": "A"})
    pane.manager.add_step(values={"name": "B"})

    row_mime = QMimeData()
    row_mime.setData(PROTOCOL_ROW_PATHS_DRAG_MIME, json.dumps([[0]]).encode())

    enter = _drag_enter(row_mime)
    move = _drag_move(row_mime)
    leave = QDragLeaveEvent()
    drop = _drop_event(row_mime)

    flt = pane._file_drop_filter
    viewport = pane.widget.tree.viewport()

    assert flt.eventFilter(viewport, enter) is False
    assert flt.eventFilter(viewport, move) is False
    assert flt.eventFilter(viewport, leave) is False
    assert flt.eventFilter(viewport, drop) is False
    assert not flt.overlay.isVisible()


def test_drop_overlay_lifecycle_and_copy_action(qapp, tmp_path):
    pane = ProtocolTreePane(_columns())
    pane.resize(500, 320)
    overlay = pane._file_drop_filter.overlay

    proto_path = _write_protocol_file(tmp_path, "my_assay.json")
    mime = _url_mime(QUrl.fromLocalFile(str(proto_path)))

    # Simulate Windows Explorer offering Move + Copy: filter should pick Copy.
    enter = QDragEnterEvent(
        QPoint(10, 10),
        Qt.DropAction.MoveAction | Qt.DropAction.CopyAction,
        mime,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QCoreApplication.sendEvent(pane, enter)

    assert enter.isAccepted()
    assert enter.dropAction() == Qt.DropAction.CopyAction
    assert not overlay.isHidden()
    assert overlay.mode == "drop"
    assert overlay.filename == "my_assay.json"
    assert overlay.grab().size() == pane.size()

    # Dropping transitions seamlessly into the loading-progress overlay,
    # then hides once the deferred load finishes.
    drop = _drop_event(mime)
    QCoreApplication.sendEvent(pane, drop)

    assert not overlay.isHidden()
    assert overlay.mode == "loading"
    assert overlay.grab().size() == pane.size()

    qapp.processEvents()

    assert overlay.isHidden()


def test_drop_reuses_cached_payload_without_rereading_disk(qapp, tmp_path, monkeypatch):
    pane = ProtocolTreePane(_columns())
    proto_path = _write_protocol_file(tmp_path, "cached.json")
    mime = _url_mime(QUrl.fromLocalFile(str(proto_path)))

    enter = _drag_enter(mime)
    QCoreApplication.sendEvent(pane, enter)
    assert enter.isAccepted()

    disk_reads = []
    monkeypatch.setattr(
        pane,
        "_read_protocol_json",
        lambda *a, **k: disk_reads.append(a) or None,
    )

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(pane, drop)
    qapp.processEvents()

    assert disk_reads == []
    assert [row.name for row in pane.manager.root.children] == ["Wash", "Hold"]
