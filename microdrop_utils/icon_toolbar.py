# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!
"""Helper to render icon-font glyphs on TraitsUI toolbars."""

# Enthought library imports.
from pyface.qt import QtGui, QtWidgets

# Microdrop style imports.
from microdrop_style.button_styles import ICON_FONT_FAMILY

#: Point size of the Material Symbols glyph rendered on an icon toolbar button.
ICON_TOOLBAR_POINT_SIZE = 16


def style_icon_toolbar(control, point_size=ICON_TOOLBAR_POINT_SIZE, pixel_size=None):
    """Apply the Material Symbols icon font to every toolbar under ``control``.

    Setting the font on a ``QToolBar`` alone does not reach its child
    ``QToolButton``s once an application stylesheet is installed (Qt's
    ``QStyleSheetStyle`` breaks parent-to-child font inheritance), so apply
    it directly to each ``QAction`` and its button widget too.
    """
    if control is None:
        return

    font = QtGui.QFont(ICON_FONT_FAMILY)

    if pixel_size is not None:
        font.setPixelSize(pixel_size)
    else:
        font.setPointSize(point_size)

    for toolbar in control.findChildren(QtWidgets.QToolBar):
        toolbar.setFont(font)

        for action in toolbar.actions():
            action.setFont(font)
            widget = toolbar.widgetForAction(action)

            if widget is not None:
                widget.setFont(font)
