# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps the Metadata section's image note in step with the experiment's
notes sidecar: the displayed image's note is read whenever it comes on
screen and saved on Save. An unsaved draft is saved when another image
comes on screen or the viewer closes only while Autosave is on; with it
off, the draft is dropped."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import HasTraits, Instance, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import error

# Local imports.
from .experiment_notes import read_image_note, save_image_note
from .model import ImageViewerModel

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Title of the dialog reporting a note that could not be saved.
IMAGE_NOTES_TITLE = "Image notes"


class ImageNotesController(HasTraits):
    """Reads and saves the note of the viewer model's displayed image."""

    viewer_model = Instance(ImageViewerModel)

    #: The experiment folder whose sidecar holds the note being edited
    #: (None when the displayed image has nowhere to keep one).
    _directory = Instance(Path)

    @observe(
        "viewer_model, viewer_model:current_path, viewer_model:displayed_experiment"
    )
    def _follow_displayed_image(self, event):
        """Load the newly displayed image's note, first saving the outgoing
        image's draft while Autosave is on."""
        notes = self.viewer_model.image_notes
        directory, image_key = self._displayed_note_location()

        # Also announced when only the experiment list changed.
        if directory == self._directory and image_key == notes.image_key:
            return

        if self.viewer_model.autosave_notes:
            self._save_draft()

        note = "" if directory is None else read_image_note(directory, image_key)

        self._directory = directory
        notes.trait_set(image_key=image_key, saved_note=note, note=note)

    @observe("viewer_model:image_notes:save_button")
    def _save_now(self, event):
        """Save the displayed image's note, showing it in the metadata."""
        notes = self.viewer_model.image_notes

        if self._save_draft():
            notes.saved_note = notes.note

    def leave(self):
        """Save the draft while Autosave is on; the viewer is closing."""
        if self.viewer_model.autosave_notes:
            self._save_draft()

    def _save_draft(self):
        """Save the edited note into the sidecar unless it is as saved.
        Returns whether the sidecar now holds it (trivially so when there
        is no sidecar: the box is disabled and the note empty)."""
        notes = self.viewer_model.image_notes
        directory = self._directory

        if directory is None or notes.saved:
            return True

        # Deleted meanwhile (the viewer's Delete, say): its notes went with
        # it, and saving would only fail.
        if not directory.is_dir():
            logger.info(f"Note of '{notes.image_key}' in deleted {directory} not saved")

            return False

        if save_image_note(directory, notes.image_key, notes.note):
            return True

        error(
            None,
            f"Could not save the note of image '{notes.image_key}' in {directory}.",
            title=IMAGE_NOTES_TITLE,
        )

        return False

    def _displayed_note_location(self):
        """``(experiment folder, image key)`` of the displayed image's note,
        or ``(None, "")`` when no image is shown or it lies outside every
        experiment."""
        model = self.viewer_model
        name = model.displayed_experiment

        if not model.current_path or not name:
            return None, ""

        captures = model.experiment_captures(name)

        if captures is None:
            return None, ""

        directory = Path(captures).parent
        image = Path(model.current_path)

        if not image.is_relative_to(directory):
            return None, ""

        return directory, image.relative_to(directory).as_posix()
