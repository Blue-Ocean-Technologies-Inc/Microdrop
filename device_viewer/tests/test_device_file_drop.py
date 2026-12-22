# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for MicroDrop device SVG validation and drag-and-drop onto the viewer."""

# Standard library imports.
import gc
import weakref
from pathlib import Path
from types import SimpleNamespace

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.qt.QtCore import QCoreApplication, QMimeData, QPoint, QPointF, Qt, QUrl
from pyface.qt.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent
from pyface.qt.QtWidgets import QWidget

# Microdrop package imports.
from device_viewer.consts import MASTER_SVG_FILE

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_DEVELOPER_BOARD

# Microdrop utils imports.
from microdrop_utils.file_drop_filter import FileDropFilter
from microdrop_utils.svg_outline import (
    is_valid_device_svg_file,
    validate_device_svg_file,
)

_MINIMAL_DEVICE_SVG = """\
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     width="100mm" height="100mm">
  <g id="layer1" inkscape:groupmode="layer" inkscape:label="Device">
    <path id="electrode000" data-channels="0" d="M 0,0 H 10 V 10 H 0 Z" />
  </g>
</svg>
"""


def _write_svg(tmp_path, name="chip.svg", content=_MINIMAL_DEVICE_SVG):
    path = tmp_path / name
    path.write_text(content, encoding="utf-8")

    return path


def _url_mime(*urls):
    mime = QMimeData()
    mime.setUrls(list(urls))

    return mime


def _drag_enter(mime, actions=Qt.DropAction.CopyAction):
    return QDragEnterEvent(
        QPoint(10, 10),
        actions,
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


# --- device SVG validation ---


def test_bundled_devices_pass_validation():
    devices_dir = MASTER_SVG_FILE.parent
    svgs = list(devices_dir.glob("*.svg"))

    assert svgs

    for svg_path in svgs:
        validate_device_svg_file(svg_path)
        assert is_valid_device_svg_file(svg_path)


def test_validate_device_svg_accepts_minimal_device(tmp_path):
    svg = _write_svg(tmp_path)
    validate_device_svg_file(svg)
    assert is_valid_device_svg_file(svg)


@pytest.mark.parametrize(
    ("filename", "content"),
    [
        ("chip.txt", _MINIMAL_DEVICE_SVG),
        ("broken.svg", "<svg><unclosed"),
        ("empty.svg", ""),
        ("not_svg.svg", "<html width='10' height='10'></html>"),
        (
            "no_dimensions.svg",
            '<svg xmlns="http://www.w3.org/2000/svg">'
            '<g label="Device"><path id="e0" d="M 0,0 H 1 V 1 Z" /></g></svg>',
        ),
        (
            "random_icon.svg",
            '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
            '<g id="icon"><path id="p1" d="M 0,0 H 24 V 24 Z" /></g></svg>',
        ),
        (
            "empty_device_layer.svg",
            '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
            '<g id="Device"></g></svg>',
        ),
        (
            "bad_channel.svg",
            '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
            '<g id="Device">'
            '<path id="e0" data-channels="abc" d="M 0,0 H 1 V 1 Z" />'
            "</g></svg>",
        ),
    ],
)
def test_validate_device_svg_rejects_invalid_files(tmp_path, filename, content):
    path = _write_svg(tmp_path, filename, content)

    with pytest.raises(ValueError):
        validate_device_svg_file(path)

    assert not is_valid_device_svg_file(path)


def test_is_valid_device_svg_rejects_directory_missing_and_oversized(tmp_path):
    valid = _write_svg(tmp_path, "valid.svg")
    folder = tmp_path / "folder.svg"
    folder.mkdir()

    assert not is_valid_device_svg_file(folder)
    assert not is_valid_device_svg_file(tmp_path / "missing.svg")
    assert not is_valid_device_svg_file(valid, max_bytes=10)


# --- FileDropFilter + FileDropOverlay for device SVG drops ---


def test_device_drop_filter_tolerates_widget_collection(qapp, capfd):
    def create_pane():
        host = QWidget()
        viewport = QWidget(host)
        FileDropFilter(
            host,
            overlay_parent=viewport,
            validate_file=is_valid_device_svg_file,
            can_accept=lambda: True,
            on_drop=lambda path: None,
        )

        return weakref.ref(host)

    # The Qt-owned filter and its host reference keep each other alive until GC.
    host_ref = create_pane()
    gc.collect()
    assert host_ref() is None

    qapp.processEvents()

    assert "QObject::eventFilter" not in capfd.readouterr().err


def test_device_drop_filter_accepts_valid_svg_with_copy_and_overlay(qapp, tmp_path):
    host = QWidget()
    viewport = QWidget(host)
    host.resize(500, 320)
    viewport.resize(400, 320)

    loaded = []
    flt = FileDropFilter(
        host,
        overlay_parent=viewport,
        validate_file=is_valid_device_svg_file,
        can_accept=lambda: True,
        on_drop=loaded.append,
        drop_title="Drop to Open Device",
        loading_title="Checking Device…",
        icon=ICON_DEVELOPER_BOARD,
    )

    svg_path = _write_svg(tmp_path, "custom_chip.svg")
    mime = _url_mime(QUrl.fromLocalFile(str(svg_path)))

    enter = _drag_enter(mime, Qt.DropAction.MoveAction | Qt.DropAction.CopyAction)
    QCoreApplication.sendEvent(viewport, enter)

    assert enter.isAccepted()
    assert enter.dropAction() == Qt.DropAction.CopyAction
    assert not flt.overlay.isHidden()
    assert flt.overlay.mode == "drop"
    assert flt.overlay.filename == "custom_chip.svg"
    assert flt.overlay.grab().size() == viewport.size()

    move = _drag_move(mime)
    QCoreApplication.sendEvent(viewport, move)
    assert move.isAccepted()

    drop = _drop_event(mime)
    QCoreApplication.sendEvent(viewport, drop)
    assert drop.isAccepted()
    assert not flt.overlay.isHidden()
    assert flt.overlay.mode == "loading"
    assert flt.overlay.grab().size() == viewport.size()

    qapp.processEvents()

    # Qt hands back forward slashes, so compare paths rather than strings.
    assert [Path(path) for path in loaded] == [svg_path]
    assert flt.overlay.isHidden()


def test_device_drop_filter_rejects_invalid_and_locked_drops(qapp, tmp_path):
    host = QWidget()
    locked = False
    loaded = []
    flt = FileDropFilter(
        host,
        validate_file=is_valid_device_svg_file,
        can_accept=lambda: not locked,
        on_drop=loaded.append,
        drop_title="Drop to Open Device",
        loading_title="Checking Device…",
        icon=ICON_DEVELOPER_BOARD,
    )

    valid_svg = _write_svg(tmp_path, "valid.svg")
    other_svg = _write_svg(
        tmp_path,
        "logo.svg",
        '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24">'
        '<path id="p" d="M 0,0 H 5 V 5 Z" /></svg>',
    )
    json_file = _write_svg(tmp_path, "protocol.json", "{}")

    for mime in (
        _url_mime(QUrl.fromLocalFile(str(other_svg))),
        _url_mime(QUrl.fromLocalFile(str(json_file))),
        _url_mime(
            QUrl.fromLocalFile(str(valid_svg)), QUrl.fromLocalFile(str(valid_svg))
        ),
        _url_mime(QUrl("https://example.com/chip.svg")),
    ):
        enter = _drag_enter(mime)
        QCoreApplication.sendEvent(host, enter)
        assert not enter.isAccepted()
        assert flt.overlay.isHidden()

    # Running protocol locks out device drops.
    locked = True
    valid_mime = _url_mime(QUrl.fromLocalFile(str(valid_svg)))
    enter = _drag_enter(valid_mime)
    QCoreApplication.sendEvent(host, enter)
    assert not enter.isAccepted()

    drop = _drop_event(valid_mime)
    QCoreApplication.sendEvent(host, drop)
    assert not drop.isAccepted()

    qapp.processEvents()
    assert loaded == []


# --- DeviceViewerDockPane device load path ---


class _StatusBarStub:
    def __init__(self):
        self.messages = []

    def remove(self, message):
        self.messages.remove(message)


class _FileDialogStub:
    """Stands in for the menu's open dialog, picking ``path``."""

    path = ""

    def __init__(self, **kwargs):
        pass

    def open(self):
        from microdrop_application.dialogs.pyface_wrapper import OK

        return OK


@pytest.fixture
def dock_pane_module():
    # Imported lazily: the pane module reads Redis at class definition, which
    # only the conftest's session mock makes safe.
    from device_viewer.views import device_view_dock_pane

    return device_view_dock_pane


def _make_pane_stub(dock_pane_module, repo_dir, protocol_running=False):
    """Bind the pane's real load methods to a stub carrying only what they read."""
    pane_cls = dock_pane_module.DeviceViewerDockPane

    class PaneStub:
        load_svg_dialog = pane_cls.load_svg_dialog
        load_svg_from_path = pane_cls.load_svg_from_path
        _on_device_file_dropped = pane_cls._on_device_file_dropped
        _proceed_despite_unsaved_changes = pane_cls._proceed_despite_unsaved_changes
        _dialog_parent = pane_cls._dialog_parent
        _show_device_load_progress = pane_cls._show_device_load_progress
        _hide_device_load_progress = pane_cls._hide_device_load_progress
        _file_drop_filter = None

        def __init__(self):
            self.device_view = None
            self.model = SimpleNamespace(protocol_running=protocol_running)
            self.svg_persistence = SimpleNamespace(modified=False)
            self.device_viewer_preferences = SimpleNamespace(
                DEVICE_REPO_DIR=str(repo_dir),
                DEFAULT_SVG_FILE=str(repo_dir / "default.svg"),
            )
            self.task = SimpleNamespace(
                window=SimpleNamespace(status_bar_manager=_StatusBarStub())
            )
            self.loaded = []

        def _set_device_view_from_svg(self, svg_path):
            self.loaded.append(str(svg_path))

    return PaneStub()


def test_menu_load_svg_loads_during_protocol_run(
    dock_pane_module, tmp_path, monkeypatch
):
    svg_path = _write_svg(tmp_path, "menu_chip.svg")
    pane = _make_pane_stub(dock_pane_module, tmp_path, protocol_running=True)

    monkeypatch.setattr(_FileDialogStub, "path", str(svg_path))
    monkeypatch.setattr(dock_pane_module, "FileDialog", _FileDialogStub)

    pane.load_svg_dialog()

    assert pane.loaded == [str(svg_path)]


def test_dropped_svg_is_refused_during_protocol_run(dock_pane_module, tmp_path):
    svg_path = _write_svg(tmp_path, "dropped_chip.svg")
    pane = _make_pane_stub(dock_pane_module, tmp_path, protocol_running=True)

    assert pane._on_device_file_dropped(str(svg_path)) is None
    assert pane.loaded == []


def test_dropped_svg_loads_when_idle(dock_pane_module, tmp_path):
    svg_path = _write_svg(tmp_path, "dropped_chip.svg")
    pane = _make_pane_stub(dock_pane_module, tmp_path)

    pane._on_device_file_dropped(str(svg_path))

    assert pane.loaded == [str(svg_path)]


def test_load_svg_from_path_respects_unsaved_changes_cancel(
    dock_pane_module, tmp_path, monkeypatch
):
    svg_path = _write_svg(tmp_path, "dropped_chip.svg")
    pane = _make_pane_stub(dock_pane_module, tmp_path)
    pane.svg_persistence.modified = True
    prompts = []

    monkeypatch.setattr(
        dock_pane_module,
        "confirm",
        lambda *a, **k: prompts.append(True) or dock_pane_module.NO,
    )

    assert pane.load_svg_from_path(str(svg_path)) is None
    assert prompts == [True]
    assert pane.loaded == []


def test_dropped_svg_dialogs_are_parented_to_the_canvas_window(
    qapp, dock_pane_module, tmp_path, monkeypatch
):
    # A dialog centres on its parent's geometry, which is in screen
    # coordinates only for a top-level window, never for the docked canvas.
    repo_dir = tmp_path / "repo"
    repo_dir.mkdir()
    svg_path = _write_svg(tmp_path, "dropped_chip.svg")
    _write_svg(repo_dir, "dropped_chip.svg")
    broken_svg = _write_svg(tmp_path, "broken.svg", "<svg><unclosed")

    window = QWidget()
    pane = _make_pane_stub(dock_pane_module, repo_dir)
    pane.device_view = QWidget(window)
    pane.svg_persistence.modified = True
    parents = []

    def record_parent(*args, **kwargs):
        parents.append(kwargs.get("parent", args[0] if args else None))

        return dock_pane_module.CANCEL

    monkeypatch.setattr(dock_pane_module, "confirm", record_parent)
    monkeypatch.setattr(dock_pane_module, "error", record_parent)

    # Unsaved-changes confirm, then the overwrite prompt, cancelled.
    assert pane._on_device_file_dropped(str(svg_path)) is None
    assert pane._on_device_file_dropped(str(broken_svg)) is None

    assert parents == [window, window, window]
    assert pane.loaded == []
