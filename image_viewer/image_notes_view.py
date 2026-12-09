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
image viewer model's ``image_notes``. Its "Image Notes" collapse header is
the Metadata section's."""

# Enthought library imports.
from traitsui.api import InstanceEditor, UItem

# Local imports.
from .consts import IMAGE_NOTES_MIN_LINES
from .notes_text_editor import notes_view

#: The displayed image's notes box.
image_notes_item = UItem(
    "image_notes",
    style="custom",
    editor=InstanceEditor(
        view=notes_view(
            placeholder="Add your own note on this image…",
            note_tooltip="Your note on the displayed image, kept in its "
            "experiment's notes file, or outside an experiment in one in the "
            "browsed folder",
            save_tooltip="Save the note into the notes file of this image's "
            "experiment, or of the browsed folder outside one",
            min_lines=IMAGE_NOTES_MIN_LINES,
            show_border=True,
        )
    ),
)
