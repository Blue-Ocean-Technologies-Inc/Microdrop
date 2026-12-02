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
a square island for the Main heater under the chip, wrapped on the bottom
and both sides by a U-shaped band for the Aux heater. A shape fills with
the heating colour while its heater is on; a click flips it."""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traits.api import HasTraits, Instance, List, observe
from traitsui.api import BasicEditorFactory
from traitsui.qt.editor import Editor as QtEditor

# Microdrop style imports.
from microdrop_style.colors import BLACK, WARNING_COLOR

#: Fixed height, sized to the island, the band under it and the labels; the
#: width follows the pane, floored so the shapes stay clickable.
SCHEMATIC_HEIGHT_PX = 120
SCHEMATIC_MIN_WIDTH_PX = 160
#: The drawing is centred in the pane and never wider than this.
SCHEMATIC_MAX_CONTENT_WIDTH_PX = 320
SCHEMATIC_MARGIN_PX = 4
SCHEMATIC_CORNER_RADIUS_PX = 6
SCHEMATIC_PEN_WIDTH_PX = 2
#: Band thickness as a fraction of the island height.
SCHEMATIC_BAND_FRACTION = 0.28
#: How far the island overlaps the band, so the band reads as tucked behind.
SCHEMATIC_BAND_OVERLAP_PX = 6
#: Clear space between the island and each band arm.
SCHEMATIC_ARM_GAP_PX = 3
#: How far each arm rises above the island's bottom edge, as a fraction of
#: the island height.
SCHEMATIC_LEFT_ARM_RISE_FRACTION = 0.12
SCHEMATIC_RIGHT_ARM_RISE_FRACTION = 0.3
SCHEMATIC_DISABLED_OPACITY = 0.5


class HeaterSchematicWidget(QtWidgets.QWidget):
    """Paints the heaters, slot 0 the square island and slot 1 the U-shaped
    band behind it, and emits the slot of a clicked shape."""

    #: Slot index of the shape that was clicked.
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

    def _shapes(self):
        """``(path, label_rect)`` per slot: the island, then the U band."""
        inner = QtCore.QRectF(self.rect()).adjusted(
            SCHEMATIC_MARGIN_PX,
            SCHEMATIC_MARGIN_PX,
            -SCHEMATIC_MARGIN_PX,
            -SCHEMATIC_MARGIN_PX,
        )
        content_width = min(inner.width(), SCHEMATIC_MAX_CONTENT_WIDTH_PX)

        island_height = (inner.height() + SCHEMATIC_BAND_OVERLAP_PX) / (
            1 + SCHEMATIC_BAND_FRACTION
        )
        band = island_height * SCHEMATIC_BAND_FRACTION
        arm_width = band

        island_width = min(
            island_height,
            content_width - 2 * (arm_width + SCHEMATIC_ARM_GAP_PX),
        )
        total_width = island_width + 2 * (arm_width + SCHEMATIC_ARM_GAP_PX)

        left = inner.left() + (inner.width() - total_width) / 2
        island = QtCore.QRectF(
            left + arm_width + SCHEMATIC_ARM_GAP_PX,
            inner.top(),
            island_width,
            island_height,
        )

        bar = QtCore.QRectF(left, inner.bottom() - band, total_width, band)
        left_arm = QtCore.QRectF(
            left,
            island.bottom() - island_height * SCHEMATIC_LEFT_ARM_RISE_FRACTION,
            arm_width,
            inner.bottom()
            - island.bottom()
            + island_height * SCHEMATIC_LEFT_ARM_RISE_FRACTION,
        )
        right_arm = QtCore.QRectF(
            bar.right() - arm_width,
            island.bottom() - island_height * SCHEMATIC_RIGHT_ARM_RISE_FRACTION,
            arm_width,
            inner.bottom()
            - island.bottom()
            + island_height * SCHEMATIC_RIGHT_ARM_RISE_FRACTION,
        )

        island_path = QtGui.QPainterPath()
        island_path.addRoundedRect(
            island, SCHEMATIC_CORNER_RADIUS_PX, SCHEMATIC_CORNER_RADIUS_PX
        )

        band_path = QtGui.QPainterPath()

        for rect in (bar, left_arm, right_arm):
            band_path.addRoundedRect(
                rect, SCHEMATIC_CORNER_RADIUS_PX, SCHEMATIC_CORNER_RADIUS_PX
            )

        band_path = band_path.simplified()

        # The label sits on the part of the bar that shows below the island.
        bar_label = QtCore.QRectF(
            bar.left(), island.bottom(), bar.width(), bar.bottom() - island.bottom()
        )

        return [(island_path, island), (band_path, bar_label)]

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        palette = self.palette()

        if not self.isEnabled():
            painter.setOpacity(SCHEMATIC_DISABLED_OPACITY)

        # Band first so the island sits on top of it.
        for slot in (1, 0):
            if slot >= len(self._heaters):
                continue

            label, on = self._heaters[slot]
            path, label_rect = self._shapes()[slot]

            outline = QtGui.QColor(WARNING_COLOR if on else palette.mid().color())

            painter.setPen(QtGui.QPen(outline, SCHEMATIC_PEN_WIDTH_PX))
            # An opaque idle fill keeps the band from showing through the island.
            painter.setBrush(
                QtGui.QColor(WARNING_COLOR) if on else palette.window().color()
            )
            painter.drawPath(path)

            painter.setPen(QtGui.QColor(BLACK) if on else palette.windowText().color())
            painter.drawText(label_rect, QtCore.Qt.AlignmentFlag.AlignCenter, label)

        painter.end()

    def mousePressEvent(self, event):
        # Slot order is also hit order: the island wins where the shapes overlap.
        for slot, (path, _) in enumerate(self._shapes()[: len(self._heaters)]):
            if path.contains(event.position()):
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

    Slot 0 of the list is drawn as the square island, slot 1 as the U-shaped
    band wrapped behind it.
    """

    klass = _HeaterSchematicEditor
