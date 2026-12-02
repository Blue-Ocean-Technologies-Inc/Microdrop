# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Top-down schematic of the two heaters, as a TraitsUI editor: an island
for the Main heater under the chip, wrapped on the bottom and both sides by
a U-shaped band for the Aux heater. Each shape carries its own name, live
reading, target field and refresh button. The artwork and the places of
those parts live in ``images/heater_schematic.svg``; a shape fills with the
heating colour while its heater is on, and a click on its body flips it."""

# Standard library imports.
from collections import namedtuple
from pathlib import Path

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtSvg, QtWidgets
from traits.api import HasTraits, Instance, List, observe
from traitsui.api import BasicEditorFactory
from traitsui.qt.editor import Editor as QtEditor

# Microdrop package imports.
from portable_dropbot_controller.consts import TEMP_TARGET_C_BOUNDS

# Microdrop style imports.
from microdrop_style.button_styles import ICON_FONT_FAMILY
from microdrop_style.colors import BLACK, WARNING_COLOR
from microdrop_style.icons.icons import ICON_REFRESH

#: The schematic artwork, with ``{{TOKEN}}`` placeholders for the colours.
SCHEMATIC_SVG_PATH = Path(__file__).parent.parent / "images" / "heater_schematic.svg"

#: Element id in the SVG per heater slot, in slot (and hit-test) order. The
#: layout slots of a heater are ``<id>-name``, ``-reading``, ``-field`` and
#: ``-refresh``.
SCHEMATIC_ELEMENT_IDS = ("main", "aux")

#: Floored so the shapes keep room for their field; the height follows the
#: drawing at its full width.
SCHEMATIC_MIN_WIDTH_PX = 400
SCHEMATIC_HEIGHT_PX = 228
#: The drawing is centred in the widget and never wider than this.
SCHEMATIC_MAX_CONTENT_WIDTH_PX = 480
SCHEMATIC_MARGIN_PX = 4
SCHEMATIC_DISABLED_OPACITY = 0.5

#: Text heights as a fraction of their layout slot's height.
NAME_TEXT_FRACTION = 0.6
READING_TEXT_FRACTION = 0.62
REFRESH_POINT_SIZE_PX = 14
TARGET_STEP_C = 0.5
TARGET_DECIMALS = 1
TARGET_SUFFIX = " °C"

#: The SVG is read once; every state change substitutes into this text.
_SVG_TEMPLATE = SCHEMATIC_SVG_PATH.read_text(encoding="utf-8")

#: What one shape shows: its name, whether it is heating, its reading text.
HeaterShape = namedtuple("HeaterShape", "label on reading")


class _TargetSpinBox(QtWidgets.QDoubleSpinBox):
    """The target field: commits on Enter, or on leaving it after an edit,
    never when it merely lost focus untouched."""

    #: The value to send as the heater's target.
    committed = QtCore.Signal(float)

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setRange(*TEMP_TARGET_C_BOUNDS)
        self.setDecimals(TARGET_DECIMALS)
        self.setSingleStep(TARGET_STEP_C)
        self.setSuffix(TARGET_SUFFIX)
        self.setKeyboardTracking(False)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        # A wheel turn over an unfocused field would silently retarget it.
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)
        # The widget behind is a pointing hand; a field is not a button.
        self.setCursor(QtCore.Qt.CursorShape.ArrowCursor)

        #: The value last shown or sent; an unchanged value is not re-sent.
        self._settled_value = self.value()
        self._enter_pressed = False

        self.editingFinished.connect(self._on_editing_finished)

    def show_value(self, value):
        """Show the model's target without committing it."""
        self._settled_value = value

        blocker = QtCore.QSignalBlocker(self)
        self.setValue(value)
        blocker.unblock()

    def keyPressEvent(self, event):
        # Enter re-sends even an unchanged value, e.g. the untouched default.
        self._enter_pressed = event.key() in (
            QtCore.Qt.Key.Key_Return,
            QtCore.Qt.Key.Key_Enter,
        )

        super().keyPressEvent(event)

    def _on_editing_finished(self):
        self.interpretText()

        value = self.value()

        if self._enter_pressed or value != self._settled_value:
            self._settled_value = value
            self.committed.emit(value)

        self._enter_pressed = False


class HeaterSchematicWidget(QtWidgets.QWidget):
    """Renders the heaters from the SVG, slot 0 the island and slot 1 the
    U-shaped band behind it, and hosts each one's target field and refresh
    button over its shape."""

    #: Slot index of the shape body that was clicked.
    heater_clicked = QtCore.Signal(int)
    #: Slot index and value of a target field that was committed.
    target_committed = QtCore.Signal(int, float)
    #: Slot index whose refresh button was pressed.
    read_requested = QtCore.Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)

        #: A ``HeaterShape`` per slot, in slot order.
        self._shapes = [HeaterShape("", False, "-") for _ in SCHEMATIC_ELEMENT_IDS]

        #: Renderer of the SVG with the current colours substituted.
        self._renderer = QtSvg.QSvgRenderer(self)

        #: ``{(element id, size): QImage}`` alpha masks, built lazily.
        self._masks = {}

        self._target_fields = []
        self._refresh_buttons = []

        for slot in range(len(SCHEMATIC_ELEMENT_IDS)):
            field = _TargetSpinBox(self)
            field.committed.connect(
                lambda value, slot=slot: self.target_committed.emit(slot, value)
            )

            button = self._make_refresh_button(slot)

            self._target_fields.append(field)
            self._refresh_buttons.append(button)

        self.setMinimumWidth(SCHEMATIC_MIN_WIDTH_PX)
        self.setMaximumWidth(SCHEMATIC_MAX_CONTENT_WIDTH_PX + 2 * SCHEMATIC_MARGIN_PX)
        self.setFixedHeight(SCHEMATIC_HEIGHT_PX)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        self._reload_svg()
        self._place_children()

    def _make_refresh_button(self, slot):
        button = QtWidgets.QToolButton(self)
        font = QtGui.QFont(ICON_FONT_FAMILY)
        font.setPointSize(REFRESH_POINT_SIZE_PX)

        button.setFont(font)
        button.setText(ICON_REFRESH)
        button.setToolTip("Read now")
        button.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
        button.setAutoRaise(True)
        button.clicked.connect(
            lambda _=False, slot=slot: self.read_requested.emit(slot)
        )

        return button

    def sizeHint(self):
        return QtCore.QSize(
            SCHEMATIC_MAX_CONTENT_WIDTH_PX + 2 * SCHEMATIC_MARGIN_PX,
            SCHEMATIC_HEIGHT_PX,
        )

    def set_shapes(self, shapes):
        """Show a ``HeaterShape`` per slot and repaint."""
        self._shapes = list(shapes)

        self._reload_svg()
        self.update()

    def set_target(self, slot, value):
        """Show a heater's target in its field."""
        self._target_fields[slot].show_value(value)

    def changeEvent(self, event):
        if event.type() == QtCore.QEvent.Type.PaletteChange:
            self._reload_svg()

        super().changeEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)

        self._place_children()

    def _is_on(self, slot):
        return slot < len(self._shapes) and self._shapes[slot].on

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
        """Where the drawing sits: centred, aspect kept, fitted to the widget."""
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

    def _element_rect(self, element_id, content=None):
        """Pixel rect of an SVG element, by the same viewBox mapping the
        drawing and the hit masks use."""
        content = content or self._content_rect()
        view_box = self._renderer.viewBoxF()
        bounds = self._renderer.boundsOnElement(element_id)
        sx = content.width() / view_box.width()
        sy = content.height() / view_box.height()

        return QtCore.QRectF(
            content.left() + (bounds.x() - view_box.x()) * sx,
            content.top() + (bounds.y() - view_box.y()) * sy,
            bounds.width() * sx,
            bounds.height() * sy,
        )

    def _place_children(self):
        """Put each target field and refresh button over its layout slot."""
        content = self._content_rect()

        for element_id, field, button in zip(
            SCHEMATIC_ELEMENT_IDS, self._target_fields, self._refresh_buttons
        ):
            field.setGeometry(
                self._element_rect(f"{element_id}-field", content).toRect()
            )
            button.setGeometry(
                self._element_rect(f"{element_id}-refresh", content).toRect()
            )

    def _mask(self, element_id, size):
        """Alpha mask of one SVG element over a drawing of ``size``, built once
        per size."""
        key = (element_id, size)

        if key not in self._masks:
            image = QtGui.QImage(size, QtGui.QImage.Format.Format_ARGB32)
            image.fill(QtCore.Qt.GlobalColor.transparent)

            # The element is drawn at its own place in the viewBox, so the mask
            # lines up with the drawing.
            target = self._element_rect(
                element_id, QtCore.QRectF(QtCore.QPointF(), size)
            )

            painter = QtGui.QPainter(image)
            self._renderer.render(painter, element_id, target)
            painter.end()

            self._masks[key] = image

        return self._masks[key]

    def _draw_text(self, painter, rect, text, bold):
        font = painter.font()
        font.setPixelSize(
            max(
                1,
                int(
                    rect.height()
                    * (READING_TEXT_FRACTION if bold else NAME_TEXT_FRACTION)
                ),
            )
        )
        font.setBold(bold)

        painter.setFont(font)
        painter.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, text)

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)

        palette = self.palette()
        content = self._content_rect()

        if not self.isEnabled():
            painter.setOpacity(SCHEMATIC_DISABLED_OPACITY)

        self._renderer.render(painter, content)

        # Text uses the widget font, which an SVG <text> would not follow.
        for element_id, shape in zip(SCHEMATIC_ELEMENT_IDS, self._shapes):
            painter.setPen(
                QtGui.QColor(BLACK) if shape.on else palette.windowText().color()
            )

            self._draw_text(
                painter,
                self._element_rect(f"{element_id}-name", content),
                shape.label,
                False,
            )
            self._draw_text(
                painter,
                self._element_rect(f"{element_id}-reading", content),
                shape.reading,
                True,
            )

        painter.end()

    def mousePressEvent(self, event):
        content = self._content_rect()
        point = event.position() - content.topLeft()
        size = content.size().toSize()
        x, y = int(point.x()), int(point.y())

        # Slot order is also hit order: the island wins where the shapes overlap.
        for slot, element_id in enumerate(SCHEMATIC_ELEMENT_IDS):
            mask = self._mask(element_id, size)

            if mask.valid(x, y) and QtGui.qAlpha(mask.pixel(x, y)) > 0:
                self.heater_clicked.emit(slot)

                return


class _HeaterSchematicEditor(QtEditor):
    """Binds the schematic to a list of heater models (anything with
    ``name``, ``enabled``, ``temp_info_display``, ``temp_target_c``,
    ``set_target_button`` and ``read_info_button`` traits): repaints when
    they change, a click on a shape flips that heater's ``enabled``, a
    committed field sets the target and fires ``set_target_button``, and
    the refresh button fires ``read_info_button``."""

    heaters = List(Instance(HasTraits))

    def init(self, parent):
        self.control = HeaterSchematicWidget()
        self.control.heater_clicked.connect(self._on_heater_clicked)
        self.control.target_committed.connect(self._on_target_committed)
        self.control.read_requested.connect(self._on_read_requested)

        self.set_tooltip()

    @observe("heaters.items:[enabled,name,temp_info_display]")
    def _repaint(self, event):
        if self.control is None:
            return

        self.control.set_shapes(
            [
                HeaterShape(heater.name, heater.enabled, heater.temp_info_display)
                for heater in self.heaters
            ]
        )

    @observe("heaters:items:temp_target_c")
    def _show_target(self, event):
        if self.control is None:
            return

        self.control.set_target(self.heaters.index(event.object), event.new)

    def _on_heater_clicked(self, slot):
        heater = self.heaters[slot]

        heater.enabled = not heater.enabled

    def _on_target_committed(self, slot, value):
        heater = self.heaters[slot]

        heater.temp_target_c = value
        heater.set_target_button = True

    def _on_read_requested(self, slot):
        self.heaters[slot].read_info_button = True

    def update_editor(self):
        self.heaters = list(self.value)

        for slot, heater in enumerate(self.heaters):
            self.control.set_target(slot, heater.temp_target_c)

    def dispose(self):
        # Detaches the per-heater observers while the widget still exists.
        self.heaters = []

        super().dispose()


class HeaterSchematicEditor(BasicEditorFactory):
    """Factory for the heater schematic over a list of heater models::

        UItem("heaters", editor=HeaterSchematicEditor())

    Slot 0 of the list is drawn as the island, slot 1 as the U-shaped band
    wrapped behind it.
    """

    klass = _HeaterSchematicEditor
