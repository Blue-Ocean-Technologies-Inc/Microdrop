# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import html
import math
from functools import partial

# Third-party imports.
from PySide6.QtWidgets import QToolButton

# Enthought library imports.
from pyface.qt import QtWidgets
from pyface.qt.QtCore import (
    Property as QtProperty,  # aliased: traits.api.Property (below) shadows it
)
from pyface.qt.QtCore import (
    QEasingCurve,
    QEvent,
    QObject,
    QPoint,
    QPointF,
    QPropertyAnimation,
    QRectF,
    QSequentialAnimationGroup,
    QSize,
    Qt,
    Slot,
)
from pyface.qt.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QKeySequence,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QShortcut,
)
from pyface.qt.QtWidgets import (
    QBoxLayout,
    QCheckBox,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QKeySequenceEdit,
    QLabel,
    QPushButton,
    QSizePolicy,
)
from traits.api import (
    Any,
    Bool,
    Callable,
    Float,
    HasTraits,
    Int,
    List,
    Property,
    Range,
    Str,
    TraitError,
    Union,
    observe,
)
from traitsui.api import (
    BasicEditorFactory,
    Controller,
    EnumEditor,
    Handler,
    HGroup,
    Label,
    RangeEditor,
    UIInfo,
    UItem,
)
from traitsui.api import (
    ObjectColumn as ObjectTableColumn_,
)
from traitsui.api import (
    TableColumn as TableColumn_,
)
from traitsui.qt.color_editor import ToolkitEditorFactory as QtColorEditor
from traitsui.qt.editor import Editor as QtEditor
from traitsui.qt.table_editor import TableDelegate

# Microdrop style imports.
from microdrop_style.button_styles import BUTTON_MIN_HEIGHT, ICON_FONT_FAMILY
from microdrop_style.colors import (
    ACCENT_COLOR,
    BLACK,
    GREY,
    PRIMARY_COLOR,
    SUCCESS_COLOR,
    WHITE,
)
from microdrop_style.helpers import is_dark_mode
from microdrop_style.icons.icons import (
    ICON_DESELECT,
    ICON_VISIBILITY,
    ICON_VISIBILITY_OFF,
    ICON_SELECT_All,
)

# Microdrop utils imports.
from microdrop_utils.pyside_helpers import (
    MarqueeComboBox,
    _ClickablePixmapLabel,
    _ScalingPixmapLabel,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# QDoubleSpinBox rejects math.inf as a bound — this stands in for
# "unbounded" wherever a spinbox range is conceptually infinite
# (negate it for an unbounded minimum).
DOUBLE_SPINBOX_UNBOUNDED_MAX = 1e12

DEFAULT_GLYPH_POINT_SIZE_PX = 16

#: The running-step row highlight, matching the protocol tree's active row.
ACTIVE_ROW_BACKGROUND = "#005ac8"

#: Qt's default child-layout margin and item spacing (QStyle
#: PM_LayoutLeftMargin / PM_LayoutHorizontalSpacing on the app styles).
#: TraitsUI groups use the spacing but drop the margin, so a row that must
#: line up with a plain Qt row needs a MARGIN - SPACING leading spacer.
QT_LAYOUT_MARGIN_PX = 9
QT_LAYOUT_SPACING_PX = 6

# Drag grip for resizing a table's row-number header (see
# make_table_row_header_resizable): grip strip width along the header's
# right edge, and the narrowest the user can drag the header down to.
TABLE_ROW_HEADER_RESIZE_GRIP_PX = 4
TABLE_ROW_HEADER_MINIMUM_WIDTH_PX = 12


def toggle_editor_default_style_sheet_factory(
    checked,
    border="none",
    border_radius="4px",
    padding="8px 16px",
    font_weight="bold",
    max_width="100px",
    other="",
):
    background = SUCCESS_COLOR if checked else GREY["lighter"]
    foreground = "white" if checked else "#333333"
    return f"""
            QPushButton {{
                background-color: {background};
                color: {foreground};
                border: {border};
                border-radius: {border_radius};
                padding: {padding};
                font-weight: {font_weight};
                max-width: {max_width};
                {other}
            }}
            QPushButton:disabled {{
                background-color: {GREY["light"]};
                color: {GREY["dark"]};
            }}
        """


class TableColumn(TableColumn_):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

        self.cell_color = None
        self.read_only_cell_color = None

    def get_text_color(self, object):
        """Returns the text color for the column for a specified object."""
        return WHITE if is_dark_mode() else BLACK


class ObjectColumn(ObjectTableColumn_):
    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)

        self.cell_color = None
        self.read_only_cell_color = None

    def get_text_color(self, object):
        """Returns the text color for the column for a specified object."""
        return "white" if is_dark_mode() else "black"


class ColorRenderer(TableDelegate):
    """Cell delegate that paints the whole cell in the value's color.

    Subclasses TraitsUI's TableDelegate (not a bare QStyledItemDelegate):
    a column ``renderer`` REPLACES the table's delegate for that column, so
    it must also provide ``createEditor`` — inherited here — or double-click
    editing silently dies. Via TableDelegate, editing opens the column
    trait's own editor (for a Color trait, the standard color picker)."""

    def paint(self, painter, option, index):
        value = index.data()
        color = QColor(value)

        painter.save()

        # Draw the rectangle with the given color
        rect = option.rect
        painter.setBrush(color)
        painter.setPen(color)
        painter.drawRect(rect)

        painter.restore()


class ColorColumn(ObjectColumn):
    def __init__(self, **traits):  # Stolen from traitsui/extra/checkbox_column.py
        """Initializes the object."""
        super().__init__(**traits)

        # force the renderer to be our color renderer
        self.renderer = ColorRenderer()
        # The renderer rebuilds a QColor from the cell's TEXT, so format the
        # value to a hex name — a hex string passes through unchanged, and a
        # Color/QColor trait (whose str() QColor cannot parse) becomes one.
        if self.format_func is None:
            self.format_func = lambda value: QColor(value).name()


class HexColorEditor(QtColorEditor):
    """Color editor for a Str trait holding a hex colour ("#1f77b4"), the
    way the analysis styles store theirs: the picker opens on that colour
    and writes the chosen one back as hex rather than as a QColor. As a
    ColorColumn's ``editor``, double-clicking a swatch cell opens it."""

    def to_qt_color(self, editor):
        return QColor(getattr(editor.object, editor.name))

    def from_qt_color(self, color):
        return color.name()

    def str_color(self, color):
        return color if isinstance(color, str) else QColor(color).name()


class CustomCheckboxColumn(ObjectColumn):
    def traits_init(self):
        self.format_func = self.formatter
        self.text_font = QFont(ICON_FONT_FAMILY, 15)

    def formatter(self, value):  # No self since were just passing it as a function
        return ICON_SELECT_All if value else ICON_DESELECT

    def on_click(self, object):
        current_val = object.trait_get(self.name)[self.name]
        object.trait_set(**{self.name: not current_val})


class VisibleColumn(CustomCheckboxColumn):
    def formatter(self, value):
        return ICON_VISIBILITY if value else ICON_VISIBILITY_OFF


class GlyphActionColumn(ObjectColumn):
    """Read-only table column that always renders a fixed Material Symbols glyph
    and fires a named Event (or sets a Bool) on the row when clicked — for
    per-row actions like open / upgrade / delete. The toggle-with-two-glyphs
    variant is :class:`CustomCheckboxColumn`.

        GlyphActionColumn(name="dist_name", label="Uninstall",
                          glyph=ICON_DELETE, fire="uninstall")

    ``name`` may point at any readable row trait (used only for column
    identity — the cell text is always ``glyph``); ``fire`` names the row's
    Event/Bool trait set True on click.
    """

    #: Material Symbols ligature/codepoint shown in every cell.
    glyph = Str()
    #: Name of the Event/Bool trait on the row set True when the cell is clicked.
    fire = Str()
    #: Icon font point size.
    icon_point_size = Int(DEFAULT_GLYPH_POINT_SIZE_PX)

    def traits_init(self):
        self.editable = False
        self.horizontal_alignment = "center"
        self.text_font = QFont(ICON_FONT_FAMILY, self.icon_point_size)

    def get_value(self, object):
        return self.glyph

    def on_click(self, object):
        if self.fire:
            setattr(object, self.fire, True)


class LinkColumn(ObjectColumn):
    """Read-only table column that renders its text as an underlined link and
    fires a named Event (or sets a Bool) on the row when a non-empty cell is
    clicked — e.g. to open the file a row names.

        LinkColumn(name="file", label="File", fire="open_file")
    """

    #: Name of the Event/Bool trait on the row set True when the link is clicked.
    fire = Str()

    def traits_init(self):
        self.editable = False
        font = QFont()
        font.setUnderline(True)
        self.text_font = font

    def get_text_color(self, object):
        return PRIMARY_COLOR

    def on_click(self, object):
        if self.fire and self.get_value(object):
            setattr(object, self.fire, True)


class ActiveRowColumnMixin(HasTraits):
    """Paints a row in the running-step highlight (solid blue, white text)
    while the row's ``active_trait`` is True — the protocol tree's look for
    the step being executed. Mix in ahead of a column class::

        class ActiveRowObjectColumn(ActiveRowColumnMixin, ObjectColumn): ...
    """

    #: Name of the Bool trait on the row that marks it as the active one.
    active_trait = Str("active")

    def _is_active(self, object):
        return bool(getattr(object, self.active_trait, False))

    def get_cell_color(self, object):
        if self._is_active(object):
            return ACTIVE_ROW_BACKGROUND

        return super().get_cell_color(object)

    def get_text_color(self, object):
        if self._is_active(object):
            return WHITE

        return super().get_text_color(object)


class ActiveRowObjectColumn(ActiveRowColumnMixin, ObjectColumn):
    """ObjectColumn with the active-row highlight."""


class ActiveRowCheckboxColumn(ActiveRowColumnMixin, CustomCheckboxColumn):
    """Glyph checkbox column with the active-row highlight (the stock
    CheckboxColumn renderer paints its own background, so it cannot)."""

    def traits_init(self):
        super().traits_init()
        # The glyph toggles in on_click; an editable column would also open
        # TraitsUI's own checkbox editor over the cell on the same click.
        self.editable = False


class EditBlankingColumn(ObjectColumn):
    """ObjectColumn whose in-cell editor *replaces* rather than overlaps the
    static text.

    TraitsUI paints a cell's static read-mode text even while its editor widget
    is open, so a spin box / dropdown renders on top of the stale value. This
    base blanks the edited row's static text for the duration of the edit. The
    edited row is tracked by object identity, so no per-row 'key' trait is
    needed.

    Subclasses implement ``make_cell_editor(object)`` to supply the editor —
    typically built via ``self._editor_with_reset(FactoryClass, **kwargs)`` so
    the static text reappears when the editor is disposed.
    """

    #: id() of the row whose cell is currently open for editing (0 == none).
    _editing_id = Int(0)

    def traits_init(self):
        self.format_func = self._blank_if_editing

    def _blank_if_editing(self, value, object):
        return "" if id(object) == self._editing_id else value

    def get_value(self, object):
        # ObjectColumn.get_value passes only the value to format_func; our
        # formatter needs the object too (to know which row is being edited).
        if self.format_func is not None:
            return self.format_func(self.get_raw_value(object), object)
        return self.get_raw_value(object)

    def get_editor(self, object):
        self._editing_id = id(object)
        return self.make_cell_editor(object)

    def make_cell_editor(self, object):
        """Return the in-cell editor for ``object``. Subclass hook."""
        raise NotImplementedError

    def _editor_with_reset(self, editor_factory_cls, **kwargs):
        """Instantiate ``editor_factory_cls(**kwargs)``, clearing the 'editing'
        marker when the editor is disposed so the row's static text returns.
        (TraitsUI editor factories are GC'd when the edit ends; a per-instance
        ``__del__`` isn't possible, so subclass the factory here.)"""
        column = self

        class _ResettingEditor(editor_factory_cls):
            def __del__(self):
                column._editing_id = 0

        return _ResettingEditor(**kwargs)


class RangeColumn(EditBlankingColumn):
    """Range trait rendered as an in-cell spin box, with the row's static value
    blanked while editing so it doesn't show through the spin box (see
    :class:`EditBlankingColumn`)."""

    def make_cell_editor(self, object):
        # The trait's default editor carries the resolved low/high/mode.
        base = ObjectColumn.get_editor(self, object)
        return self._editor_with_reset(
            RangeEditor, low=base.low, high=base.high, mode=base.mode
        )


class EnumSelectColumn(EditBlankingColumn):
    """Edit-in-cell column whose editor is a dropdown (EnumEditor) of choices
    taken per-row from a ``List(Str)`` trait named by ``values_name``. The
    static text is blanked while the dropdown is open (see
    :class:`EditBlankingColumn`).

        EnumSelectColumn(name="version", values_name="available_versions")
    """

    #: Name of the row's List(Str) trait supplying the dropdown choices.
    values_name = Str()

    def make_cell_editor(self, object):
        return self._editor_with_reset(EnumEditor, name=self.values_name)

    def _blank_if_editing(self, value, object):
        return "" if id(object) == self._editing_id else f"{value} ⌄"


## --------------------------------------------------------
# Range editing spinner box with custom increments
## --------------------------------------------------------


class _SteppedSpinEditor(QtEditor):
    """The actual Qt implementation of the spin box."""

    def init(self, parent):
        """Initializes the editor by creating the underlying toolkit widget."""
        # Use QDoubleSpinBox for floats. (Use QSpinBox for ints).
        self.control = QtWidgets.QSpinBox()

        # Configure range bounds from the factory
        self.control.setMinimum(self.factory.low)
        self.control.setMaximum(self.factory.high)

        if self.factory.suffix:
            self.control.setSuffix(self.factory.suffix)

        self.control.setSingleStep(self.factory.step)

        # Connect the Qt signal to update the Trait value
        self.control.valueChanged.connect(self.update_object)
        self.set_tooltip()

    def update_object(self, value):
        """Handles the user changing the value in the GUI."""
        self.value = value

    def update_editor(self):
        """Updates the GUI when the Trait changes externally."""
        if self.control is not None:
            # Block signals temporarily to prevent an infinite update loop
            self.control.blockSignals(True)
            self.control.setValue(self.value)
            self.control.blockSignals(False)


class SteppedSpinEditor(BasicEditorFactory):
    """The factory class passed into the Item's editor parameter."""

    klass = Property

    # Expose custom parameters to the TraitsUI Item
    step = Int(1)
    suffix = Str("")
    low = Int(-1000000)  # Default arbitrary low bound
    high = Int(1000000)  # Default arbitrary high bound

    def _get_klass(self):
        return _SteppedSpinEditor


class RangeWithSteppedSpinViewHint(Range):
    def create_editor(self):
        """Returns the default UI editor for the trait."""
        return SteppedSpinEditor(
            low=self._low,
            high=self._high,
            step=self._metadata.get("step", 1),
            suffix=self._metadata.get("suffix", ""),
        )


## --------------------------------------------------------
# Range-editing slider that moves in fixed increments
## --------------------------------------------------------


def _slider_style(filled_side):
    """A horizontal slider stylesheet with the accent fill on one side of
    the handle: ``"sub"`` (left of it) or ``"add"`` (right of it)."""
    empty_side = "add" if filled_side == "sub" else "sub"

    return f"""
        QSlider::groove:horizontal {{
            height: 4px; border-radius: 2px; background: palette(midlight);
        }}
        QSlider::{filled_side}-page:horizontal {{
            border-radius: 2px; background: palette(highlight);
        }}
        QSlider::{empty_side}-page:horizontal {{
            border-radius: 2px; background: palette(midlight);
        }}
        QSlider::handle:horizontal {{
            width: 14px; margin: -5px 0; border-radius: 7px;
            background: palette(highlight); border: 2px solid palette(base);
        }}
    """


#: The narrowest a slider track can go and still show a distinct handle
#: (the 14px handle from _slider_style plus a little travel either side) —
#: below this the fill and the handle are indistinguishable, which looks
#: like a solid bar rather than a slider.
_SLIDER_TRACK_MIN_WIDTH = 28


class _SteppedSliderEditor(QtEditor):
    """A horizontal slider whose handle snaps to fixed increments (the
    slider works in integer notches of ``step``), with a value readout.
    ``inverted`` grows the value leftward with the readout on the left, so
    two of them can meet in the middle and grow away from each other.

    The value mapping is what inverts, and the fill follows the value: it
    lies between the handle and the low end, so an inverted slider fills to
    the right of its handle. Native styles (Windows included) ignore
    ``invertedAppearance`` for the fill, so both fills are drawn by a
    stylesheet and the pair matches.

    ``span_name`` takes the slider's top end from a trait, and ``high_name``
    a lower bound the handle may not pass: past it the handle snaps back.
    Two sliders sharing a budget (the lanes of a width cap) keep one scale
    this way, rather than each shrinking as the other grows.

    In a table cell the editor is forced to the cell's exact rect
    (TableDelegate.updateEditorGeometry), which can be narrower than the
    slider and its readout need — Qt then clamps that geometry to the
    control's minimum size instead of shrinking below it, so the readout
    keeps a floor wide enough for the largest value it will ever show and
    the slider keeps a floor wide enough for a visible handle; the editor
    overlaps the next cell rather than collapsing into an unreadable
    sliver or a value-less filled bar."""

    #: The slider's top end, synced from ``factory.span_name``.
    span = Any()
    #: The largest value the handle may take, synced from ``factory.high_name``.
    high = Any()

    def init(self, parent):
        self.control = QtWidgets.QWidget()
        layout = QBoxLayout(QBoxLayout.Direction.LeftToRight, self.control)
        layout.setContentsMargins(0, 0, 0, 0)
        self._slider = QtWidgets.QSlider(Qt.Orientation.Horizontal)
        self._slider.setMinimum(0)
        self._slider.setMaximum(
            round((self.factory.high - self.factory.low) / self.factory.step)
        )
        self._slider.setPageStep(1)
        self._slider.setStyleSheet(
            _slider_style(filled_side="add" if self.factory.inverted else "sub")
        )
        self._slider.setMinimumWidth(_SLIDER_TRACK_MIN_WIDTH)

        self._readout = QLabel()
        # Widest string the readout will ever show (the trait's own upper
        # bound, never clamped past it) plus a little padding, so the label
        # never gets squeezed to nothing when the slider does.
        widest_text = self.factory.format % self.factory.high
        self._readout.setMinimumWidth(
            QFontMetrics(self._readout.font()).horizontalAdvance(widest_text) + 4
        )

        widgets = [self._slider, self._readout]

        for widget in reversed(widgets) if self.factory.inverted else widgets:
            layout.addWidget(widget)

        # The slider gives way first when the cell is narrow; the readout
        # keeps its floor so the value stays legible.
        layout.setStretch(layout.indexOf(self._slider), 1)
        layout.setStretch(layout.indexOf(self._readout), 0)
        self.control.setMinimumWidth(
            _SLIDER_TRACK_MIN_WIDTH + layout.spacing() + self._readout.minimumWidth()
        )

        self._slider.valueChanged.connect(self.update_object)
        # A label-less UItem's tooltip= reaches only the editor; apply it.
        self.set_tooltip()

        if self.factory.span_name:
            self.sync_value(self.factory.span_name, "span", "from")

        if self.factory.high_name:
            self.sync_value(self.factory.high_name, "high", "from")

    @observe("span")
    def _span_updated(self, event):
        if self.control is None or event.new is None:
            return

        # A lower maximum clamps the handle and emits valueChanged, which
        # would write the clamped value back; the bound only limits where
        # the handle can go, never the value.
        self._slider.blockSignals(True)
        self._slider.setMaximum(
            round((event.new - self.factory.low) / self.factory.step)
        )
        self._slider.blockSignals(False)

        self.update_editor()

    def _notches(self, position):
        """Slider position <-> value notches; the same map both ways, and
        mirrored for an inverted slider."""
        return self._slider.maximum() - position if self.factory.inverted else position

    def update_object(self, position):
        """Handles the user moving the slider handle."""
        # Round away float artifacts (0.1 * 3 -> 0.30000000000000004).
        value = round(
            self.factory.low + self._notches(position) * self.factory.step, 10
        )

        if self.high is not None and value > self.high:
            value = self.high
            self.update_editor_handle(value)

        self.value = int(value) if self.factory.integer else value
        # TraitsUI skips update_editor for editor-caused changes (the
        # `updating` guard), so refresh the readout here.
        self._readout.setText(self.factory.format % self.value)

    def update_editor_handle(self, value):
        """Put the handle on ``value`` without echoing back to the trait."""
        self._slider.blockSignals(True)
        self._slider.setValue(
            self._notches(round((value - self.factory.low) / self.factory.step))
        )
        self._slider.blockSignals(False)

    def update_editor(self):
        """Updates the GUI when the Trait changes externally."""
        if self.control is not None:
            self.update_editor_handle(self.value)
            self._readout.setText(self.factory.format % self.value)


class SteppedSliderEditor(BasicEditorFactory):
    """The factory class passed into the Item's editor parameter."""

    klass = Property

    low = Float(0.0)
    high = Float(1.0)
    step = Float(0.1)
    #: printf-style format of the value readout next to the slider.
    format = Str("%.1f")
    #: The value grows leftward, readout on the left.
    inverted = Bool(False)
    #: Write an int to the trait (for an integer Range).
    integer = Bool(False)
    #: Extended name of the trait giving the slider's top end.
    span_name = Str()
    #: Extended name of the trait giving the largest value the handle may take.
    high_name = Str()

    def _get_klass(self):
        return _SteppedSliderEditor


class RangeWithViewHints(Range):
    def create_editor(self):
        """Returns the default UI editor for the trait."""
        # fixme: Needs to support a dynamic range editor.

        auto_set = self.auto_set
        if auto_set is None:
            auto_set = True

        from traitsui.api import RangeEditor

        return RangeEditor(
            self,
            mode=self.mode or "auto",
            cols=self.cols or 3,
            auto_set=auto_set,
            enter_set=self.enter_set or False,
            low_label=self.low or "",
            high_label=self.high or "",
            low_name=self._low_name,
            high_name=self._high_name,
            format_str="%.2f",
            is_float=True,
        )


class _DoubleSpinBoxEditor(QtEditor):
    def init(self, parent):
        """This method builds the native Qt widget."""
        self.control = QDoubleSpinBox()
        self.control.setMinimum(self.factory.low)
        self.control.setMaximum(self.factory.high)
        self.control.setDecimals(self.factory.decimals)
        self.control.setSingleStep(self.factory.step)

        # When the user clicks the arrows, update the Trait
        self.control.valueChanged.connect(self.update_object)
        self.set_tooltip()

    def update_object(self, value):
        """Sync UI changes back to the Python model."""
        self.value = value

    def update_editor(self):
        """Sync Python model changes back to the UI."""
        self.control.setValue(self.value)


class DoubleSpinBoxEditor(BasicEditorFactory):
    # Link the factory to the Editor class we just made
    klass = _DoubleSpinBoxEditor

    # Define the arguments we can pass to the editor in the View
    low = Float(0.0)
    high = Float(100.0)
    decimals = Int(1)
    step = Float(0.1)  # How much it increments when arrows are clicked


class _KeySequenceEditor(QtEditor):
    """A QKeySequenceEdit recording one key chord into a ``Str`` trait as
    Qt's portable text ("Ctrl+Shift+1"); an empty string means none."""

    def init(self, parent):
        self.control = QKeySequenceEdit()
        self.control.setMaximumSequenceLength(1)
        self.control.setClearButtonEnabled(True)

        self.control.keySequenceChanged.connect(self.update_object)
        self.set_tooltip()

    def update_object(self, sequence):
        """Sync the recorded chord back to the trait."""
        self.value = sequence.toString()

    def update_editor(self):
        """Show the trait's key sequence."""
        self.control.setKeySequence(QKeySequence(self.value))


class KeySequenceEditor(BasicEditorFactory):
    """Edit a ``Str`` trait holding a key sequence by pressing the keys."""

    klass = _KeySequenceEditor


class _SentinelDoubleSpinBox(QDoubleSpinBox):
    """QDoubleSpinBox whose minimum is a sentinel value displayed as text
    (Qt's specialValueText mechanism — applies exactly at the minimum).
    Stepping snaps between the sentinel and the real range instead of
    passing through the values in between, and any typed value below the
    real range lands on the sentinel."""

    def __init__(self, sentinel_value, real_low, parent=None):
        super().__init__(parent)
        self._sentinel_value = sentinel_value
        self._real_low = real_low

    def stepBy(self, steps):
        if steps < 0 and self.value() <= self._real_low:
            self.setValue(self._sentinel_value)
        elif steps > 0 and self.value() < self._real_low:
            self.setValue(self._real_low)
        else:
            super().stepBy(steps)
            if super().value() < self._real_low:
                # A multi-notch step (fast wheel scroll, PageDown)
                # crossed below the real range — clamp to its floor;
                # the sentinel is only reached deliberately from there.
                self.setValue(self._real_low)

    def value(self):
        raw = super().value()
        return self._sentinel_value if raw < self._real_low else raw

    def valueFromText(self, text):
        """Qt calls this to interpret typed text: any typed value below
        the real range (e.g. -0.2) means the sentinel, so the widget
        snaps to the sentinel display instead of showing the negative."""
        value = super().valueFromText(text)
        return self._sentinel_value if value < self._real_low else value


class _DictFloatTableEditor(QtEditor):
    """Two-column table over a Dict(Str, Float) trait: read-only keys in
    the first column, a float spinbox per value in the second. Keys come
    from the dict itself; the editor only changes values. When the
    factory names a ``key_labels_name`` trait on the edited object, keys
    are displayed through that {key: label} map (read on each rebuild)
    while the dict stays keyed by the stable raw key."""

    def init(self, parent):
        self.control = QtWidgets.QTableWidget()
        self.control.setColumnCount(2)
        self.control.setHorizontalHeaderLabels(
            [self.factory.key_label, self.factory.value_label]
        )
        self.control.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.Stretch
        )
        self.control.verticalHeader().setVisible(False)
        self._updating_object = False
        self.set_tooltip()
        # No update_editor() call here — TraitsUI invokes it right after
        # init. A manual extra pass left the replaced cell spinboxes
        # orphaned (undeleted, stacked over the first cell).

    def update_object(self, key, spinbox_value):
        """Sync one spinbox change back to the dict trait (re-assigned
        whole so trait observers and preference persistence fire)."""
        new_value = float(spinbox_value)
        if self.factory.allow_infinity and new_value < self.factory.low:
            # valueChanged delivers the RAW spinbox value; anything in
            # the gap between the sentinel and the real range (typed
            # negatives, transient step values) means the sentinel.
            new_value = self.factory.infinity_value
        updated = dict(self.value or {})
        updated[key] = new_value
        self._updating_object = True
        try:
            self.value = updated
        finally:
            self._updating_object = False

    def update_editor(self):
        """Rebuild the table from the dict trait."""
        if self._updating_object:
            return  # echo of our own update_object write — widgets are current
        entries = dict(self.value or {})
        key_labels = (
            getattr(self.object, self.factory.key_labels_name, {})
            if self.factory.key_labels_name
            else {}
        )
        self.control.clearContents()  # drops stale items AND cell widgets
        self.control.setRowCount(len(entries))
        for row, (key, value) in enumerate(entries.items()):
            key_item = QtWidgets.QTableWidgetItem(str(key_labels.get(key, key)))
            key_item.setFlags(Qt.ItemIsEnabled)  # visible, not editable
            self.control.setItem(row, 0, key_item)

            if self.factory.allow_infinity:
                spinbox = _SentinelDoubleSpinBox(
                    sentinel_value=self.factory.infinity_value,
                    real_low=self.factory.low,
                )
                spinbox.setMinimum(self.factory.infinity_value)
                spinbox.setSpecialValueText(self.factory.infinity_text)
            else:
                spinbox = QDoubleSpinBox()
                spinbox.setMinimum(self.factory.low)
            spinbox.setMaximum(
                self.factory.high
                if math.isfinite(self.factory.high)
                else DOUBLE_SPINBOX_UNBOUNDED_MAX
            )
            spinbox.setDecimals(self.factory.decimals)
            spinbox.setSingleStep(self.factory.step)
            spinbox.setValue(float(value))
            spinbox.valueChanged.connect(
                lambda new_value, k=key: self.update_object(k, new_value)
            )
            self.control.setCellWidget(row, 1, spinbox)
        # Size the table to its rows — no dead scroll area below the last
        # entry when embedded in a preferences pane.
        rows_height = sum(
            self.control.rowHeight(r) for r in range(self.control.rowCount())
        )
        self.control.setFixedHeight(
            self.control.horizontalHeader().height()
            + rows_height
            + 2 * self.control.frameWidth()
        )


class DictFloatTableEditor(BasicEditorFactory):
    """Editor factory for Dict(Str, Float) traits — declare directly in
    a View: Item("my_dict", editor=DictFloatTableEditor(...))."""

    klass = _DictFloatTableEditor

    key_label = Str("Key")
    value_label = Str("Value")
    #: Optional name of a Dict(Str, Str) trait on the edited object
    #: mapping dict keys -> display labels for the key column (same
    #: name-a-companion-trait idiom as RangeEditor's low_name/high_name).
    #: Keys missing from the map display as themselves.
    key_labels_name = Str()
    low = Float(0.0)
    high = Float(100.0)
    decimals = Int(1)
    step = Float(0.5)
    #: When True, the spinbox accepts one extra position below ``low`` —
    #: the finite ``infinity_value`` sentinel, rendered as
    #: ``infinity_text`` (float("inf") itself can't be stored: apptools
    #: preference round-trips go through literal_eval). Spinning down
    #: from ``low`` snaps onto the sentinel; consumers translate it to
    #: an unbounded wait.
    allow_infinity = Bool(False)
    infinity_value = Float(-1.0)
    infinity_text = Str("∞")


class _RowLabelHeaderResizer(QObject):
    """Event filter that lets the user drag the right edge of a QTableView's
    vertical (row-number) header to change its width.

    Qt only supports dragging section *heights* on a vertical header — its
    width comes from a style hint the user can't adjust. This turns the strip
    along the header's right edge into a horizontal drag grip."""

    def __init__(self, vertical_header):
        super().__init__(vertical_header)
        self._vertical_header = vertical_header
        self._dragging = False

    def _in_grip_zone(self, event):
        distance_to_right_edge = self._vertical_header.width() - event.position().x()
        return 0 <= distance_to_right_edge <= TABLE_ROW_HEADER_RESIZE_GRIP_PX

    def eventFilter(self, watched, event):
        event_type = event.type()

        if (
            event_type == QEvent.Type.MouseButtonPress
            and event.button() == Qt.LeftButton
            and self._in_grip_zone(event)
        ):
            self._dragging = True
            return True

        if event_type == QEvent.Type.MouseMove:
            if self._dragging:
                self._vertical_header.setFixedWidth(
                    max(TABLE_ROW_HEADER_MINIMUM_WIDTH_PX, round(event.position().x()))
                )
                return True
            if self._in_grip_zone(event):
                watched.setCursor(QCursor(Qt.SplitHCursor))
            else:
                watched.unsetCursor()
            return False

        if event_type == QEvent.Type.MouseButtonRelease and self._dragging:
            self._dragging = False
            return True

        if event_type == QEvent.Type.Leave:
            watched.unsetCursor()

        return False


def make_table_row_header_resizable(table_view):
    """Let the user drag the right edge of ``table_view``'s row-number header
    to set its width, like an interactive column."""
    vertical_header = table_view.verticalHeader()
    # Parented to the header, so the filter lives exactly as long as it does
    resizer = _RowLabelHeaderResizer(vertical_header)
    vertical_header.viewport().installEventFilter(resizer)
    # Hover move events are needed for the grip-zone cursor feedback
    vertical_header.viewport().setMouseTracking(True)


def fit_table_editor_height_to_rows(editor):
    """Fix a TableEditor's table to exactly its header plus its rows, and
    keep the editor from growing past that — a short table then leaves no
    blank band below its last row. Refits whenever rows come or go."""
    table_view = editor.table_view
    model = table_view.model()

    def fit():
        header_height = table_view.horizontalHeader().sizeHint().height()
        rows_height = table_view.verticalHeader().length()

        table_view.setFixedHeight(
            header_height + rows_height + 2 * table_view.frameWidth()
        )

    for signal in (
        model.modelReset,
        model.rowsInserted,
        model.rowsRemoved,
        model.layoutChanged,
    ):
        signal.connect(fit)

    policy = editor.control.sizePolicy()
    policy.setVerticalPolicy(QSizePolicy.Policy.Maximum)
    editor.control.setSizePolicy(policy)

    fit()


#: Floor for a `resize_mode="stretch"` slider column (see slider_column in
#: capture_pane_view.py): wide enough for the compact in-cell editor
#: (_SLIDER_TRACK_MIN_WIDTH plus a "999.9"-sized readout) so a narrow pane
#: never squeezes it into an unreadable sliver — in edit mode or out of it.
STRETCH_SLIDER_COLUMN_MIN_WIDTH = 90


def ensure_min_column_width(editor, width):
    """Floor every column of a TableEditor at ``width`` px. QHeaderView has
    no per-column minimum, so this raises the header's shared floor instead
    — harmless for the table's other, already content-sized columns, which
    keep their own computed width whenever it is already above the floor."""
    editor.table_view.horizontalHeader().setMinimumSectionSize(width)


def table_cells_text(cells):
    """Tab-separated text of ``cells``, (row, column, text) each: a line
    per row, each row's cells in column order — the layout spreadsheets
    copy and paste."""
    rows = {}

    for row, _column, text in sorted(cells):
        rows.setdefault(row, []).append(text)

    return "\n".join("\t".join(texts) for texts in rows.values())


def parse_table_text(text):
    """Split tab-separated clipboard text into rows of cell texts; the
    newline a spreadsheet ends a copied block with adds no empty row."""
    return [line.split("\t") for line in text.splitlines()]


def _paste_table_cell(editor, index, text):
    """Write pasted ``text`` into the TableEditor cell at the view
    ``index`` when that cell is editable.

    TraitsUI's TableModel has no setData — its delegates edit through
    the columns — so this sets the value through the column as well,
    which hands it to the trait raw: text bound for a float cell is
    converted first, a blank one to NaN (shown blank, as copied)."""
    if not index.isValid() or not index.flags() & Qt.ItemIsEditable:
        return

    source_index = editor.model.mapToSource(index)
    obj = editor.items()[source_index.row()]
    column = editor.columns[source_index.column()]

    try:
        if isinstance(column.get_raw_value(obj), float):
            column.set_value(obj, float(text) if text.strip() else math.nan)
        else:
            column.set_value(obj, text)

    except (ValueError, TraitError) as error:
        logger.warning(f"Skipped pasting {text!r} into {column.get_label()}: {error}")


class _TableClipboardFilter(QObject):
    """Event filter giving a TraitsUI TableEditor's view spreadsheet-style
    Ctrl+C / Ctrl+V of a block of cells.

    A filter rather than QShortcuts: it claims the keys' ShortcutOverride,
    so no application-wide Copy / Paste shortcut beats it, and it sees the
    KeyPress before QAbstractItemView's own Copy, which copies only the
    current cell."""

    def __init__(self, editor):
        super().__init__(editor.table_view)
        self._editor = editor
        self._table_view = editor.table_view

    def eventFilter(self, watched, event):
        event_type = event.type()

        if event_type not in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            return False

        # An open cell editor keeps its own line-edit copy / paste.
        if self._table_view.state() == QtWidgets.QAbstractItemView.State.EditingState:
            return False

        if event.matches(QKeySequence.StandardKey.Copy):
            action = self.copy
        elif event.matches(QKeySequence.StandardKey.Paste):
            action = self.paste
        else:
            return False

        # Accepting the override delivers the key to the view as a
        # KeyPress instead of to a shortcut elsewhere.
        if event_type == QEvent.Type.ShortcutOverride:
            event.accept()
        else:
            action()

        return True

    def copy(self):
        """Put the selected cells' displayed text on the clipboard as
        tab-separated rows."""
        indexes = self._table_view.selectionModel().selectedIndexes()

        if not indexes:
            return

        cells = [
            (index.row(), index.column(), index.data(Qt.DisplayRole) or "")
            for index in indexes
        ]

        QtWidgets.QApplication.clipboard().setText(table_cells_text(cells))

    def paste(self):
        """Write the clipboard's rows into the table from the top-left
        selected cell, the current cell when none is selected."""
        rows = parse_table_text(QtWidgets.QApplication.clipboard().text())
        indexes = self._table_view.selectionModel().selectedIndexes()
        anchor = (
            min(indexes, key=lambda index: (index.row(), index.column()))
            if indexes
            else self._table_view.currentIndex()
        )

        if not rows or not anchor.isValid():
            return

        view_model = self._table_view.model()

        for row_offset, texts in enumerate(rows):
            for column_offset, text in enumerate(texts):
                index = view_model.index(
                    anchor.row() + row_offset, anchor.column() + column_offset
                )

                _paste_table_cell(self._editor, index, text)


def install_table_clipboard(editor):
    """Give a TraitsUI TableEditor spreadsheet-style Ctrl+C / Ctrl+V of a
    block of cells, which TraitsUI's tables lack — so, say, a column of
    expected values can be copied out to a spreadsheet and pasted back.

    Copy puts the selected cells' displayed text on the clipboard as
    tab-separated rows. Paste writes the clipboard's rows into the
    table from the top-left selected cell (the current cell when none
    is selected), skipping cells past the table's edge and read-only
    ones. Neither runs while a cell editor is open. Returns the event
    filter installed on the editor's view, for the caller to keep a
    reference to."""
    clipboard_filter = _TableClipboardFilter(editor)
    editor.table_view.installEventFilter(clipboard_filter)

    return clipboard_filter


class SafeCancelTableHandler(Handler):
    """
    In tables, we want the cancel event not to close the view. Instead it
    should deselect all elements.
    """

    escape_shortcut = Any()

    def init(self, info: UIInfo):
        """Runs once when the UI is generated."""

        # 1. Create a shortcut that intercepts the Escape key
        self.escape_shortcut = QShortcut(QKeySequence.Cancel, info.ui.control)

        # 2. Ensure it captures the key even if the user is clicked inside the table
        self.escape_shortcut.setContext(Qt.WidgetWithChildrenShortcut)

        # 3. Route it to a custom method instead of closing the window
        self.escape_shortcut.activated.connect(lambda: self.handle_escape(info))

        return True

    def handle_escape(self, info: UIInfo):
        """Swallows the Escape key press so the table doesn't hide."""
        pass


class SafeCancelTableController(Controller):
    """
    In tables, we want the cancel event not to close the view. Instead it
    should deselect all elements.
    """

    escape_shortcut = Any()

    def init(self, info: UIInfo):
        """Runs once when the UI is generated."""

        # 1. Create a shortcut that intercepts the Escape key
        self.escape_shortcut = QShortcut(QKeySequence.Cancel, info.ui.control)

        # 2. Ensure it captures the key even if the user is clicked inside the table
        self.escape_shortcut.setContext(Qt.WidgetWithChildrenShortcut)

        # 3. Route it to a custom method instead of closing the window
        self.escape_shortcut.activated.connect(lambda: self.handle_escape(info))

        super().init(info)

        return True

    def handle_escape(self, info: UIInfo):
        """Swallows the Escape key press so the table doesn't hide."""
        pass


class StatusIconEditor(QtEditor):
    """Custom TraitsUI editor that displays an icon with colored background.

    The editor value is bound to `icon_path` (str path to the image).
    It also observes `icon_color` on the model to update the background color.

    With the factory's ``fire`` option set, the icon is clickable
    (pointing-hand cursor) and a click sets the named Event/Bool trait
    on the model — the ``GlyphActionColumn(fire=...)`` pattern.
    """

    def init(self, parent):
        if self.factory.fire:
            self.control = _ClickablePixmapLabel()
            self.control.setCursor(QCursor(Qt.CursorShape.PointingHandCursor))
            self.control.clicked.connect(self._on_icon_clicked)
        else:
            self.control = _ScalingPixmapLabel()

        self.set_tooltip()

        # Load initial image
        self._load_pixmap(self.value)

        # Observe icon_color on the model for background color updates
        self.object.observe(self._on_icon_color_changed, "icon_color")
        self._apply_background_color(self.object.icon_color)

        self.control.setMinimumSize(self.factory.min_size, self.factory.min_size)
        if self.factory.fixed_size:
            # The label's Ignored vertical policy expects a sibling
            # (the DropBot pane's data grid) to drive its height; where
            # no sibling does — the portable pane's single column — the
            # row collapses and the image paints over the widgets
            # below. Pin it instead.
            self.control.setSizePolicy(
                QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
            )
            self.control.setFixedSize(self.factory.min_size, self.factory.min_size)

    def _on_icon_clicked(self):
        setattr(self.object, self.factory.fire, True)

    def _load_pixmap(self, path):
        pixmap = QPixmap(path)
        if pixmap.isNull():
            logger.error(f"Failed to load image: {path}")
        self.control.set_source_pixmap(pixmap)

    def _apply_background_color(self, color):
        self.control.setStyleSheet(
            f"background-color: {color}; border-radius: {self.factory.border_radius}px;"
        )

    def _on_icon_color_changed(self, event):
        self._apply_background_color(event.new)

    def update_editor(self):
        """Called when icon_path trait changes."""
        self._load_pixmap(self.value)

    def dispose(self):
        self.object.observe(self._on_icon_color_changed, "icon_color", remove=True)
        super().dispose()


class StatusIconEditorFactory(BasicEditorFactory):
    klass = StatusIconEditor

    border_radius = Int(4)
    #: Name of an Event/Bool trait on the model set True when the icon
    #: is clicked; empty (the default) leaves the icon inert.
    fire = Str()
    min_size = Int(120)
    #: Pin the icon to exactly min_size x min_size instead of letting
    #: a layout sibling drive its height — for single-column layouts
    #: where nothing else sets the row height.
    fixed_size = Bool(False)


class _HtmlLabelEditor(QtEditor):
    """Read-only editor that renders a Str trait as rich text in a QLabel.

    The trait's value is HTML-escaped and substituted into the factory's
    ``template`` (an HTML snippet with a single ``{}`` placeholder), so the view
    controls colour/weight/style/size via inline CSS without a web engine."""

    #: The tooltip synced from the factory's ``tooltip_name``, if any.
    named_tooltip = Str()

    def init(self, parent):
        self.control = QLabel()
        self.control.setTextFormat(Qt.TextFormat.RichText)
        self.control.setWordWrap(self.factory.word_wrap)
        self.control.setTextInteractionFlags(Qt.TextInteractionFlag.NoTextInteraction)

        # A single line centres on its row's widgets (a dropdown beside it);
        # wrapped text reads from the top.
        vertical_alignment = (
            Qt.AlignmentFlag.AlignTop
            if self.factory.word_wrap
            else Qt.AlignmentFlag.AlignVCenter
        )
        self.control.setAlignment(Qt.AlignmentFlag.AlignLeft | vertical_alignment)

        if self.factory.word_wrap:
            # A word-wrapped QLabel needs the layout to honour heightForWidth, or
            # it gets one line's height and clips the rest. Ask for that and let
            # it grow vertically to fit.
            policy = self.control.sizePolicy()
            policy.setHeightForWidth(True)
            policy.setVerticalPolicy(QSizePolicy.Policy.Minimum)
            self.control.setSizePolicy(policy)

        if self.factory.tooltip_name:
            self.sync_value(self.factory.tooltip_name, "named_tooltip", "from")
        else:
            self.set_tooltip()

        self.update_editor()

    def update_editor(self):
        if self.control is not None:
            value = "" if self.value is None else str(self.value)
            self.control.setText(self.factory.template.format(html.escape(value)))

    @observe("named_tooltip")
    def _named_tooltip_updated(self, event):
        if self.control is None:
            return

        self.control.setToolTip(event.new)


class HtmlLabelEditor(BasicEditorFactory):
    """Factory for a read-only HTML/rich-text label bound to a Str trait::

        UItem("source", editor=HtmlLabelEditor(
            template='<span style="color:#888; font-style:italic;">Source: {}</span>'))

    ``{}`` is replaced by the escaped trait value. Inline CSS in ``template`` has
    no braces, so ``str.format`` is safe.
    """

    klass = _HtmlLabelEditor

    #: HTML wrapper; ``{}`` is the (escaped) trait value.
    template = Str("{}")
    word_wrap = Bool(True)

    #: Extended name of a context Str trait shown, live, as the tooltip.
    tooltip_name = Str()


class Toggle(QCheckBox):
    """An iOS-style sliding switch drawn as a QCheckBox (a sliding handle on a
    rounded bar). The static, non-animated base; :class:`AnimatedToggle` adds the
    slide + pulse animation. Adapted from the classic qtpy toggle recipe, ported
    to ``pyface.qt``.
    """

    def __init__(
        self,
        parent=None,
        bar_color=Qt.gray,
        checked_color=PRIMARY_COLOR,
        handle_color=Qt.white,
    ):
        super().__init__(parent)

        # Pens/brushes are created per-instance (not at class scope): a QPen
        # built at import time, before any QApplication exists, can segfault.
        self._transparent_pen = QPen(Qt.transparent)
        self._light_grey_pen = QPen(Qt.lightGray)

        # Brushes for the bar + handle in each state; the checked bar is a
        # lightened tint of the handle's checked colour. Every colour is wrapped
        # in QColor() so callers can pass a hex string, a Qt.GlobalColor, or a
        # QColor interchangeably (QBrush won't accept a raw hex string).
        self._bar_brush = QBrush(QColor(bar_color))
        self._bar_checked_brush = QBrush(QColor(checked_color).lighter())
        self._handle_brush = QBrush(QColor(handle_color))
        self._handle_checked_brush = QBrush(QColor(checked_color))

        self.setContentsMargins(8, 0, 8, 0)
        self._handle_position = 0

        self.stateChanged.connect(self.handle_state_change)

    def sizeHint(self):
        return QSize(58, 45)

    def hitButton(self, pos: QPoint):
        return self.contentsRect().contains(pos)

    def paintEvent(self, e: QPaintEvent):
        cont_rect = self.contentsRect()
        handle_radius = round(0.2 * cont_rect.height())

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(self._transparent_pen)

        bar_rect = QRectF(
            0, 0, cont_rect.width() - handle_radius, 0.40 * cont_rect.height()
        )
        bar_rect.moveCenter(cont_rect.center())
        rounding = bar_rect.height() / 2

        # The handle slides along this line as _handle_position goes 0 -> 1.
        trail_length = cont_rect.width() - 2 * handle_radius
        x_pos = cont_rect.x() + handle_radius + trail_length * self._handle_position

        if self.isChecked():
            p.setBrush(self._bar_checked_brush)
            p.drawRoundedRect(bar_rect, rounding, rounding)
            p.setBrush(self._handle_checked_brush)
        else:
            p.setBrush(self._bar_brush)
            p.drawRoundedRect(bar_rect, rounding, rounding)
            p.setPen(self._light_grey_pen)
            p.setBrush(self._handle_brush)

        p.drawEllipse(
            QPointF(x_pos, bar_rect.center().y()), handle_radius, handle_radius
        )
        p.end()

    @Slot(int)
    def handle_state_change(self, value):
        self._handle_position = 1 if value else 0

    def _get_handle_position(self):
        return self._handle_position

    def _set_handle_position(self, pos):
        """Animated property: assignment must repaint (the animation drives this
        rather than stateChanged)."""
        self._handle_position = pos
        self.update()

    # Functional Property form (getter, setter) — works across PyQt/PySide
    # bindings, unlike the @prop.setter decorator which pyface.qt's Property
    # doesn't support.
    handle_position = QtProperty(float, _get_handle_position, _set_handle_position)

    def _get_pulse_radius(self):
        return self._pulse_radius

    def _set_pulse_radius(self, pos):
        self._pulse_radius = pos
        self.update()

    pulse_radius = QtProperty(float, _get_pulse_radius, _set_pulse_radius)


class AnimatedToggle(Toggle):
    """:class:`Toggle` with the handle sliding between states and a brief pulse
    halo on switch."""

    def __init__(
        self,
        *args,
        pulse_unchecked_color="#44999999",
        pulse_checked_color="#4400B0EE",
        **kwargs,
    ):
        self._pulse_radius = 0
        super().__init__(*args, **kwargs)

        self.animation = QPropertyAnimation(self, b"handle_position", self)
        self.animation.setEasingCurve(QEasingCurve.InOutCubic)
        self.animation.setDuration(200)

        self.pulse_anim = QPropertyAnimation(self, b"pulse_radius", self)
        self.pulse_anim.setDuration(350)
        self.pulse_anim.setStartValue(10)
        self.pulse_anim.setEndValue(20)

        self.animations_group = QSequentialAnimationGroup()
        self.animations_group.addAnimation(self.animation)
        self.animations_group.addAnimation(self.pulse_anim)

        self._pulse_unchecked_animation = QBrush(QColor(pulse_unchecked_color))
        self._pulse_checked_animation = QBrush(QColor(pulse_checked_color))

    @Slot(int)
    def handle_state_change(self, value):
        self.animations_group.stop()
        self.animation.setEndValue(1 if value else 0)
        self.animations_group.start()

    def paintEvent(self, e: QPaintEvent):
        cont_rect = self.contentsRect()
        handle_radius = round(0.24 * cont_rect.height())

        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(self._transparent_pen)

        bar_rect = QRectF(
            0, 0, cont_rect.width() - handle_radius, 0.40 * cont_rect.height()
        )
        bar_rect.moveCenter(cont_rect.center())
        rounding = bar_rect.height() / 2

        trail_length = cont_rect.width() - 2 * handle_radius
        x_pos = cont_rect.x() + handle_radius + trail_length * self._handle_position

        if self.pulse_anim.state() == QPropertyAnimation.Running:
            p.setBrush(
                self._pulse_checked_animation
                if self.isChecked()
                else self._pulse_unchecked_animation
            )
            p.drawEllipse(
                QPointF(x_pos, bar_rect.center().y()),
                self._pulse_radius,
                self._pulse_radius,
            )

        if self.isChecked():
            p.setBrush(self._bar_checked_brush)
            p.drawRoundedRect(bar_rect, rounding, rounding)
            p.setBrush(self._handle_checked_brush)
        else:
            p.setBrush(self._bar_brush)
            p.drawRoundedRect(bar_rect, rounding, rounding)
            p.setPen(self._light_grey_pen)
            p.setBrush(self._handle_brush)

        p.drawEllipse(
            QPointF(x_pos, bar_rect.center().y()), handle_radius, handle_radius
        )
        p.end()


class _TwoValueToggleEditor(QtEditor):
    """Binds a two-value Enum/Str trait to a :class:`Toggle`-family switch:
    checked maps to ``on_value``, unchecked to ``off_value``. Subclasses build
    the concrete widget in :meth:`_make_control`."""

    def _make_control(self):
        raise NotImplementedError

    def init(self, parent):
        self.control = self._make_control()
        self.control.setChecked(self.value == self.factory.on_value)
        self.control.stateChanged.connect(self._on_state)
        # A label-less UItem's tooltip= reaches only the editor; apply it.
        self.set_tooltip()

    def _on_state(self, state):
        self.value = self.factory.on_value if state else self.factory.off_value

    def update_editor(self):
        # Re-sync from an external trait change. Setting the same value is a
        # no-op for traits, so the stateChanged echo can't loop.
        if self.control is not None:
            self.control.setChecked(self.value == self.factory.on_value)


class _SlidingToggleEditor(_TwoValueToggleEditor):
    def _make_control(self):
        return Toggle(
            bar_color=self.factory.bar_color,
            checked_color=self.factory.checked_color,
            handle_color=self.factory.handle_color,
        )


class _AnimatedToggleEditor(_TwoValueToggleEditor):
    def _make_control(self):
        return AnimatedToggle(
            bar_color=self.factory.bar_color,
            checked_color=self.factory.checked_color,
            handle_color=self.factory.handle_color,
            pulse_unchecked_color=self.factory.pulse_unchecked_color,
            pulse_checked_color=self.factory.pulse_checked_color,
        )


class SlidingToggleEditor(BasicEditorFactory):
    """Factory for the static :class:`Toggle` iOS-style sliding switch over an
    Enum/Str/Bool trait::

        Item("mode", editor=SlidingToggleEditor(on_value="Temp", off_value="PWM"))

    The colour traits mirror the :class:`Toggle` constructor; they're ``Any``
    so they accept a hex string or a Qt colour (the defaults Qt.gray / Qt.white).
    For a labelled push-button toggle instead of a sliding switch, see
    :class:`InPlaceToggleEditor`.
    """

    klass = _SlidingToggleEditor

    #: Trait values the checked / unchecked states map to.
    on_value = Any(default_value=True)
    off_value = Any(default_value=False)
    #: Toggle widget colours (hex string or Qt colour).
    bar_color = Any(Qt.gray)  # unchecked bar
    checked_color = Any(PRIMARY_COLOR)  # checked bar + handle accent
    handle_color = Any(Qt.white)  # unchecked handle


class AnimatedToggleEditor(SlidingToggleEditor):
    """Factory for the animated :class:`AnimatedToggle` sliding switch over an
    Enum/Str trait::

        Item("mode", editor=AnimatedToggleEditor(on_value="Temp",
                                                  off_value="PWM"))

    Inherits the :class:`SlidingToggleEditor` colour traits and adds the
    pulse-halo colours specific to :class:`AnimatedToggle` (ARGB hex — the
    leading byte is the glow's alpha).
    """

    klass = _AnimatedToggleEditor

    #: Pulse halo colour when toggling off / on (ARGB hex).
    pulse_unchecked_color = Str("#44999999")
    pulse_checked_color = Str("#4400B0EE")


class _InPlaceToggleEditor(QtEditor):
    """A checkable QPushButton bound to a Bool trait: the button's label and
    colour flip in place with the state (green while on, grey while off)."""

    def init(self, parent):
        self.control = QPushButton()
        self.control.setCheckable(True)
        self.control.setChecked(self.value)
        self.control.clicked.connect(self._on_click)
        self.control.setMaximumWidth(self.factory.max_width)
        # TraitsUI hands the Item's tooltip= to the editor as its
        # description, but only applies it when the editor asks:
        # Item("flag", editor=InPlaceToggleEditor(...), tooltip="...").
        self.set_tooltip()

        if not self.factory.custom_style_sheet_factory:
            self.factory.custom_style_sheet_factory = (
                toggle_editor_default_style_sheet_factory
            )

        # Apply initial label + styling, and keep them in sync on every toggle
        # (click included; the trait-driven update_editor() does not fire on a
        # user click).
        self._refresh()
        self.control.toggled.connect(self._refresh)

    def _refresh(self, *_):
        """Label + styling from the factory's on/off labels for the state."""
        checked = self.control.isChecked()
        self.control.setText(
            self.factory.on_label if checked else self.factory.off_label
        )

        self.control.setStyleSheet(self.factory.custom_style_sheet_factory(checked))

    def _on_click(self):
        # Read the button state rather than inverting self.value, so the
        # _setattr path fires exactly once per click.
        self.value = self.control.isChecked()

    def update_editor(self):
        """External trait change (never fired by a user click): re-sync the
        button state, label, and styling."""
        self.control.setChecked(self.value)
        self._refresh()


class InPlaceToggleEditor(BasicEditorFactory):
    """Factory for the labelled push-button toggle over a Bool trait::

        Item("realtime_mode", editor=InPlaceToggleEditor(
            on_label="Realtime On", off_label="Realtime Off"))

    The button swaps its label/colour in place. For an iOS-style sliding
    switch, see :class:`SlidingToggleEditor`.
    """

    klass = _InPlaceToggleEditor

    #: Button labels for the checked / unchecked states.
    on_label = Str("On")
    off_label = Str("Off")

    max_width = Int(100)
    custom_style_sheet_factory = Callable(
        desc="Override default style sheet for the inplace toggle editor"
    )


# Fallback checked styling for the glyph toggles, applied ONLY when the
# running Qt style is Fusion (the Linux default): Fusion renders a checked
# button sunken grey, which reads as an OFF/disabled state. Windows' native
# windows11 style fills checked buttons with the system accent color and is
# left untouched; ACCENT_COLOR matches that accent so both platforms agree.
ICON_TOGGLE_BUTTON_STYLE_SHEET = f"""
QToolButton {{
    border: 1px solid {GREY["lightest"]};
    /* QSS has no box-shadow; the windows11 style's soft drop shadow is
       faked with a slightly darker bottom edge. */
    border-bottom-color: {GREY["lighter"]};
    border-radius: 4px;
    background-color: {GREY["lightest"]};
}}
QToolButton:hover {{
    background-color: {GREY["light"]};
}}
QToolButton:checked {{
    background-color: {ACCENT_COLOR};
    color: {WHITE};
}}
"""


def _native_style_lacks_checked_accent():
    """True when the platform Qt style gives a checked button no accent
    color of its own (Fusion — sunken grey), so the fallback stylesheet
    above should take over."""
    app = QtWidgets.QApplication.instance()
    return app is not None and app.style().objectName().lower() == "fusion"


class _IconToggleEditor(QtEditor):
    """A flat, borderless checkable button rendering a Material Symbols glyph
    (icon font) that switches between the factory's on/off ligatures with the
    Bool value. Use as a collapse-header arrow: ``expand_more`` (down, expanded)
    when checked, ``chevron_right`` (collapsed) when unchecked."""

    def init(self, parent):
        self.control = QToolButton()
        self.control.setCheckable(True)
        if _native_style_lacks_checked_accent():
            self.control.setStyleSheet(ICON_TOGGLE_BUTTON_STYLE_SHEET)
        self.control.setCursor(Qt.PointingHandCursor)
        self.control.setMaximumWidth(self.factory.max_width)
        font = QFont(self.factory.font_family)
        font.setPointSize(self.factory.point_size)
        self.control.setFont(font)
        if self.factory.tooltip:
            self.control.setToolTip(self.factory.tooltip)
        else:
            self.set_tooltip()
        self.control.setChecked(self._checked())
        self.control.clicked.connect(self._on_click)
        self._refresh()

    def _checked(self):
        """Button checked state for the trait value. Qt renders checked
        as sunken/grey and unchecked as popped-out, so invert_checked
        maps the trait's False to the sunken look instead of True."""
        return not self.value if self.factory.invert_checked else self.value

    def _on_click(self):
        checked = self.control.isChecked()
        self.value = not checked if self.factory.invert_checked else checked
        self._refresh()

    def _refresh(self):
        # The glyph reads as the hardware state (the trait), never as the
        # button's checked state — the two differ under invert_checked.
        self.control.setText(
            self.factory.on_glyph if self.value else self.factory.off_glyph
        )

    def update_editor(self):
        # Re-sync on external change. setChecked emits toggled (not connected),
        # not clicked, so this can't re-enter _on_click.
        if self.control is not None:
            self.control.setChecked(self._checked())
            self._refresh()


class IconToggleEditor(BasicEditorFactory):
    """Factory for a Bool rendered as an icon-font glyph toggle button::

        UItem("show_status", editor=IconToggleEditor())   # collapse arrow

    Defaults to a collapse chevron (expand_more / chevron_right); pass other
    Material Symbols ligatures for a different glyph pair.
    """

    klass = _IconToggleEditor

    #: Material Symbols ligature shown when checked / unchecked.
    on_glyph = Str("expand_more")
    off_glyph = Str("chevron_right")

    #: Icon-font family the glyphs come from. Material Design Icons
    #: (Pictogrammers) has no ligatures — pass \U000Fxxxx codepoints.
    font_family = Str(ICON_FONT_FAMILY)

    point_size = Int(DEFAULT_GLYPH_POINT_SIZE_PX)
    max_width = Int(DEFAULT_GLYPH_POINT_SIZE_PX + 12)

    tooltip = Str()

    #: Check (sunken/grey) the button when the trait is False instead of
    #: True — for toggles whose True state should render popped-out (the
    #: mechanism toolbar: light/fan on, magnet up, pogo down). The glyph
    #: still follows the trait value.
    invert_checked = Bool(False)


def collapse_header(trait, label):
    """Build a chevron-and-label row for a group with ``visible_when=trait``."""
    return HGroup(
        UItem(trait, editor=IconToggleEditor()),
        Label(label),
    )


class _IconButtonEditor(QtEditor):
    """A compact glyph button (same footprint as _IconToggleEditor — Qt's
    default push-button minimum width would otherwise inflate toolbars)
    that fires a Button/Event trait on click."""

    #: The tooltip synced from the factory's ``tooltip_name``, if any.
    named_tooltip = Str()

    #: The checked look synced from the factory's ``checked_name``, if any.
    checked = Bool(False)

    def init(self, parent):
        self.control = QToolButton()
        self.control.setCursor(Qt.PointingHandCursor)
        self.control.setMaximumWidth(self.factory.max_width)
        font = QFont(self.factory.font_family)
        font.setPointSize(self.factory.point_size)
        self.control.setFont(font)
        self.control.setText(self.factory.glyph)

        if self.factory.tooltip:
            self.control.setToolTip(self.factory.tooltip)
        else:
            self.set_tooltip()

        self.control.clicked.connect(self._on_click)

        if self.factory.tooltip_name:
            self.sync_value(self.factory.tooltip_name, "named_tooltip", "from")

        if self.factory.checked_name:
            self.control.setCheckable(True)

            if _native_style_lacks_checked_accent():
                self.control.setStyleSheet(ICON_TOGGLE_BUTTON_STYLE_SHEET)

            self.sync_value(self.factory.checked_name, "checked", "from")
            self.control.setChecked(self.checked)

    @observe("named_tooltip")
    def _named_tooltip_updated(self, event):
        if self.control is None:
            return

        self.control.setToolTip(event.new)

    @observe("checked")
    def _checked_updated(self, event):
        if self.control is None:
            return

        self.control.setChecked(event.new)

    def _on_click(self):
        self.value = True

        # Qt toggles a checkable button on click; its look follows the
        # named trait instead (the click may well have changed it).
        if self.control is not None and self.control.isCheckable():
            self.control.setChecked(self.checked)

    def update_editor(self):
        """Button/Event traits carry no state to reflect back."""


class IconButtonEditor(BasicEditorFactory):
    """Factory for a Button trait rendered as a Material glyph button::

    UItem("open_button", editor=IconButtonEditor(
        glyph=ICON_FOLDER_OPEN, tooltip="Open an image"))
    """

    klass = _IconButtonEditor

    #: Material Symbols ligature (or codepoint) shown on the button.
    glyph = Str()
    tooltip = Str()

    #: Extended name of a context Str trait whose value replaces
    #: ``tooltip`` live, for a tooltip that explains the button's state.
    tooltip_name = Str()

    #: Extended name of a context Bool trait the button looks checked
    #: (like an IconToggleEditor) while True — for an action button whose
    #: result stays in effect, e.g. a crop glyph while a crop applies.
    #: Clicking still only fires the trait.
    checked_name = Str()

    #: Icon-font family the glyph comes from. Material Design Icons
    #: (Pictogrammers) has no ligatures — pass \U000Fxxxx codepoints.
    font_family = Str(ICON_FONT_FAMILY)

    point_size = Int(DEFAULT_GLYPH_POINT_SIZE_PX)
    max_width = Int(DEFAULT_GLYPH_POINT_SIZE_PX + 12)


class _ToggleButtonEditor(QtEditor):
    """A checkable QPushButton bound to a Bool: checked while the trait is
    True. It carries no style of its own, so it looks like every other push
    button under the surrounding stylesheet (glyph label in the icon font,
    accent color while checked)."""

    def init(self, parent):
        self.control = QPushButton(self.factory.glyph)
        self.control.setCheckable(True)
        if self.factory.tooltip:
            self.control.setToolTip(self.factory.tooltip)
        else:
            self.set_tooltip()
        self.control.clicked.connect(self._on_click)
        self.update_editor()

    def _on_click(self, checked):
        self.value = checked

    def update_editor(self):
        # setChecked emits toggled (not connected), not clicked, so an
        # external change cannot re-enter _on_click.
        self.control.setChecked(bool(self.value))


class ToggleButtonEditor(BasicEditorFactory):
    """Factory for a Bool rendered as a checkable push button::

        UItem("draw_tool_active", editor=ToggleButtonEditor(
            glyph=ICON_CROP, tooltip="Draw zones"))

    The push-button twin of :class:`IconToggleEditor` (a flat tool button).
    """

    klass = _ToggleButtonEditor

    #: Material Symbols ligature (or codepoint) shown on the button.
    glyph = Str()
    tooltip = Str()


class _IconModeButtonEditor(_IconButtonEditor):
    """An icon button that also shows, checked, whether the mode it arms
    is the one currently active. The click still just fires the trait —
    which mode results is the controller's business, so a tool that
    refuses to arm (or disarms on a second click) stays honest."""

    def init(self, parent):
        super().init(parent)
        self.control.setCheckable(True)
        self.control.setChecked(self._armed())
        self.object.observe(self._on_mode_changed, self.factory.mode_trait)

    def _armed(self):
        return getattr(self.object, self.factory.mode_trait) == self.factory.mode

    def _on_click(self):
        # Not the base's: it would then restore its own `checked` trait,
        # always False without a checked_name, unchecking the button the
        # click just armed. Qt's own toggle is overruled the same way —
        # the mode trait, set by whatever the click triggers, decides.
        self.value = True
        self.control.setChecked(self._armed())

    def _on_mode_changed(self, event):
        self.control.setChecked(self._armed())

    def dispose(self):
        self.object.observe(self._on_mode_changed, self.factory.mode_trait, remove=True)
        super().dispose()


class IconModeButtonEditor(IconButtonEditor):
    """Factory for a Button trait that arms a mode, rendered as a glyph
    button that lights up while that mode is active::

        UItem("draw_ellipse_button", editor=IconModeButtonEditor(
            glyph=ICON_CIRCLE, mode="draw_ellipse",
            mode_trait="interaction_mode", tooltip="Draw an ellipse"))

    ``mode_trait`` names a trait on the same object as the button.
    """

    klass = _IconModeButtonEditor

    #: The value of ``mode_trait`` this button represents.
    mode = Str()
    mode_trait = Str("interaction_mode")


def format_preset(value, unit="", decimals=None, signed=False):
    """Return the button label for a preset value: ``128``, ``37.5 °C``,
    ``+1 mm``, ``-0.1 mm``.

    Parameters
    ----------
    value : int or float
        The preset value.
    unit : str
        Unit appended after a space; empty for a unitless value.
    decimals : int or None
        Digits kept after the point, trailing zeros dropped; None shows an
        integer.
    signed : bool
        Prefix positive values with ``+``, for values that are offsets.
    """
    if decimals is None:
        text = str(int(value))
    else:
        text = f"{value:.{decimals}f}"

        if "." in text:
            text = text.rstrip("0").rstrip(".")

    if signed and value > 0:
        text = f"+{text}"

    return f"{text} {unit}" if unit else text


#: Horizontal room a preset button keeps around its label (px): the
#: stylesheet's 8px side padding plus the frame.
_PRESET_BUTTON_PADDING_PX = 20


class _PresetButtonsEditor(QtEditor):
    """A flat row of push buttons, one per value of a List trait. A click
    sets the factory's ``target`` trait to that value, then fires its
    ``fire`` trait when one is named. An empty list shows nothing; the
    buttons follow the enabled state of whatever encloses the row."""

    def init(self, parent):
        self.control = QtWidgets.QWidget()

        layout = QHBoxLayout(self.control)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignmentFlag.AlignLeft)

        # On the row: its buttons carry none, so their help is the row's.
        self.set_tooltip()
        self.update_editor()

    def _apply(self, value, *_):
        setattr(self.object, self.factory.target, value)

        if self.factory.fire:
            setattr(self.object, self.factory.fire, True)

    def update_editor(self):
        """Rebuild the buttons from the current list."""
        layout = self.control.layout()

        while layout.count():
            button = layout.takeAt(0).widget()
            button.setParent(None)
            button.deleteLater()

        labels = [
            format_preset(
                value, self.factory.unit, self.factory.decimals, self.factory.signed
            )
            for value in self.value
        ]

        if not labels:
            return

        # The style floors a push button's width at ~80px, so a full row
        # would force the pane wide; one width fitting the longest label
        # keeps the row compact and even.
        font_metrics = self.control.fontMetrics()
        width = (
            max(font_metrics.horizontalAdvance(label) for label in labels)
            + _PRESET_BUTTON_PADDING_PX
        )

        for value, label in zip(self.value, labels):
            button = QPushButton(label)
            button.setFixedWidth(width)
            button.clicked.connect(partial(self._apply, value))

            layout.addWidget(button)

            # A floor below what the label needs lets a short pane squeeze
            # the button instead of scrolling.
            button.setMinimumHeight(
                max(BUTTON_MIN_HEIGHT, button.minimumSizeHint().height())
            )


class PresetButtonsEditor(BasicEditorFactory):
    """Factory for a List of preset values rendered as a row of quick-pick
    buttons::

        UItem("move_presets", editor=PresetButtonsEditor(
            target="move_by_mm", fire="move_by_button",
            unit="mm", decimals=3, signed=True))

    One tap applies a preset: the value lands in ``target`` and ``fire``
    then runs that setter's own handler, exactly as a manual entry would.
    Labels come from :func:`format_preset`.
    """

    klass = _PresetButtonsEditor

    #: Name of the trait on the edited object a click sets to the value.
    target = Str()

    #: Name of a Button/Event trait on the edited object fired after
    #: ``target`` is set; empty (the default) only sets it.
    fire = Str()

    #: Label formatting, as format_preset's parameters.
    unit = Str()
    decimals = Union(None, Int)
    signed = Bool(False)


def _has_group_box_ancestor(layout):
    """True if ``layout`` lives inside a QGroupBox (i.e. it lays out a section's
    contents rather than arranging the section boxes themselves)."""
    widget = layout.parentWidget()
    while widget is not None:
        if isinstance(widget, QGroupBox):
            return True
        widget = widget.parentWidget()
    return False


def stretch_group_layouts_horizontally(top_control):
    """Make TraitsUI group boxes fill the full available width.

    TraitsUI's Qt backend hard-codes ``layout.setAlignment(AlignLeft | AlignTop)``
    on every group's box layout (``traitsui.qt.ui_panel``), so a section only
    grows to its widest child's natural width and hugs the left — leaving a
    gutter when the pane is wider (and collapsing entirely once the widest child,
    e.g. a custom ListEditor, is hidden).

    This drops the AlignLeft (keeping AlignTop) only on the layouts that *arrange
    the section boxes* — those with no QGroupBox ancestor — so the boxes stretch
    to the pane width. Layouts *inside* a group box keep their AlignLeft, so each
    section's own contents stay pushed left at their natural size instead of
    stretching into the new space. Call once on a built UI's top control, e.g.
    from a ``Handler.init``.
    """
    for layout in top_control.findChildren(QBoxLayout):
        if (
            layout.alignment() & Qt.AlignmentFlag.AlignLeft
            and not _has_group_box_ancestor(layout)
        ):
            layout.setAlignment(Qt.AlignmentFlag.AlignTop)


class _HoverScrollEnumEditor(QtEditor):
    """Qt editor that renders an Enum trait via :class:`MarqueeComboBox`.

    The combo box uses ``AdjustToMinimumContentsLengthWithIcon`` so it doesn't
    expand to fit the widest item; overflow text marquee-scrolls on hover (see
    :class:`MarqueeComboBox`) and the tooltip carries the full label. The
    dropdown list widens to its longest label, so every choice reads in full
    while picking. Each item keeps its raw value as Qt user data, so a
    ``format_func`` label never leaks back into the trait.
    """

    #: (object, trait name) the factory's ``values_name`` resolves to.
    _values_source = Any()

    def init(self, parent):
        if self.factory.values_name:
            self._values_source = self._resolve_values_source()

        self.control = MarqueeComboBox()

        self.control.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )

        if self.factory.expand:
            policy = self.control.sizePolicy()
            policy.setHorizontalPolicy(QSizePolicy.Policy.Expanding)
            self.control.setSizePolicy(policy)

        self.control.currentIndexChanged.connect(self.update_object)

        if self.factory.values_name:
            source, name = self._values_source
            source.observe(self._on_values_changed, name)

        self._repopulate()

    def dispose(self):
        if self.factory.values_name:
            source, name = self._values_source
            source.observe(self._on_values_changed, name, remove=True)

        super().dispose()

    def _resolve_values_source(self):
        """The object and trait ``values_name`` names: a bare name lives on
        the edited object, ``"context.trait"`` on that UI context object."""
        context_name, _, trait_name = self.factory.values_name.partition(".")

        if trait_name:
            return self.ui.context[context_name], trait_name

        return self.object, context_name

    def _values(self):
        """The current choices: the static list, or the named trait's value."""
        if not self.factory.values_name:
            return self.factory.values

        source, name = self._values_source

        return getattr(source, name)

    def _label(self, value):
        """The display text for a raw choice value."""
        values = self._values()

        if isinstance(values, dict):
            return values.get(value, str(value))

        format_func = self.factory.format_func

        return str(value) if format_func is None else format_func(value)

    def _select_value(self):
        """Show the trait's value, leaving the current item in place when
        the value is not (yet) among the choices."""
        index = self.control.findData(self.value)

        if index >= 0:
            self.control.setCurrentIndex(index)

    def _fit_popup_to_labels(self):
        """Let the dropdown list grow past the closed combo's width so
        its longest label is never elided."""
        view = self.control.view()
        label_width = view.sizeHintForColumn(0)
        chrome_width = view.verticalScrollBar().sizeHint().width()

        view.setMinimumWidth(label_width + chrome_width + 2 * view.frameWidth())

    def _repopulate(self):
        self.control.blockSignals(True)
        self.control.clear()

        for value in self._values():
            self.control.addItem(self._label(value), value)

        self._select_value()
        self.control.blockSignals(False)

        self._fit_popup_to_labels()
        self.set_tooltip()

    def _on_values_changed(self, event):
        self._repopulate()

    def tooltip_text(self):
        """The full label of the current choice, above the item's own
        tooltip when it has one."""
        label = self._label(self.value)
        description = super().tooltip_text()

        return f"{label}\n\n{description}" if description else label

    def update_object(self, index):
        if index >= 0:
            self.value = self.control.itemData(index)

    def update_editor(self):
        if self.control is not None:
            # Block signals so programmatic updates don't re-fire update_object.
            self.control.blockSignals(True)
            self._select_value()
            self.control.blockSignals(False)

            self.set_tooltip()


class HoverScrollEnumEditor(BasicEditorFactory):
    """Factory for an Enum combo box that marquee-scrolls overflow text on
    hover. Choices come from the static ``values`` list, or live from the
    trait named by ``values_name`` (repopulated when it is reassigned)."""

    klass = Property

    values = List(Str)
    #: Name of a trait supplying the choices dynamically (takes precedence
    #: over ``values``): a List(Str) of values, or a Dict(Str, Str) mapping
    #: each value to its label, in display order. A bare name is a trait
    #: of the edited object, ``"context.trait"`` one of that UI context
    #: object — as TraitsUI's ``EnumEditor(name=...)`` resolves it.
    values_name = Str()
    #: Maps a raw value to its display text, as in TraitsUI's ``EnumEditor``;
    #: None shows ``str(value)``. A Dict of choices carries its own labels.
    format_func = Callable()
    #: Grow the combo to fill its layout cell. Its minimum-contents size
    #: hint is tiny, so in a form column with nothing wider beside it the
    #: closed combo would otherwise shrink to a letter or two. Off by
    #: default so a combo in an HGroup keeps its compact width.
    expand = Bool(False)

    def _get_klass(self):
        return _HoverScrollEnumEditor
