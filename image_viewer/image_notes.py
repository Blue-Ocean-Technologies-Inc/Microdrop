# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The user's note on the displayed image, as the Metadata section edits
it. Qt-free; the image notes controller loads and saves it."""

# Enthought library imports.
from traits.api import Bool, Button, HasTraits, Property, Str

# Local imports.
from .consts import NOTES_SAVED_TEXT, NOTES_UNSAVED_TEXT


class ImageNotesModel(HasTraits):
    """The displayed image's note: the text being edited and the text as
    last saved."""

    #: The displayed image's path relative to its experiment folder — the
    #: key its note is saved under — or '' when no image is shown or it lies
    #: outside every experiment, which leaves nowhere to save a note.
    image_key = Str()

    #: The note as typed.
    note = Str()

    #: The note as last read or saved: what the Metadata section shows.
    saved_note = Str()

    #: Whether ``note`` is as last saved.
    saved = Property(Bool, observe="note, saved_note")

    #: The saved / unsaved hint beside Save.
    status = Property(Str, observe="saved, image_key")

    #: Save the note now.
    save_button = Button()

    def _get_saved(self):
        return self.note == self.saved_note

    def _get_status(self):
        if not self.image_key:
            return ""

        return NOTES_SAVED_TEXT if self.saved else NOTES_UNSAVED_TEXT
