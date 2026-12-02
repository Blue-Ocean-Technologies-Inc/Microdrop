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
and both sides by a U-shaped band for the Aux heater. The artwork lives in
``images/heater_schematic.svg``; a shape fills with the heating colour while
its heater is on, and a click flips it."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtSvg, QtWidgets
from traits.api import HasTraits, Instance, List, observe
from traitsui.api import BasicEditorFactory
from traitsui.qt.editor import Editor as QtEditor

# Microdrop style imports.
from microdrop_style.colors import BLACK, WARNING_COLOR

#: The schematic artwork, with ``{{TOKEN}}`` placeholders for the colours.
SCHEMATIC_SVG_PATH = Path(__file__).parent.parent / "images" / "heater_schematic.svg"

#: Element id in the SVG per heater slot, in slot (and hit-test) order.
SCHEMATIC_ELEMENT_IDS = ("main", "aux")

#: Where each slot's label sits in SVG coordinates: the island, and the part
#: of the band that shows below it.
SCHEMATIC_LABEL_RECTS = (
    QtCore.QRectF(46, 4, 128, 120),
    QtCore.QRectF(4, 132, 212, 34),
)

#: Fixed height, sized to the island, the band under it and the labels; the
#: width follows the pane, floored so the shapes stay clickable.
SCHEMATIC_HEIGHT_PX = 120
SCHEMATIC_MIN_WIDTH_PX = 160
#: The drawing is centred in the pane and never wider than this.
SCHEMATIC_MAX_CONTENT_WIDTH_PX = 320
SCHEMATIC_MARGIN_PX = 4
SCHEMATIC_DISABLED_OPACITY = 0.5

#: The SVG is read once; every state change substitutes into this text.
_SVG_TEMPLATE = SCHEMATIC_SVG_PATH.read_text(encoding="utf-8")


class HeaterSchematicWidget(QtWidgets.QWidget):
    """Renders the heaters from the SVG, slot 0 the square island and slot 1
    the U-shaped band behind it, and emits the slot of a clicked shape."""

    #: Slot index of the shape that was clicked.
    heater_clicked = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        #: ``(label, on)`` per slot, in slot order.
        self._heaters = []

        #: Renderer of the SVG with the current colours substituted.
        self._renderer = QtSvg.QSvgRenderer(self)

        #: ``{(element id, size): QImage}`` alpha masks, built lazily.
        self._masks = {}

        self.setMinimumWidth(SCHEMATIC_MIN_WIDTH_PX)
        self.setFixedHeight(SCHEMATIC_HEIGHT_PX)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self._reload_svg()

    def sizeHint(self):
        return QtCore.QSize(SCHEMATIC_MIN_WIDTH_PX, SCHEMATIC_HEIGHT_PX)

    def set_heaters(self, heaters):
        """Show ``(label, on)`` per slot and repaint."""
        self._heaters = list(heaters)

        self._reload_svg()
        self.update()

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.Type.PaletteChange:
            self._reload_svg()

        super().changeEvent(event)

    def _is_on(self, slot):
        return slot < len(self._heaters) and self._heaters[slot][1]

    def _reload_svg(self):
        """Substitute the current state's colours into the SVG."""
        palette = self.palette()
        svg = _SVG_TEMPLATE

        for slot, element_id in enumerate(SCHEMATIC_ELEMENT_IDS):
            prefix = element_id.upper()
            on = self._is_on(slot)

            # An opaque idle fill keeps the band from showing through the island.
            colours = {
                f"{prefix}_FILL": WARNING_COLOR
                if on
                else palette.window().color().name(),
                f"{prefix}_STROKE": WARNING_COLOR
                if on
                else palette.mid().color().name(),
            }

            for token, value in colours.items():
                svg = svg.replace("{{" + token + "}}", value)

        self._renderer.load(QtCore.QByteArray(svg.encode("utf-8")))

    def _content_rect(self):
        """Where the drawing sits: centred, aspect kept, fitted to the pane."""
        inner = QtCore.QRectF(self.rect()).adjusted(
            SCHEMATIC_MARGIN_PX,
            SCHEMATIC_MARGIN_PX,
            -SCHEMATIC_MARGIN_PX,
            -SCHEMATIC_MARGIN_PX,
        )
        view_box = self._renderer.viewBoxF()
        scale = min(
            min(inner.width(), SCHEMATIC_MAX_CONTENT_WIDTH_PX) / view_box.width(),
            inner.height() / view_box.height(),
        )

        content = QtCore.QRectF(
            0, 0, view_box.width() * scale, view_box.height() * scale
        )
        content.moveCenter(inner.center())

        return content

    def _mask(self, element_id, size):
        """Alpha mask of one SVG element over a drawing of ``size``, built once
        per size."""
        key = (element_id, size)

        if key not in self._masks:
            image = QtGui.QImage(size, QtGui.QImage.Format.Format_ARGB32)
            image.fill(QtCore.Qt.GlobalColor.transparent)

            # The element is drawn at its own place in the viewBox, so the mask
            # lines up with the drawing.
            view_box = self._renderer.viewBoxF()
            bounds = self._renderer.boundsOnElement(element_id)
            sx = size.width() / view_box.width()
            sy = size.height() / view_box.height()
            target = QtCore.QRectF(
                (bounds.x() - view_box.x()) * sx,
                (bounds.y() - view_box.y()) * sy,
                bounds.width() * sx,
                bounds.height() * sy,
            )

            painter = QtGui.QPainter(image)
            self._renderer.render(painter, element_id, target)
            painter.end()

            self._masks[key] = image

        return self._masks[key]

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        palette = self.palette()
        content = self._content_rect()
        view_box = self._renderer.viewBoxF()
        sx = content.width() / view_box.width()
        sy = content.height() / view_box.height()

        if not self.isEnabled():
            painter.setOpacity(SCHEMATIC_DISABLED_OPACITY)

        self._renderer.render(painter, content)

        # Labels use the widget font, which an SVG <text> would not follow.
        for slot, (label, on) in enumerate(self._heaters[: len(SCHEMATIC_LABEL_RECTS)]):
            rect = SCHEMATIC_LABEL_RECTS[slot]
            label_rect = QtCore.QRectF(
                content.left() + rect.x() * sx,
                content.top() + rect.y() * sy,
                rect.width() * sx,
                rect.height() * sy,
            )

            painter.setPen(QtGui.QColor(BLACK) if on else palette.windowText().color())
            painter.drawText(label_rect, QtCore.Qt.AlignmentFlag.AlignCenter, label)

        painter.end()

    def mousePressEvent(self, event):
        content = self._content_rect()
        point = event.position() - content.topLeft()
        size = content.size().toSize()
        x, y = int(point.x()), int(point.y())

        # Slot order is also hit order: the island wins where the shapes overlap.
        for slot in range(min(len(self._heaters), len(SCHEMATIC_ELEMENT_IDS))):
            mask = self._mask(SCHEMATIC_ELEMENT_IDS[slot], size)

            if mask.valid(x, y) and QtGui.qAlpha(mask.pixel(x, y)) > 0:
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
