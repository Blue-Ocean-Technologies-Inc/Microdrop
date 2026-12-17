# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt event filter accepting external MicroDrop protocol file drops.

Installed on ``ProtocolTreePane`` and its tree view/viewport so dragging a
protocol file from an OS file manager works across the whole pane while
leaving internal row-reorder drags untouched.
"""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from pyface.qt.QtCore import QEvent, QObject, Qt, QTimer

# Microdrop package imports.
from pluggable_protocol_tree.services.persistence import read_valid_protocol_file
from pluggable_protocol_tree.views.protocol_drop_overlay import ProtocolDropOverlay

#: Short grace period on DragLeave so moving the cursor between the pane and
#: the tree viewport never flickers the drop overlay.
_HIDE_DEBOUNCE_MS = 30


def extract_single_local_file(mime_data) -> str | None:
    """Return the local file path when ``mime_data`` carries exactly one
    local file URL, or ``None`` otherwise."""
    if mime_data is None or not mime_data.hasUrls():
        return None

    urls = mime_data.urls()

    if len(urls) != 1 or not urls[0].isLocalFile():
        return None

    local_path = urls[0].toLocalFile()

    return local_path or None


def _is_external_file_drag(event) -> bool:
    """True for OS file drags (never internal tree row-move drags)."""
    mime_data = event.mimeData()

    return event.source() is None and mime_data is not None and mime_data.hasUrls()


def _accept_copy_drop(event) -> None:
    """Accept an external file drop as Copy so the OS shows '+ Copy' instead
    of '-> Move' (dropping opens the file without moving it)."""
    if event.possibleActions() & Qt.DropAction.CopyAction:
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
    else:
        event.acceptProposedAction()


class ProtocolFileDropFilter(QObject):
    """Accepts external MicroDrop protocol file drops across the protocol pane.

    Validates the dropped file once on ``DragEnter`` (caching the parsed dict
    by path + stat so hovering across child widgets never re-parses and drop
    never re-reads the file), shows a translucent drop-zone overlay that
    transitions seamlessly into a loading indicator on drop, and defers the
    load callback with ``QTimer.singleShot(0, ...)`` so modal dialogs never
    block the source file manager's drag loop.
    """

    def __init__(self, pane, *, can_accept, on_drop, extra_targets=()):
        super().__init__(pane)
        self._pane = pane
        self._can_accept = can_accept
        self._on_drop = on_drop
        self._pending_path = None
        self._loading = False
        self._validation_cache = None

        self._overlay = ProtocolDropOverlay(pane)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(_HIDE_DEBOUNCE_MS)
        self._hide_timer.timeout.connect(self._hide_overlay_if_inactive)

        pane.setAcceptDrops(True)
        pane.installEventFilter(self)

        for target in extra_targets:
            target.installEventFilter(self)

    @property
    def overlay(self) -> ProtocolDropOverlay:
        return self._overlay

    def show_loading(self, path: str, status: str = "Loading Protocol…") -> None:
        """Display (or update) the overlay in loading mode."""
        self._hide_timer.stop()
        self._loading = True
        self._overlay.show_loading(path, status=status)

    def hide_overlay(self) -> None:
        """Hide the overlay immediately and leave loading mode."""
        self._hide_timer.stop()
        self._loading = False
        self._overlay.hide()

    def _show_drop_overlay(self, path: str) -> None:
        self._hide_timer.stop()
        self._overlay.show_for_path(path)

    def _hide_overlay_if_inactive(self) -> None:
        if self._pending_path is None and not self._loading:
            self._overlay.hide()

    def _read_valid_protocol(self, path: str) -> dict | None:
        try:
            st = Path(path).stat()
        except OSError:
            self._validation_cache = None

            return None

        cache_key = (path, st.st_mtime_ns, st.st_size)

        if (
            self._validation_cache is not None
            and self._validation_cache[0] == cache_key
        ):
            return self._validation_cache[1]

        data = read_valid_protocol_file(path)
        self._validation_cache = (cache_key, data)

        return data

    def _run_drop_load(self, path: str, data: dict) -> None:
        try:
            self._on_drop(path, preloaded_data=data)
        finally:
            self.hide_overlay()

    def eventFilter(self, watched, event):
        event_type = event.type()

        if watched is self._pane and event_type == QEvent.Type.Resize:
            if self._overlay.isVisible():
                self._overlay.setGeometry(self._pane.rect())

            return False

        if event_type == QEvent.Type.DragEnter:
            if not _is_external_file_drag(event):
                return False

            if self._loading:
                event.ignore()

                return True

            self._pending_path = None

            if self._can_accept():
                path = extract_single_local_file(event.mimeData())

                if path is not None and self._read_valid_protocol(path) is not None:
                    self._pending_path = path
                    _accept_copy_drop(event)
                    self._show_drop_overlay(path)

                    return True

            self.hide_overlay()
            event.ignore()

            return True

        if event_type == QEvent.Type.DragMove:
            if not _is_external_file_drag(event):
                return False

            if (
                not self._loading
                and self._pending_path is not None
                and self._can_accept()
            ):
                _accept_copy_drop(event)
            else:
                if not self._loading:
                    self.hide_overlay()

                event.ignore()

            return True

        if event_type == QEvent.Type.DragLeave:
            was_active = self._pending_path is not None
            self._pending_path = None

            if was_active and not self._loading:
                self._hide_timer.start()

            return was_active

        if event_type == QEvent.Type.Drop:
            if not _is_external_file_drag(event):
                return False

            self._pending_path = None

            if self._loading:
                event.ignore()

                return True

            path = extract_single_local_file(event.mimeData())
            data = (
                self._read_valid_protocol(path)
                if path is not None and self._can_accept()
                else None
            )

            if path is None or data is None:
                self.hide_overlay()
                event.ignore()

                return True

            _accept_copy_drop(event)
            self.show_loading(path, status="Checking Protocol…")
            QTimer.singleShot(0, lambda p=path, d=data: self._run_drop_load(p, d))

            return True

        return False
