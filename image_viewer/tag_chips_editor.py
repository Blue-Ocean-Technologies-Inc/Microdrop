# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The experiment tag editors.

The chip row shows an experiment's coloured tags GitHub-label style: each
tag's name on its colour in readable text, with an × that removes it. The
row wraps onto more lines when it runs out of width.

The add-tag button is a tag glyph whose menu adds a catalogue tag or a new
one to the same list.

The tag filter is a "Tags" button whose menu ticks the catalogue tags an
experiment must carry to be listed.

TraitsUI has no editor for coloured, removable labels or a menu button,
hence the small Qt widgets; the traits stay plain lists.
"""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traits.api import Any, Str
from traitsui.api import BasicEditorFactory
from traitsui.qt.editor import Editor

# Microdrop style imports.
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.icons.icons import ICON_SELL

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import DEFAULT_GLYPH_POINT_SIZE_PX

# Local imports.
from .consts import TAG_FALLBACK_COLOR
from .experiment_tags import readable_text_color, replace_tag, tag_names
from .tag_dialogs import new_tag_view
from .tags_model import NewTag

#: Gap between chips, across and down (px).
CHIP_SPACING_PX = 4

#: Corner radius of a chip (px): round ends at the default font size.
CHIP_RADIUS_PX = 9

#: Side of the colour swatch beside a tag in the add-tag menu (px).
SWATCH_SIZE_PX = 12

#: Drop-down arrow written after a menu button's text, in place of Qt's
#: menu indicator, which styles draw over the text of a narrow button.
MENU_ARROW = " ▾"

#: Hides the menu indicator MENU_ARROW stands in for.
MENU_BUTTON_STYLE_SHEET = "QToolButton::menu-indicator { image: none; width: 0px; }"

#: A literal "&" in menu action text, which would otherwise mark a mnemonic.
MENU_AMPERSAND = "&&"


class FlowLayout(QtWidgets.QLayout):
    """Lays its widgets out left to right at their size hints, wrapping
    onto a new row when the next one does not fit."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self._items = []
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return QtCore.Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QtCore.QRect(0, 0, width, 0), move=False)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._arrange(rect, move=True)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QtCore.QSize(0, 0)

        for item in self._items:
            size = size.expandedTo(item.minimumSize())

        return size

    def _arrange(self, rect, move):
        """Place the items inside ``rect`` (only when ``move``); returns the
        height they take."""
        x, y, row_height = rect.x(), rect.y(), 0

        for item in self._items:
            hint = item.sizeHint()

            if x > rect.x() and x + hint.width() > rect.right() + 1:
                x = rect.x()
                y += row_height + CHIP_SPACING_PX
                row_height = 0

            if move:
                item.setGeometry(QtCore.QRect(QtCore.QPoint(x, y), hint))

            x += hint.width() + CHIP_SPACING_PX
            row_height = max(row_height, hint.height())

        return y + row_height - rect.y()


def tag_chip(name, color, remove):
    """A chip showing the tag ``name`` on its ``color``, whose × calls
    ``remove``."""
    chip = QtWidgets.QFrame()
    chip.setObjectName("tagChip")
    chip.setStyleSheet(
        f"#tagChip {{ background-color: {color}; border-radius: {CHIP_RADIUS_PX}px; }}"
        f"#tagChip QLabel, #tagChip QToolButton {{ color: "
        f"{readable_text_color(color)}; background: transparent; border: none; }}"
    )

    remove_button = QtWidgets.QToolButton()
    remove_button.setText("×")
    remove_button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    remove_button.setToolTip(f"Remove the tag '{name}' from this experiment")
    remove_button.clicked.connect(remove)

    label = QtWidgets.QLabel(name)
    label.setTextFormat(QtCore.Qt.TextFormat.PlainText)

    layout = QtWidgets.QHBoxLayout(chip)
    layout.setContentsMargins(CHIP_RADIUS_PX - 1, 1, 2, 1)
    layout.setSpacing(2)
    layout.addWidget(label)
    layout.addWidget(remove_button)

    return chip


def color_swatch(color):
    """A small square icon of ``color``."""
    pixmap = QtGui.QPixmap(SWATCH_SIZE_PX, SWATCH_SIZE_PX)
    pixmap.fill(QtGui.QColor(color))

    return QtGui.QIcon(pixmap)


def menu_button(text, tooltip, fill_menu):
    """A button showing ``text`` and a drop-down arrow that drops down a
    menu, which ``fill_menu`` fills each time it opens."""
    button = QtWidgets.QToolButton()
    button.setText(f"{text}{MENU_ARROW}")
    button.setToolTip(tooltip)
    button.setStyleSheet(MENU_BUTTON_STYLE_SHEET)
    button.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
    button.setMenu(QtWidgets.QMenu(button))
    button.menu().aboutToShow.connect(fill_menu)

    return button


def glyph_button(glyph, tooltip, click=None):
    """A compact icon-font button (the IconButtonEditor's look) showing
    ``glyph``, which calls ``click`` when given one."""
    font = QtGui.QFont(ICON_FONT_FAMILY)
    font.setPointSize(DEFAULT_GLYPH_POINT_SIZE_PX)

    button = QtWidgets.QToolButton()
    button.setFont(font)
    button.setText(glyph)
    button.setToolTip(tooltip)
    button.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
    button.setMaximumWidth(DEFAULT_GLYPH_POINT_SIZE_PX + 12)

    if click is not None:
        button.clicked.connect(click)

    return button


def tags_model_of(editor):
    """The ExperimentTagsModel the editor's factory ``tags`` names."""
    _object, _name, get_tags = editor.parse_extended_name(editor.factory.tags)

    return get_tags()


class _TagChipsEditor(Editor):
    """Shows the trait's ``[(name, colour), ...]`` as chips; removing one
    sets the trait to the whole new list."""

    #: The wrapping layout holding the chips.
    _flow = Any()

    def init(self, parent):
        self.control = QtWidgets.QWidget()
        self._flow = FlowLayout(self.control)

    def update_editor(self):
        """Show a chip for each of the trait's tags."""

        while (item := self._flow.takeAt(0)) is not None:
            item.widget().deleteLater()

        for name, color in self.value:
            self._flow.addWidget(
                tag_chip(
                    name, color, lambda _checked=False, name=name: self._remove(name)
                )
            )

    def _remove(self, name):
        """Ask for the tags without ``name``, then show what the trait
        holds: TraitsUI takes the change it echoes back for one the row
        already shows, but the saved tags are the controller's, unchanged
        when saving failed."""
        self.value = replace_tag(self.value, name)

        self.update_editor()


class TagChipsEditor(BasicEditorFactory):
    """Factory for the chip row of a ``[(name, colour), ...]`` trait::

    UItem("displayed_tags", editor=TagChipsEditor())
    """

    klass = _TagChipsEditor


class _AddTagEditor(Editor):
    """Edits the trait's ``[(name, colour), ...]`` as a tag glyph button
    whose menu adds a catalogue tag the list lacks, or a new one."""

    #: The menu the button drops down, refilled each time it opens.
    _menu = Any()

    def init(self, parent):
        self.control = glyph_button(ICON_SELL, "Add tag")
        self.control.setStyleSheet(
            f"{self.control.styleSheet()} {MENU_BUTTON_STYLE_SHEET}".strip()
        )

        self._menu = QtWidgets.QMenu(self.control)
        self.control.setMenu(self._menu)
        self.control.setPopupMode(
            QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup
        )
        self._menu.aboutToShow.connect(self._fill_add_menu)

    def update_editor(self):
        """Nothing to show: the menu reads the trait when it opens."""

    def _fill_add_menu(self):
        """List the catalogue tags the experiment lacks, then New tag…."""
        tags = tags_model_of(self)
        carried = tag_names(self.value)

        self._menu.clear()

        for name in tags.catalogue_names:
            if name in carried:
                continue

            tag = (name, tags.catalogue[name])
            action = self._menu.addAction(
                color_swatch(tag[1]), name.replace("&", MENU_AMPERSAND)
            )
            action.triggered.connect(lambda _checked=False, tag=tag: self._add(tag))

        if self._menu.actions():
            self._menu.addSeparator()

        self._menu.addAction("New tag…").triggered.connect(self._add_new_tag)

    def _add_new_tag(self):
        """Ask for a new tag's name and colour, and add it."""
        form = NewTag(catalogue=tags_model_of(self).catalogue)
        ui = form.edit_traits(view=new_tag_view, kind="livemodal", parent=self.control)

        if ui.result and form.tag is not None:
            self._add(form.tag)

    def _add(self, tag):
        """Add the ``(name, colour)`` tag, unless one of its name is there."""
        if tag[0] not in tag_names(self.value):
            self.value = [*self.value, tag]


class AddTagEditor(BasicEditorFactory):
    """Factory for the add-tag button of a ``[(name, colour), ...]`` trait::

    UItem("displayed_tags", editor=AddTagEditor(tags="object.tags"))
    """

    klass = _AddTagEditor

    #: Extended name of the ExperimentTagsModel whose catalogue the menu
    #: offers.
    tags = Str()


class _TagFilterEditor(Editor):
    """Edits the trait's list of tag names as a "Tags" button whose menu
    ticks catalogue tags; every tick sets the trait to the whole new
    list."""

    def init(self, parent):
        self.control = menu_button(
            "Tags",
            "List only the experiments carrying every ticked tag (together "
            "with the search and favourites)",
            self._fill_filter_menu,
        )

    def update_editor(self):
        """Show how many tags are ticked."""
        count = len(self.value)

        text = f"Tags ({count})" if count else "Tags"

        self.control.setText(f"{text}{MENU_ARROW}")

    def _fill_filter_menu(self):
        """List the catalogue tags, each ticked while it filters, and any
        ticked tag gone from the catalogue (a renamed one still on the
        experiments), so it can be unticked."""
        menu = self.control.menu()
        tags = tags_model_of(self)
        names = sorted({*tags.catalogue_names, *self.value}, key=str.casefold)

        menu.clear()

        for name in names:
            action = menu.addAction(
                color_swatch(tags.catalogue.get(name, TAG_FALLBACK_COLOR)),
                name.replace("&", MENU_AMPERSAND),
            )
            action.setCheckable(True)
            action.setChecked(name in self.value)
            action.toggled.connect(lambda ticked, name=name: self._tick(name, ticked))

        if not menu.actions():
            menu.addAction("No tags yet").setEnabled(False)

    def _tick(self, name, ticked):
        """Add the tag ``name`` to the filter, or take it out; TraitsUI does
        not echo the editor's own change back, so the count is shown here."""
        others = [tag for tag in self.value if tag != name]

        self.value = [*others, name] if ticked else others

        self.update_editor()


class TagFilterEditor(BasicEditorFactory):
    """Factory for the tag filter, a list of tag names::

    UItem("object.tags.tag_filter", editor=TagFilterEditor(tags="object.tags"))
    """

    klass = _TagFilterEditor

    #: Extended name of the ExperimentTagsModel whose catalogue the menu
    #: offers.
    tags = Str()
