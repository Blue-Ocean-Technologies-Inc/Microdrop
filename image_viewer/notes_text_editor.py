# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A plain-text notes editor for a Str trait: a bordered, word-wrapped
box at least a few lines tall, a Bullets button that bullets the selected
lines (or takes their bullets off), Enter that continues a bullet list
and ends it on an empty bullet, and a grip under the box that drags it
taller. Also the view every notes box shares: a NotesModel's saved /
unsaved hint and Save button over that editor.

TraitsUI's multi-line TextEditor has no hook for the key handling or the
grip, hence the small Qt widget; the trait stays plain text.
"""

# Enthought library imports.
from pyface.qt import QtCore, QtGui, QtWidgets
from traits.api import Any, Bool, Int, Str
from traitsui.api import BasicEditorFactory, HGroup, UItem, VGroup, View, spring
from traitsui.qt.editor import Editor

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_SAVE

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import IconButtonEditor

# Local imports.
from .consts import NOTES_BULLET, NOTES_MIN_LINES

#: Height of the drag grip under the box (px).
GRIP_HEIGHT_PX = 8

#: Width of the grip's centred line (px).
GRIP_LINE_WIDTH_PX = 32


class NotesTextEdit(QtWidgets.QPlainTextEdit):
    """Plain text with bullet lists: Enter on a bulleted line starts the
    next line with a bullet, and Enter on an empty bullet removes it,
    ending the list."""

    def __init__(self, parent=None):
        super().__init__(parent)

        self.setFrameShape(QtWidgets.QFrame.Shape.StyledPanel)
        self.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setWordWrapMode(QtGui.QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding,
            QtWidgets.QSizePolicy.Policy.Expanding,
        )

    def height_for_lines(self, lines):
        """The box height that shows ``lines`` lines of text."""
        margins = self.contentsMargins()
        document_margin = self.document().documentMargin()

        return int(
            lines * self.fontMetrics().lineSpacing()
            + 2 * document_margin
            + margins.top()
            + margins.bottom()
        )

    def keyPressEvent(self, event):
        enter = event.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter)
        cursor = self.textCursor()
        line = cursor.block().text()

        if not enter or cursor.hasSelection() or not line.startswith(NOTES_BULLET):
            super().keyPressEvent(event)

            return

        cursor.beginEditBlock()

        if line == NOTES_BULLET:
            cursor.movePosition(QtGui.QTextCursor.MoveOperation.StartOfBlock)
            cursor.movePosition(
                QtGui.QTextCursor.MoveOperation.EndOfBlock,
                QtGui.QTextCursor.MoveMode.KeepAnchor,
            )
            cursor.removeSelectedText()
        else:
            # Before or inside the bullet, split after it instead: an empty
            # bullet above, the line's text bulleted once below.
            if cursor.positionInBlock() < len(NOTES_BULLET):
                cursor.setPosition(cursor.block().position() + len(NOTES_BULLET))

            cursor.insertBlock()
            cursor.insertText(NOTES_BULLET)

        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.ensureCursorVisible()

    def toggle_bullets(self):
        """Bullet the selected lines (the cursor's line without a
        selection); when every one is bulleted already, unbullet them."""
        document = self.document()
        cursor = self.textCursor()
        first = document.findBlock(cursor.selectionStart()).blockNumber()
        last_block = document.findBlock(cursor.selectionEnd())
        last = last_block.blockNumber()

        # A selection of whole lines ends at the start of the next one.
        if last > first and cursor.selectionEnd() == last_block.position():
            last -= 1

        blocks = [
            document.findBlockByNumber(number) for number in range(first, last + 1)
        ]
        bulleted = all(block.text().startswith(NOTES_BULLET) for block in blocks)
        edit = QtGui.QTextCursor(document)

        edit.beginEditBlock()

        # Block positions are read as each line is edited, so the earlier
        # lines' edits never misplace the later ones.
        for block in blocks:
            edit.setPosition(block.position())

            if bulleted:
                edit.setPosition(
                    block.position() + len(NOTES_BULLET),
                    QtGui.QTextCursor.MoveMode.KeepAnchor,
                )
                edit.removeSelectedText()
            elif not block.text().startswith(NOTES_BULLET):
                edit.insertText(NOTES_BULLET)

        edit.endEditBlock()
        self.setFocus()


class HeightGrip(QtWidgets.QWidget):
    """A strip under a widget whose drag sets the widget's minimum height,
    never below ``floor``; the layout may still give it more."""

    def __init__(self, target, floor, parent=None):
        super().__init__(parent)

        self._target = target
        self._floor = floor
        self._drag_start = None

        self.setFixedHeight(GRIP_HEIGHT_PX)
        self.setCursor(QtCore.Qt.CursorShape.SizeVerCursor)
        self.setToolTip("Drag to make the notes box taller or shorter")

    def mousePressEvent(self, event):
        self._drag_start = (event.globalPosition().y(), self._target.height())

    def mouseMoveEvent(self, event):
        if self._drag_start is None:
            return

        start_y, start_height = self._drag_start
        height = start_height + event.globalPosition().y() - start_y

        self._target.setMinimumHeight(max(self._floor, int(height)))

    def mouseReleaseEvent(self, event):
        self._drag_start = None

    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setPen(
            QtGui.QPen(self.palette().color(QtGui.QPalette.ColorRole.Mid), 2)
        )
        middle_x = self.width() // 2
        middle_y = self.height() // 2

        painter.drawLine(
            middle_x - GRIP_LINE_WIDTH_PX // 2,
            middle_y,
            middle_x + GRIP_LINE_WIDTH_PX // 2,
            middle_y,
        )


class _NotesTextEditor(Editor):
    """Edits the trait's text in a :class:`NotesTextEdit` under a Bullets
    button, over a :class:`HeightGrip`."""

    #: The text box inside ``control``.
    _text_edit = Any()

    #: Set while the box is filled from the trait, so that is not echoed
    #: back as an edit.
    _updating_editor = Bool(False)

    def init(self, parent):
        text_edit = NotesTextEdit()
        floor = text_edit.height_for_lines(self.factory.min_lines)

        text_edit.setPlaceholderText(self.factory.placeholder)
        text_edit.setMinimumHeight(floor)
        text_edit.textChanged.connect(self.update_object)

        bullets_button = QtWidgets.QToolButton()
        bullets_button.setText(f"{NOTES_BULLET}Bullets")
        bullets_button.setToolTip(
            "Bullet the selected lines (or this line); again takes the bullets off"
        )
        bullets_button.clicked.connect(text_edit.toggle_bullets)

        toolbar = QtWidgets.QHBoxLayout()
        toolbar.setContentsMargins(0, 0, 0, 0)
        toolbar.addWidget(bullets_button)
        toolbar.addStretch()

        control = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(control)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addLayout(toolbar)
        layout.addWidget(text_edit, stretch=1)
        layout.addWidget(HeightGrip(text_edit, floor))

        self._text_edit = text_edit
        self.control = control
        self.set_tooltip(text_edit)

    def dispose(self):
        if self._text_edit is not None:
            self._text_edit.textChanged.disconnect(self.update_object)

        super().dispose()

    def update_object(self):
        """Store the user's edit in the trait."""
        if not self._updating_editor:
            self.value = self._text_edit.toPlainText()

    def update_editor(self):
        """Show the trait's text, unless the box already holds it (an echo
        of the user's own edit, which must keep the cursor where it is)."""
        if self._text_edit.toPlainText() == self.str_value:
            return

        self._updating_editor = True
        self._text_edit.setPlainText(self.str_value)
        self._updating_editor = False


class NotesTextEditor(BasicEditorFactory):
    """Factory for the notes editor of a Str trait::

    UItem("note", editor=NotesTextEditor(), resizable=True)
    """

    klass = _NotesTextEditor

    #: Shown greyed in the empty box.
    placeholder = Str()

    #: Text lines the box shows at least.
    min_lines = Int(NOTES_MIN_LINES)


def notes_view(
    placeholder, note_tooltip, save_tooltip, min_lines=NOTES_MIN_LINES, **group_traits
):
    """A NotesModel's view: its saved / unsaved hint and Save button (enabled
    while the notes have unsaved changes) over its notes box, in a VGroup
    with ``group_traits``. Its own View, so the enabled_when conditions
    follow the model's traits (they would not follow them as nested names
    of another object)."""
    return View(
        VGroup(
            HGroup(
                UItem("status", style="readonly"),
                spring,
                UItem(
                    "save_button",
                    editor=IconButtonEditor(glyph=ICON_SAVE, tooltip=save_tooltip),
                    enabled_when="not saved",
                ),
            ),
            UItem(
                "note",
                editor=NotesTextEditor(placeholder=placeholder, min_lines=min_lines),
                resizable=True,
                enabled_when="target",
                tooltip=note_tooltip,
            ),
            **group_traits,
        ),
    )
