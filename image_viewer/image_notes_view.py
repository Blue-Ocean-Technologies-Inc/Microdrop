# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Metadata section's notes box for the displayed image, bound to the
image viewer model's ``image_notes``."""

# Enthought library imports.
from traitsui.api import InstanceEditor, UItem, VGroup, View

# Local imports.
from .consts import IMAGE_NOTES_MIN_LINES
from .experiment_notes_view import notes_toolbar
from .notes_text_editor import NotesTextEditor

# The ImageNotesModel's own view, so its enabled_when conditions follow its
# traits (they would not follow them as nested names of the viewer model).
image_notes_view = View(
    VGroup(
        notes_toolbar(
            "status",
            "save_button",
            "saved",
            "Save the note into this experiment's notes, shown under Notes below "
            "(with Autosave on in Experiment Notes, showing another image saves "
            "it too)",
        ),
        UItem(
            "note",
            editor=NotesTextEditor(
                placeholder="Add your own note on this image…",
                min_lines=IMAGE_NOTES_MIN_LINES,
            ),
            resizable=True,
            enabled_when="image_key",
            tooltip="Your note on the displayed image (only images inside an "
            "experiment folder can keep one)",
        ),
        label="Image Notes",
        show_border=True,
    ),
)

#: The displayed image's notes box.
image_notes_item = UItem(
    "image_notes", style="custom", editor=InstanceEditor(view=image_notes_view)
)
