# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Shared accessibility, touch-mode sizing, and live palette adaptation for
plugin-management dialogs.

Attach via :func:`attach_dialog_touch_theme` in a dialog ``Handler.init`` and
keep the returned filter alive until ``Handler.closed``. The filter watches
``QEvent.StyleChange`` (touch mode toggled) and
``QEvent.ApplicationPaletteChange`` (light/dark switched) — never
``PaletteChange``, which setting a local stylesheet triggers itself.
"""

# Standard library imports.
import re

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets

# Microdrop package imports.
from microdrop_application.helpers import is_touch_mode

# Microdrop style imports.
from microdrop_style import panel_theme
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.touch_style import (
    TOUCH_DENSE_ROW_PX,
    TOUCH_GROWS_PROPERTY,
    TOUCH_TARGET_PX,
)

# Microdrop utils imports.
from microdrop_utils.icon_toolbar import style_icon_toolbar

# Local imports.
from .dialog_styles import (
    banner_style_sheet,
    icon_button_css,
    icon_label_css,
    muted_label_css,
    outlined_button_css,
    primary_button_css,
    quiet_button_css,
    section_title_css,
    status_label_css,
    subsection_title_css,
    table_header_css,
)

#: Desktop glyph button size (px) and glyph font size (px).
DESKTOP_GLYPH_BUTTON_PX = 28
DESKTOP_GLYPH_FONT_PX = 20

#: Touch glyph font size (px) inside a 44x44 target.
TOUCH_GLYPH_FONT_PX = 24

#: Horizontal spacing (px) in tool rows for desktop vs touch mode.
DESKTOP_TOOL_GAP_PX = 4
TOUCH_TOOL_GAP_PX = 8

#: Outer dialog margins and vertical row gaps (px).
DIALOG_OUTER_MARGINS = (12, 10, 12, 12)
DIALOG_ROW_GAP_PX = 6

_SEVERITY_RE = re.compile(r"/\*\s*severity:(\w+)\s*\*/")


def _extract_severity(qss):
    """Return the severity name embedded in ``qss``, or ``None``."""
    match = _SEVERITY_RE.search(qss or "")

    return match.group(1) if match else None


def _set_stylesheet_if_changed(widget, qss):
    """Apply ``qss`` only when it differs from the widget's current stylesheet."""
    if qss and widget.styleSheet() != qss:
        widget.setStyleSheet(qss)


def _is_glyph_button(button):
    """True when ``button`` renders a Material Symbols icon glyph."""
    if button.property("_plugin_glyph_button"):
        return True

    qss = button.styleSheet() or ""

    if ICON_FONT_FAMILY in qss or button.objectName() == "add_channel_button":
        button.setProperty("_plugin_glyph_button", True)

        return True

    return False


def _record_style_role(widget):
    """Tag ``widget`` once with its semantic style role (and severity, when
    present) so palette switches can rebuild its local QSS without freezing
    import-time colours."""
    qss = widget.styleSheet() or ""

    if widget.property("_plugin_style_role"):
        if not widget.property("_plugin_severity"):
            severity = _extract_severity(qss)

            if severity:
                widget.setProperty("_plugin_severity", severity)

        return widget.property("_plugin_style_role")

    if not qss:
        return ""

    role = ""

    if isinstance(widget, (QtWidgets.QPushButton, QtWidgets.QToolButton)):
        if ICON_FONT_FAMILY in qss or widget.objectName() == "add_channel_button":
            role = "icon_tool" if isinstance(widget, QtWidgets.QToolButton) else "icon"
        elif "font-weight: 600" in qss and "border: none" in qss:
            role = "primary"
        elif "font-weight: 600" in qss and "border: 1px solid" in qss:
            role = "outlined"
        elif "border: 1px solid" in qss:
            role = "quiet"
    elif isinstance(widget, QtWidgets.QLabel):
        if ICON_FONT_FAMILY in qss:
            role = "icon_label"
        elif "11.5pt" in qss:
            role = "section_title"
        elif "10.5pt" in qss:
            role = "subsection_title"
        elif "9pt" in qss or "9.0pt" in qss:
            role = "muted"
        elif "10pt" in qss or "10.0pt" in qss:
            role = "status"
    elif widget.objectName() == "status_banner" or "#status_banner" in qss:
        role = "banner"

        if widget.objectName() != "status_banner":
            widget.setObjectName("status_banner")

        widget.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)

    if role:
        widget.setProperty("_plugin_style_role", role)
        severity = _extract_severity(qss)

        if severity:
            widget.setProperty("_plugin_severity", severity)

    return role


def _rebuild_widget_css(widget, role, touch):
    """Return updated QSS for ``widget`` from the live palette and touch mode."""
    palette = panel_theme.theme_palette()
    severity = widget.property("_plugin_severity") or None

    if role == "icon":
        px = TOUCH_GLYPH_FONT_PX if touch else DESKTOP_GLYPH_FONT_PX

        return icon_button_css(px)

    if role == "icon_tool":
        px = TOUCH_GLYPH_FONT_PX if touch else DESKTOP_GLYPH_FONT_PX

        return panel_theme.icon_button_style(
            palette, pixel_size=px, selector="QToolButton"
        )

    if role == "primary":
        return primary_button_css(touch=touch)

    if role == "outlined":
        return outlined_button_css(touch=touch)

    if role == "quiet":
        return quiet_button_css(touch=touch)

    if role == "section_title":
        return section_title_css()

    if role == "subsection_title":
        return subsection_title_css()

    if role == "muted":
        return muted_label_css()

    if role == "status":
        return status_label_css(severity)

    if role == "icon_label":
        return icon_label_css(severity, pixel_size=18)

    if role == "banner":
        return banner_style_sheet(severity)

    return ""


class _TableKeyFilter(QtCore.QObject):
    """Enables Return / Enter / Space keyboard activation on GlyphActionColumn
    cells in a TraitsUI ``QTableView``."""

    def eventFilter(self, watched, event):
        if event.type() == QtCore.QEvent.Type.KeyPress and isinstance(
            watched, QtWidgets.QTableView
        ):
            if event.key() in (
                QtCore.Qt.Key.Key_Return,
                QtCore.Qt.Key.Key_Enter,
                QtCore.Qt.Key.Key_Space,
            ):
                if self._activate_current_glyph_cell(watched):
                    return True

        return False

    @staticmethod
    def _activate_current_glyph_cell(table_view):
        index = table_view.currentIndex()

        if not index.isValid():
            return False

        model = table_view.model()
        editor = getattr(model, "_editor", None)

        if editor is None:
            return False

        columns = getattr(editor, "columns", None) or []
        col_idx = index.column()

        if col_idx < 0 or col_idx >= len(columns):
            return False

        column = columns[col_idx]

        if not hasattr(column, "on_click") or not getattr(column, "glyph", ""):
            return False

        rows = getattr(editor, "value", None) or []
        row_idx = index.row()

        if row_idx < 0 or row_idx >= len(rows):
            return False

        column.on_click(rows[row_idx])

        return True


class DialogTouchThemeFilter(QtCore.QObject):
    """Retained Qt event filter keeping a dialog accessible, touch-sized, and
    synchronized with live palette / touch-mode changes."""

    def __init__(self, control, on_refresh=None):
        super().__init__(control)
        self._control = control
        self._on_refresh = on_refresh
        self._applying = False
        self._refresh_queued = False
        self._table_defaults = {}
        self._table_key_filter = _TableKeyFilter(self)

        self._install_table_key_filters()
        self.refresh()

    def detach(self):
        """Remove the event filter and release references when the dialog closes."""
        if self._control is not None:
            try:
                self._control.removeEventFilter(self)
            except RuntimeError:
                # The dialog widget was already destroyed by ui.dispose().
                pass

        self._control = None
        self._on_refresh = None
        self._table_defaults.clear()

    def eventFilter(self, watched, event):
        event_type = event.type()

        if event_type in (
            QtCore.QEvent.Type.StyleChange,
            QtCore.QEvent.Type.ApplicationPaletteChange,
        ):
            if not self._applying and not self._refresh_queued:
                self._refresh_queued = True
                QtCore.QTimer.singleShot(0, self.refresh)

        return False

    def refresh(self):
        """Apply accessibility, touch sizing, live palette QSS, and custom
        callbacks for the current application state."""
        self._refresh_queued = False
        control = self._control

        if control is None or self._applying:
            return

        self._applying = True

        try:
            touch = is_touch_mode()
            self._apply_outer_spacing(control)
            self._apply_buttons_and_fields(control, touch)
            self._apply_toolbars(control, touch)
            self._apply_tables(control, touch)
            self._apply_labels_and_banners(control, touch)

            if self._on_refresh is not None:
                self._on_refresh(touch)
        finally:
            self._applying = False

    def _install_table_key_filters(self):
        if self._control is None:
            return

        for table in self._control.findChildren(QtWidgets.QTableView):
            table.installEventFilter(self._table_key_filter)

    @staticmethod
    def _apply_outer_spacing(control):
        layout = control.layout()

        if layout is not None:
            layout.setContentsMargins(*DIALOG_OUTER_MARGINS)
            layout.setSpacing(DIALOG_ROW_GAP_PX)

    def _apply_buttons_and_fields(self, control, touch):
        for btn in control.findChildren(QtWidgets.QAbstractButton):
            tip = btn.toolTip()

            if tip:
                btn.setAccessibleName(tip)

            btn.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

            if isinstance(btn, (QtWidgets.QPushButton, QtWidgets.QToolButton)):
                role = _record_style_role(btn)

                if _is_glyph_button(btn):
                    size = TOUCH_TARGET_PX if touch else DESKTOP_GLYPH_BUTTON_PX
                    btn.setFixedSize(size, size)

                    if role:
                        _set_stylesheet_if_changed(
                            btn, _rebuild_widget_css(btn, role, touch)
                        )

                    parent_layout = (
                        btn.parentWidget().layout()
                        if btn.parentWidget() is not None
                        else None
                    )

                    if isinstance(parent_layout, QtWidgets.QHBoxLayout):
                        parent_layout.setSpacing(
                            TOUCH_TOOL_GAP_PX if touch else DESKTOP_TOOL_GAP_PX
                        )
                else:
                    btn.setProperty(TOUCH_GROWS_PROPERTY, True)
                    btn.setMinimumHeight(TOUCH_TARGET_PX if touch else 0)

                    if role:
                        _set_stylesheet_if_changed(
                            btn, _rebuild_widget_css(btn, role, touch)
                        )

        for edit in control.findChildren(QtWidgets.QLineEdit):
            edit.setProperty(TOUCH_GROWS_PROPERTY, True)
            edit.setMinimumHeight(TOUCH_TARGET_PX if touch else 0)

        for combo in control.findChildren(QtWidgets.QComboBox):
            combo.setProperty(TOUCH_GROWS_PROPERTY, True)
            combo.setMinimumHeight(TOUCH_TARGET_PX if touch else 0)

    @staticmethod
    def _apply_toolbars(control, touch):
        style_icon_toolbar(control, point_size=18 if touch else 16)

        for toolbar in control.findChildren(QtWidgets.QToolBar):
            for action in toolbar.actions():
                widget = toolbar.widgetForAction(action)

                if widget is not None:
                    tip = widget.toolTip() or action.toolTip()

                    if tip:
                        widget.setAccessibleName(tip)

                    widget.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

                    if touch:
                        widget.setFixedSize(TOUCH_TARGET_PX, TOUCH_TARGET_PX)
                    else:
                        widget.setMinimumSize(0, 0)
                        widget.setMaximumSize(16777215, 16777215)

    def _apply_tables(self, control, touch):
        for table in control.findChildren(QtWidgets.QTableView):
            table.installEventFilter(self._table_key_filter)
            vh = table.verticalHeader()
            hh = table.horizontalHeader()
            key = id(table)

            if key not in self._table_defaults:
                self._table_defaults[key] = (
                    vh.minimumSectionSize(),
                    vh.defaultSectionSize(),
                    hh.minimumSectionSize(),
                )

            if touch:
                editable = table.editTriggers() != (
                    QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
                )
                row_h = TOUCH_TARGET_PX if editable else TOUCH_DENSE_ROW_PX
                vh.setMinimumSectionSize(row_h)
                vh.setDefaultSectionSize(row_h)
                hh.setMinimumSectionSize(TOUCH_TARGET_PX)

                model = table.model()

                if model is not None:
                    for row in range(model.rowCount()):
                        table.setRowHeight(row, row_h)
            else:
                orig_min, orig_default, orig_h_min = self._table_defaults[key]
                vh.setMinimumSectionSize(orig_min)
                vh.setDefaultSectionSize(orig_default)
                hh.setMinimumSectionSize(orig_h_min)
                table.resizeRowsToContents()

            if table.isSortingEnabled() or hh.isSortIndicatorShown():
                _set_stylesheet_if_changed(hh, table_header_css(touch=touch))

            table.viewport().update()

    @staticmethod
    def _apply_labels_and_banners(control, touch):
        for widget in control.findChildren(QtWidgets.QWidget):
            if isinstance(widget, (QtWidgets.QPushButton, QtWidgets.QToolButton)):
                continue

            role = _record_style_role(widget)

            if role in (
                "section_title",
                "subsection_title",
                "muted",
                "status",
                "icon_label",
                "banner",
            ):
                _set_stylesheet_if_changed(
                    widget, _rebuild_widget_css(widget, role, touch)
                )


def attach_dialog_touch_theme(control, on_refresh=None):
    """Install and return a :class:`DialogTouchThemeFilter` on ``control``."""
    if control is None:
        return None

    filt = DialogTouchThemeFilter(control, on_refresh=on_refresh)
    control.installEventFilter(filt)

    return filt
