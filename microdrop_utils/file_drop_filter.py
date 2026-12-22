# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Reusable Qt event filter accepting external OS file drops on a pane, and
the application-wide guard keeping file drags out of text inputs."""

# Standard library imports.
from pathlib import Path

# Third-party imports.
import shiboken6

# Enthought library imports.
from pyface.qt.QtCore import QEvent, QObject, Qt, QTimer
from pyface.qt.QtWidgets import (
    QAbstractSpinBox,
    QLineEdit,
    QPlainTextEdit,
    QTextEdit,
    QWidget,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_FOLDER_OPEN

# Local imports.
from .file_drop_overlay import FileDropOverlay

#: Short grace period on DragLeave so moving the cursor across child widgets
#: inside the same pane never flickers the drop overlay.
_HIDE_DEBOUNCE_MS = 30

#: Drag events the text-input guard intercepts.
_GUARDED_DRAG_EVENT_TYPES = (
    QEvent.Type.DragEnter,
    QEvent.Type.DragMove,
    QEvent.Type.Drop,
)

#: Widgets that insert a dropped URL as text.
_TEXT_INPUT_TYPES = (QLineEdit, QTextEdit, QPlainTextEdit, QAbstractSpinBox)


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
    """True for OS file drags (never internal widget drags)."""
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


class FileDropFilter(QObject):
    """Accepts validated external file drops across a widget and its children.

    Validates once on ``DragEnter`` (cached by path + stat so hovering across
    child widgets never re-parses the file), shows a ``FileDropOverlay`` that
    transitions into a loading progress state on drop, and defers ``on_drop``
    via ``QTimer.singleShot(0, ...)`` so modal dialogs never block the OS file
    manager.

    Pass either ``validate_file(path) -> bool`` (invoking ``on_drop(path)``)
    or ``prepare_file(path) -> payload | None`` (caching the prepared payload
    and invoking ``on_drop(path, payload)`` without re-reading disk).
    """

    def __init__(
        self,
        host,
        *,
        can_accept,
        on_drop,
        validate_file=None,
        prepare_file=None,
        overlay_parent=None,
        extra_targets=(),
        drop_title: str = "Drop File to Open",
        loading_title: str = "Checking File…",
        icon: str = ICON_FOLDER_OPEN,
    ):
        if (validate_file is None) == (prepare_file is None):
            raise ValueError("Provide exactly one of validate_file or prepare_file.")

        super().__init__(host)
        self._host = host
        self._overlay_parent = overlay_parent if overlay_parent is not None else host
        self._validate_file = validate_file
        self._prepare_file = prepare_file
        self._can_accept = can_accept
        self._on_drop = on_drop
        self._loading_title = loading_title
        self._pending_path = None
        self._loading = False
        self._validation_cache = None

        self._overlay = FileDropOverlay(
            self._overlay_parent, drop_title=drop_title, icon=icon
        )
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.setInterval(_HIDE_DEBOUNCE_MS)
        self._hide_timer.timeout.connect(self._hide_overlay_if_inactive)

        host.setAcceptDrops(True)

        targets = [host, self._overlay_parent, *extra_targets]
        seen = set()

        for target in targets:
            if target is not None and id(target) not in seen:
                seen.add(id(target))
                target.installEventFilter(self)

    @property
    def overlay(self) -> FileDropOverlay:
        return self._overlay

    def show_loading(self, path: str, status: str = "Loading…") -> None:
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

    def _prepare(self, path: str) -> tuple[bool, object]:
        try:
            st = Path(path).stat()
        except OSError:
            self._validation_cache = None

            return False, None

        cache_key = (path, st.st_mtime_ns, st.st_size)

        if (
            self._validation_cache is not None
            and self._validation_cache[0] == cache_key
        ):
            return self._validation_cache[1]

        if self._prepare_file is not None:
            payload = self._prepare_file(path)
            result = (payload is not None, payload)
        else:
            result = (bool(self._validate_file(path)), None)

        self._validation_cache = (cache_key, result)

        return result

    def _run_drop_load(self, path: str, payload) -> None:
        # A drag from another program leaves that program active, so raise
        # the pane's window first: its dialogs must not open behind it.
        window = self._host.window()
        window.raise_()
        window.activateWindow()

        try:
            if self._prepare_file is not None:
                self._on_drop(path, payload)
            else:
                self._on_drop(path)
        finally:
            self.hide_overlay()

    def eventFilter(self, watched, event):
        # Qt can still deliver events after GC has cleared this filter's attributes.
        overlay = getattr(self, "_overlay", None)

        if overlay is None or not shiboken6.isValid(overlay):
            return False

        event_type = event.type()

        if watched is self._overlay_parent and event_type == QEvent.Type.Resize:
            if overlay.isVisible():
                overlay.setGeometry(watched.rect())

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

                if path is not None and self._prepare(path)[0]:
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

            if path is None or not self._can_accept():
                self.hide_overlay()
                event.ignore()

                return True

            valid, payload = self._prepare(path)

            if not valid:
                self.hide_overlay()
                event.ignore()

                return True

            _accept_copy_drop(event)
            self.show_loading(path, status=self._loading_title)
            QTimer.singleShot(0, lambda p=path, d=payload: self._run_drop_load(p, d))

            return True

        return False


def _is_text_input(widget) -> bool:
    """True for a text input or the viewport of a text edit."""
    if isinstance(widget, _TEXT_INPUT_TYPES):
        return True

    parent = widget.parentWidget()

    return isinstance(parent, (QTextEdit, QPlainTextEdit)) and (
        parent.viewport() is widget
    )


class TextInputFileDropGuard(QObject):
    """Application event filter that stops text inputs taking URL drags.

    Qt offers a ``DragEnter`` to the deepest widget accepting drops, then to
    each ancestor in turn until one accepts it; the accepting widget receives
    the following ``DragMove`` and ``Drop``. Ignoring the event and filtering
    it out of a text input therefore hands the drag to the input's ancestors:
    a pane's ``FileDropFilter`` opens the file as if it had been dropped on
    the pane, and with no such ancestor the drop is refused. Drags without
    URLs pass through untouched.
    """

    def eventFilter(self, watched, event):
        if event.type() not in _GUARDED_DRAG_EVENT_TYPES:
            return False

        if not isinstance(watched, QWidget) or not _is_text_input(watched):
            return False

        mime_data = event.mimeData()

        if mime_data is None or not mime_data.hasUrls():
            return False

        event.ignore()

        return True


def install_text_input_file_drop_guard(app) -> TextInputFileDropGuard:
    """Install the ``TextInputFileDropGuard`` on ``app`` once and return it.

    The guard is parented to ``app``, which keeps it alive; installing again
    returns the guard already in place.
    """
    guard = app.findChild(TextInputFileDropGuard)

    if guard is None:
        guard = TextInputFileDropGuard(app)
        app.installEventFilter(guard)

    return guard
