# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Isolated Qt helpers for the Add Plugin Channel dialog: field tagging,
horizontal column stretch, reserved validation height, error borders, tab
order, and keyboard/blur/paste event filtering."""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_EDIT, ICON_LINK, ICON_PASTE
from microdrop_style.palette_helpers import css

# Local imports.
from .consts import CHANNEL_URL_EXAMPLE
from .dialog_styles import readable_severity_color

OWNER_PLACEHOLDER = "acme"
CHANNEL_PLACEHOLDER = "tools"
VALIDATION_MIN_HEIGHT_DESKTOP_PX = 82
VALIDATION_MIN_HEIGHT_TOUCH_PX = 112


def error_input_css():
    """Palette-aware error border for an offending QLineEdit."""
    color = css(readable_severity_color("error"))

    return f"QLineEdit {{ border: 1.5px solid {color}; border-radius: 3px; }}"


def find_paste_action(menu):
    """Return the standard Paste ``QAction`` from ``menu``, or ``None``."""
    if menu is None:
        return None

    for action in menu.actions():
        if action.objectName() == "edit-paste":
            return action

    for action in menu.actions():
        label = action.text().split("\t", 1)[0].replace("&", "").strip().lower()

        if label == "paste":
            return action

    return None


def build_owner_context_menu(edit, on_paste):
    """Return ``edit``'s standard context menu with Paste routed to ``on_paste``."""
    menu = edit.createStandardContextMenu()
    paste_action = find_paste_action(menu)

    if paste_action is not None:
        try:
            paste_action.triggered.disconnect()
        except RuntimeError:
            # Already disconnected; connect our handler regardless.
            pass

        paste_action.triggered.connect(lambda _checked=False: on_paste())

    return menu


def _extract_drop_text(mime_data):
    if mime_data is None:
        return ""

    if mime_data.hasText():
        return mime_data.text()

    if mime_data.hasUrls():
        urls = mime_data.urls()

        if urls:
            return urls[0].toString()

    return ""


class AddChannelEventFilter(QtCore.QObject):
    """Handles field blur, Enter/Escape keys, Owner-field paste, and resize."""

    def __init__(self, handler, info, control):
        super().__init__(control)
        self._handler = handler
        self._info = info
        self._control = control

    def eventFilter(self, watched, event):
        event_type = event.type()

        if watched is self._control and event_type == QtCore.QEvent.Type.Resize:
            self._handler._sync_layout_mode()

            return False

        field = watched.property("_add_channel_field")

        if not field:
            return False

        if event_type == QtCore.QEvent.Type.FocusOut:
            self._mark_blurred(field)

            return False

        if event_type == QtCore.QEvent.Type.KeyPress:
            return self._handle_key_press(field, event)

        if field == "owner":
            if event_type == QtCore.QEvent.Type.ContextMenu:
                return self._handle_context_menu(watched, event)

            if event_type == QtCore.QEvent.Type.Drop:
                return self._handle_drop(event)

            if (
                event_type == QtCore.QEvent.Type.MouseButtonRelease
                and event.button() == QtCore.Qt.MouseButton.MiddleButton
            ):
                return self._handle_middle_click_paste()

        return False

    def _mark_blurred(self, field):
        entry = self._info.object

        if field == "owner":
            entry.mark_owner_blurred()
        elif field == "channel":
            entry.mark_channel_blurred()
        elif field == "url":
            entry.mark_url_blurred()

    def _paste_from_clipboard(self, mode=QtGui.QClipboard.Mode.Clipboard):
        clipboard = QtWidgets.QApplication.clipboard()
        text = clipboard.text(mode) if clipboard is not None else ""

        if text.strip():
            self._info.object.apply_paste(text)

            return True

        return False

    def _handle_context_menu(self, edit, event):
        menu = build_owner_context_menu(edit, self._paste_from_clipboard)

        if menu is None:
            return False

        event.accept()
        menu.exec(event.globalPos())
        menu.deleteLater()

        return True

    def _handle_drop(self, event):
        text = _extract_drop_text(event.mimeData())

        if text.strip():
            self._info.object.apply_paste(text)
            event.acceptProposedAction()

            return True

        return False

    def _handle_middle_click_paste(self):
        clipboard = QtWidgets.QApplication.clipboard()

        if clipboard is None or not clipboard.supportsSelection():
            return False

        return self._paste_from_clipboard(QtGui.QClipboard.Mode.Selection)

    def _handle_key_press(self, field, event):
        entry = self._info.object

        if field == "owner" and event.matches(QtGui.QKeySequence.StandardKey.Paste):
            if self._paste_from_clipboard():
                return True

        key = event.key()

        if key in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
            if field == "owner":
                self._handler._focus_field("channel")
            elif entry.attempt_submit():
                self._handler.do_add(self._info)

            return True

        if key == QtCore.Qt.Key.Key_Escape:
            self._handler.do_cancel(self._info)

            return True

        return False


def tag_add_channel_widgets(control):
    """Tag Owner/Channel/URL line edits and centre static slash labels."""
    if control is None:
        return

    for edit in control.findChildren(QtWidgets.QLineEdit):
        placeholder = edit.placeholderText()

        if placeholder == OWNER_PLACEHOLDER:
            edit.setProperty("_add_channel_field", "owner")
            edit.setAccessibleName("Owner (optional)")
        elif placeholder == CHANNEL_PLACEHOLDER:
            edit.setProperty("_add_channel_field", "channel")
            edit.setAccessibleName("Channel")
        elif placeholder == CHANNEL_URL_EXAMPLE:
            edit.setProperty("_add_channel_field", "url")
            edit.setAccessibleName("Channel URL")

    for label in control.findChildren(QtWidgets.QLabel):
        if label.text() in ("prefix.dev /", "/"):
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignVCenter)


def configure_names_row(control):
    """Give Channel slightly more horizontal width than Owner (3:2)."""
    if control is None:
        return

    for layout in control.findChildren(QtWidgets.QHBoxLayout):
        if layout.count() != 4:
            continue

        parent = layout.parentWidget()

        if parent is None:
            continue

        edits = parent.findChildren(QtWidgets.QLineEdit)
        fields = {edit.property("_add_channel_field") for edit in edits}

        if fields == {"owner", "channel"}:
            layout.setStretch(0, 0)
            layout.setStretch(1, 2)
            layout.setStretch(2, 0)
            layout.setStretch(3, 3)

            break


def find_field_edits(control, field_name):
    """Return all ``QLineEdit`` widgets tagged for ``field_name``."""
    if control is None:
        return []

    return [
        edit
        for edit in control.findChildren(QtWidgets.QLineEdit)
        if edit.property("_add_channel_field") == field_name
    ]


def visible_field_edit(control, field_name):
    """Return the currently visible ``QLineEdit`` for ``field_name``."""
    edits = find_field_edits(control, field_name)

    for edit in edits:
        if edit.isVisible():
            return edit

    return edits[0] if edits else None


def find_button(control, predicate):
    """Return the first ``QAbstractButton`` under ``control`` matching ``predicate``."""
    if control is None:
        return None

    for btn in control.findChildren(QtWidgets.QAbstractButton):
        if predicate(btn):
            return btn

    return None


def _find_validation_area(control):
    if control is None:
        return None

    area = control.findChild(QtWidgets.QWidget, "validation_area")

    if area is not None:
        return area

    btn = find_button(
        control, lambda b: b.text().replace("&", "").strip() == "Open existing channel"
    )

    if btn is None:
        return None

    parent = btn.parentWidget()

    for _ in range(3):
        if parent is None:
            return None

        parent = parent.parentWidget()

    return parent if parent is not control else None


def configure_validation_area(control, *, touch):
    """Reserve fixed minimum height so the footer never shifts, and allow
    selecting the resolved URL text."""
    area = _find_validation_area(control)

    if area is None:
        return

    min_h = (
        VALIDATION_MIN_HEIGHT_TOUCH_PX if touch else VALIDATION_MIN_HEIGHT_DESKTOP_PX
    )
    area.setMinimumHeight(min_h)

    for label in area.findChildren(QtWidgets.QLabel):
        if label.property("_plugin_style_role") == "muted":
            label.setTextInteractionFlags(
                QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
            )


def sync_mode_button(control, entry):
    """Keep the mode-switch button's tooltip and accessible name in sync."""
    btn = find_button(control, lambda b: b.text() in (ICON_LINK, ICON_EDIT))

    if btn is not None:
        tip = entry.mode_toggle_tooltip
        btn.setToolTip(tip)
        btn.setAccessibleName(tip)


def sync_error_borders(control, entry):
    """Highlight the offending editor with a theme-aware error border."""
    if control is None:
        return

    error_css = error_input_css()
    invalid_map = {
        "owner": entry.owner_invalid,
        "channel": entry.channel_invalid,
        "url": entry.url_invalid,
    }

    for field_name, is_invalid in invalid_map.items():
        qss = error_css if is_invalid else ""

        for edit in find_field_edits(control, field_name):
            if edit.styleSheet() != qss:
                edit.setStyleSheet(qss)


def sync_tab_order(control, entry):
    """Enforce spec tab order: inputs -> Paste -> mode switch ->
    Open existing -> Cancel -> Add."""
    if control is None:
        return

    chain = []

    if entry.is_names_mode:
        chain.append(visible_field_edit(control, "owner"))
        chain.append(visible_field_edit(control, "channel"))
    else:
        chain.append(visible_field_edit(control, "url"))

    chain.append(find_button(control, lambda b: b.text() == ICON_PASTE))
    chain.append(find_button(control, lambda b: b.text() in (ICON_LINK, ICON_EDIT)))
    chain.append(
        find_button(
            control,
            lambda b: b.text().replace("&", "").strip() == "Open existing channel",
        )
    )
    chain.append(
        find_button(control, lambda b: b.text().replace("&", "").strip() == "Cancel")
    )
    chain.append(
        find_button(control, lambda b: b.text().replace("&", "").strip() == "Add")
    )

    widgets = [w for w in chain if w is not None]

    for first, second in zip(widgets, widgets[1:]):
        QtWidgets.QWidget.setTabOrder(first, second)
