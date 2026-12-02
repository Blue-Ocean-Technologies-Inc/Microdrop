# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Top-down schematic of the two heaters, as a clickable TraitsUI editor:
a large centre box for the Main heater under the chip and a narrow side
box for the Aux heater. A box fills with the heating colour while its
heater is on; a click flips it."""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traits.api import HasTraits, Instance, List, observe
from traitsui.api import BasicEditorFactory
from traitsui.qt.editor import Editor as QtEditor

# Microdrop style imports.
from microdrop_style.colors import BLACK, WARNING_COLOR

#: Fixed height, sized to the boxes and their labels; the width follows
#: the pane, floored so the boxes stay clickable.
SCHEMATIC_HEIGHT_PX = 90
SCHEMATIC_MIN_WIDTH_PX = 160
#: The drawing is centred in the pane and never wider than this.
SCHEMATIC_MAX_CONTENT_WIDTH_PX = 320
SCHEMATIC_MARGIN_PX = 4
SCHEMATIC_GAP_PX = 8
SCHEMATIC_CORNER_RADIUS_PX = 6
SCHEMATIC_PEN_WIDTH_PX = 2
#: Side box width as a fraction of the drawing area.
SCHEMATIC_SIDE_BOX_FRACTION = 0.22
SCHEMATIC_DISABLED_OPACITY = 0.5


class HeaterSchematicWidget(QtWidgets.QWidget):
    """Paints two heater boxes, slot 0 the large centre one and slot 1
    the narrow side one, and emits the slot of a clicked box."""

    #: Slot index of the box that was clicked.
    heater_clicked = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        #: ``(label, on)`` per slot, in slot order.
        self._heaters = []

        self.setMinimumWidth(SCHEMATIC_MIN_WIDTH_PX)
        self.setFixedHeight(SCHEMATIC_HEIGHT_PX)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QtCore.QSize(SCHEMATIC_MIN_WIDTH_PX, SCHEMATIC_HEIGHT_PX)

    def set_heaters(self, heaters):
        """Show ``(label, on)`` per slot and repaint."""
        self._heaters = list(heaters)
        self.update()

    def _box_rects(self):
        """The Main box centred, the Aux box at the right edge."""
        inner = QtCore.QRectF(self.rect()).adjusted(
            SCHEMATIC_MARGIN_PX,
            SCHEMATIC_MARGIN_PX,
            -SCHEMATIC_MARGIN_PX,
            -SCHEMATIC_MARGIN_PX,
        )
        spare = max(0.0, inner.width() - SCHEMATIC_MAX_CONTENT_WIDTH_PX)
        inner.adjust(spare / 2, 0, -spare / 2, 0)

        side_width = inner.width() * SCHEMATIC_SIDE_BOX_FRACTION
        offset = side_width + SCHEMATIC_GAP_PX

        main = inner.adjusted(offset, 0, -offset, 0)
        side = QtCore.QRectF(
            inner.right() - side_width, inner.top(), side_width, inner.height()
        )

        return [main, side]

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        palette = self.palette()

        if not self.isEnabled():
            painter.setOpacity(SCHEMATIC_DISABLED_OPACITY)

        for (label, on), rect in zip(self._heaters, self._box_rects()):
            outline = QtGui.QColor(WARNING_COLOR if on else palette.mid().color())

            painter.setPen(QtGui.QPen(outline, SCHEMATIC_PEN_WIDTH_PX))
            painter.setBrush(
                QtGui.QColor(WARNING_COLOR) if on else QtCore.Qt.BrushStyle.NoBrush
            )
            painter.drawRoundedRect(
                rect, SCHEMATIC_CORNER_RADIUS_PX, SCHEMATIC_CORNER_RADIUS_PX
            )

            painter.setPen(QtGui.QColor(BLACK) if on else palette.windowText().color())
            painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, label)

        painter.end()

    def mousePressEvent(self, event):
        for slot, rect in enumerate(self._box_rects()[: len(self._heaters)]):
            if rect.contains(event.position()):
                self.heater_clicked.emit(slot)

                return


class _HeaterSchematicEditor(QtEditor):
    """Binds the schematic to a list of heater models (anything with
    ``name`` and ``enabled`` traits): repaints when either changes, and a
    click flips that heater's ``enabled``."""

    heaters = List(Instance(HasTraits))

    def init(self, parent):
        self.control = HeaterSchematicWidget()
        self.control.heater_clicked.connect(self._on_heater_clicked)

        self.set_tooltip()

    @observe("heaters.items:[enabled,name]")
    def _repaint(self, event):
        if self.control is None:
            return

        self.control.set_heaters(
            [(heater.name, heater.enabled) for heater in self.heaters]
        )

    def _on_heater_clicked(self, slot):
        heater = self.heaters[slot]

        heater.enabled = not heater.enabled

    def update_editor(self):
        self.heaters = list(self.value)

    def dispose(self):
        # Detaches the per-heater observers while the widget still exists.
        self.heaters = []

        super().dispose()


class HeaterSchematicEditor(BasicEditorFactory):
    """Factory for the heater schematic over a list of heater models::

        UItem("heaters", editor=HeaterSchematicEditor())

    Slot 0 of the list is drawn as the large centre box, slot 1 as the
    narrow side box.
    """

    klass = _HeaterSchematicEditor
