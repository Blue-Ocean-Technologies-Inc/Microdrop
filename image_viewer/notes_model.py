# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The user's notes on what the viewer shows — the displayed experiment's,
or the displayed image's — as a notes box edits them. Qt-free; a notes
controller loads and saves them."""

# Enthought library imports.
from traits.api import Bool, Button, HasTraits, Property, Str

# Local imports.
from .consts import NOTES_SAVED_TEXT, NOTES_UNSAVED_TEXT


class NotesModel(HasTraits):
    """One notes box: the text being edited and the text as last saved."""

    #: What the notes are on — the experiment's name, or the image's path
    #: relative to the folder whose sidecar holds the note (its experiment
    #: folder, else the browsed folder; the key its note is saved
    #: under) — '' when nothing is shown that could keep notes.
    target = Str()

    #: The notes as typed.
    note = Str()

    #: The notes as last read or saved.
    saved_note = Str()

    #: Whether ``note`` is as last saved.
    saved = Property(Bool, observe="note, saved_note")

    #: The saved / unsaved hint beside Save.
    status = Property(Str, observe="saved, target")

    #: Save the notes now.
    save_button = Button()

    def _get_saved(self):
        return self.note == self.saved_note

    def _get_status(self):
        if not self.target:
            return ""

        return NOTES_SAVED_TEXT if self.saved else NOTES_UNSAVED_TEXT
