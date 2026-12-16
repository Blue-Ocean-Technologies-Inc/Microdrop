# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Table touch-mode sizing, glyph scaling, sort-header styling, and keyboard
activation for plugin-management dialogs."""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets

# Microdrop style imports.
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.touch_style import TOUCH_DENSE_ROW_PX, TOUCH_TARGET_PX

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import CustomCheckboxColumn, GlyphActionColumn

# Local imports.
from .dialog_styles import (
    DESKTOP_GLYPH_PX,
    TOUCH_GLYPH_PX,
    glyph_font,
    table_header_css,
)


def _set_stylesheet_if_changed(widget, qss):
    """Apply ``qss`` only when it differs from the widget's current stylesheet."""
    if qss and widget.styleSheet() != qss:
        widget.setStyleSheet(qss)


def _table_editor(table):
    """Return the TraitsUI ``TableEditor`` backing ``table``, if any."""
    model = table.model()

    if isinstance(model, QtCore.QAbstractProxyModel):
        source_model = model.sourceModel()
        editor = getattr(source_model, "_editor", None)

        if editor is not None:
            return editor

    return getattr(model, "_editor", None)


class TableKeyFilter(QtCore.QObject):
    """Enables Return / Enter / Space keyboard activation on glyph action and
    checkbox cells in a TraitsUI ``QTableView``."""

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

        if isinstance(model, QtCore.QAbstractProxyModel):
            source_index = model.mapToSource(index)
            source_model = model.sourceModel()
        else:
            source_index = index
            source_model = model

        editor = getattr(source_model, "_editor", None) or getattr(
            model, "_editor", None
        )

        if editor is None:
            return False

        columns = getattr(editor, "columns", None) or []
        col_idx = source_index.column()

        if col_idx < 0 or col_idx >= len(columns):
            return False

        column = columns[col_idx]

        if not isinstance(column, (CustomCheckboxColumn, GlyphActionColumn)):
            return False

        rows = getattr(editor, "value", None) or []
        row_idx = source_index.row()

        if row_idx < 0 or row_idx >= len(rows):
            return False

        column.on_click(rows[row_idx])
        table_view.viewport().update()

        return True


def apply_table_glyph_font(table, touch):
    """Sync Material glyph column fonts to the active desktop/touch size."""
    editor = _table_editor(table)

    if editor is None:
        return

    px = TOUCH_GLYPH_PX if touch else DESKTOP_GLYPH_PX

    for column in getattr(editor, "columns", None) or []:
        font = getattr(column, "text_font", None)

        if isinstance(font, QtGui.QFont) and font.family() == ICON_FONT_FAMILY:
            if font.pixelSize() != px:
                column.text_font = glyph_font(px)


def apply_tables_touch_theme(control, touch, table_defaults, key_filter):
    """Apply touch/desktop row heights, column widths, glyph sizes, header
    sort indicators, and keyboard filters to every ``QTableView`` under
    ``control``."""
    for table in control.findChildren(QtWidgets.QTableView):
        table.installEventFilter(key_filter)
        vh = table.verticalHeader()
        hh = table.horizontalHeader()
        model = table.model()
        key = id(table)

        if key not in table_defaults:
            row_heights = (
                [table.rowHeight(r) for r in range(model.rowCount())]
                if model is not None
                else []
            )
            col_widths = (
                [table.columnWidth(c) for c in range(model.columnCount())]
                if model is not None
                else []
            )
            table_defaults[key] = {
                "vh_min": vh.minimumSectionSize(),
                "vh_default": vh.defaultSectionSize(),
                "hh_min": hh.minimumSectionSize(),
                "row_heights": row_heights,
                "col_widths": col_widths,
                "in_touch": False,
            }

        saved = table_defaults[key]

        if touch:
            if not saved["in_touch"] and model is not None:
                saved["row_heights"] = [
                    table.rowHeight(r) for r in range(model.rowCount())
                ]
                saved["col_widths"] = [
                    table.columnWidth(c) for c in range(model.columnCount())
                ]

            editable = table.editTriggers() != (
                QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
            )
            row_h = TOUCH_TARGET_PX if editable else TOUCH_DENSE_ROW_PX
            vh.setMinimumSectionSize(row_h)
            vh.setDefaultSectionSize(row_h)
            hh.setMinimumSectionSize(TOUCH_TARGET_PX)

            if model is not None:
                for row in range(model.rowCount()):
                    table.setRowHeight(row, row_h)

            saved["in_touch"] = True
        else:
            vh.setMinimumSectionSize(saved["vh_min"])
            vh.setDefaultSectionSize(saved["vh_default"])
            hh.setMinimumSectionSize(saved["hh_min"])

            if saved["in_touch"] and model is not None:
                for col, width in enumerate(saved["col_widths"]):
                    if col < model.columnCount() and width > 0:
                        table.setColumnWidth(col, width)

                for row in range(model.rowCount()):
                    if (
                        row < len(saved["row_heights"])
                        and saved["row_heights"][row] > 0
                    ):
                        table.setRowHeight(row, saved["row_heights"][row])
                    else:
                        table.setRowHeight(row, saved["vh_default"])

            saved["in_touch"] = False

        apply_table_glyph_font(table, touch)

        if table.isSortingEnabled() or hh.isSortIndicatorShown():
            _set_stylesheet_if_changed(hh, table_header_css(touch=touch))

        table.viewport().update()
