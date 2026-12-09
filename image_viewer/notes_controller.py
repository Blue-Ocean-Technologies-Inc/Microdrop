# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps a notes box in step with a notes sidecar — the Experiment Notes
section's and the Metadata section's image note alike (an image inside an
experiment keeps its note in that experiment's sidecar wherever it is
browsed from; one outside every experiment, in the browsed folder's),
under one save policy: the displayed notes are read whenever they come on
screen; with Autosave on an edit is saved once typing pauses; and unsaved
edits are always saved on Save, when other notes come on screen, and when
the viewer closes, Autosave on or off."""

# Standard library imports.
import time
from pathlib import Path

# Enthought library imports.
from traits.api import Bool, Callable, Float, HasTraits, Instance, Str, observe

# Microdrop package imports.
from device_viewer.consts import CAPTURES_DIR_NAME
from microdrop_application.dialogs.pyface_wrapper import error

# Local imports.
from .consts import EXPERIMENT_NOTES_TITLE, IMAGE_NOTES_TITLE, NOTES_SAVE_DEBOUNCE_S
from .experiment_notes import (
    read_experiment_notes,
    read_image_note,
    save_experiment_notes,
    save_image_note,
)
from .model import ImageViewerModel
from .notes_model import NotesModel

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def displayed_experiment_directory(viewer_model):
    """The displayed experiment's folder; None when none is displayed."""
    captures = viewer_model.experiment_captures(viewer_model.displayed_experiment)

    return None if captures is None else Path(captures).parent


def _displayed_experiment_notes(viewer_model):
    """``(experiment folder, experiment name)`` of the displayed
    experiment's notes, or ``(None, "")`` when none is displayed."""
    directory = displayed_experiment_directory(viewer_model)

    if directory is None:
        return None, ""

    return directory, viewer_model.displayed_experiment


def _image_notes_directory(viewer_model, image):
    """The folder whose sidecar keeps ``image``'s note: the displayed
    experiment's folder; else the experiment folder ``image`` lies in, so
    browsing above an experiment keeps its notes where browsing the
    experiment does; else the browsed folder itself (whose sidecar then
    holds image notes only). None when none is known."""
    directory = displayed_experiment_directory(viewer_model)

    if directory is not None:
        return directory

    # The exact name, as capture_sessions_root matches it: the innermost
    # captures folder above the image is its experiment's.
    captures = next(
        (folder for folder in image.parents if folder.name == CAPTURES_DIR_NAME),
        None,
    )

    browsed = viewer_model.browsed_directory
    browsed = Path(browsed) if browsed else None

    if captures is not None:
        experiment = captures.parent
        listed = any(
            Path(experiment_captures).parent == experiment
            for _name, experiment_captures in viewer_model.experiments
        )
        inside_browsed = browsed is not None and (
            experiment == browsed or experiment.is_relative_to(browsed)
        )

        # A plain folder that merely has an ancestor named captures is not
        # an experiment: only a listed one, or one within the browsed
        # folder, keeps the note.
        if listed or inside_browsed:
            return experiment

    return browsed


def _displayed_image_notes(viewer_model):
    """``(notes folder, image key)`` of the displayed image's note — the key
    being the image's path relative to that folder — or ``(None, "")`` when
    no image is shown or it lies outside that folder."""
    if not viewer_model.current_path:
        return None, ""

    image = Path(viewer_model.current_path)
    directory = _image_notes_directory(viewer_model, image)

    if directory is None or not image.is_relative_to(directory):
        return None, ""

    return directory, image.relative_to(directory).as_posix()


class NotesController(HasTraits):
    """Reads and saves one notes box's notes on what the viewer model
    shows, through the ``locate_notes``, ``load_notes`` and ``save_notes``
    it is given."""

    viewer_model = Instance(ImageViewerModel)

    #: The notes box it keeps.
    notes = Instance(NotesModel)

    #: ``locate_notes(viewer_model) -> (notes folder, target)`` of the
    #: displayed notes; ``(None, "")`` when there is nowhere to keep them.
    locate_notes = Callable()

    #: ``load_notes(folder, target) -> text`` and ``save_notes(folder,
    #: target, text) -> saved``.
    load_notes = Callable()
    save_notes = Callable()

    #: What the notes are, before their target, in messages ("the notes
    #: of experiment"), and the title of the dialog reporting a failed save.
    subject = Str()
    title = Str()

    #: The folder whose sidecar keeps the notes being edited
    #: (None when the displayed notes have nowhere to be kept): unsaved
    #: edits are saved there even once other notes are displayed.
    _directory = Instance(Path)

    #: Whether an edit awaits the autosave, and when it was made
    #: (time.monotonic()). A failed autosave clears it, so the next edit
    #: retries; a forced save goes by ``notes.saved`` instead.
    _edit_pending = Bool(False)
    _edited_at = Float()

    #: The target whose notes failed to save and was reported, so a
    #: failing folder warns once rather than on every save.
    _unsaved_target = Str()

    def traits_init(self):
        self._show_displayed_notes()

    @observe(
        "viewer_model:current_path, viewer_model:displayed_experiment, "
        "viewer_model:browsed_directory"
    )
    def _show_displayed_notes(self, event=None):
        """Load the newly displayed notes, first saving the outgoing
        notes' unsaved edits."""
        directory, target = self.locate_notes(self.viewer_model)

        # Also announced when only something else changed: the experiment
        # list or browsed folder, or the image, for the experiment's notes.
        if directory == self._directory and target == self.notes.target:
            return

        self.flush_notes(force=True)

        text = "" if directory is None else self.load_notes(directory, target)

        self._directory = directory
        self._unsaved_target = ""
        self.notes.trait_set(target=target, saved_note=text, note=text)

    @observe("notes:note")
    def _time_edit(self, event):
        """Mark an edit for flush_notes to save once typing pauses."""
        self._edit_pending = not self.notes.saved
        self._edited_at = time.monotonic()

    @observe("notes:save_button")
    def _save_now(self, event):
        """Save the notes at once, reporting a failure again."""
        self._unsaved_target = ""

        self.flush_notes(force=True)

    def flush_notes(self, force=False):
        """Save unsaved notes: on the dock pane's drain tick once typing has
        paused for NOTES_SAVE_DEBOUNCE_S with Autosave on, or, ``force``d
        (Save, other notes displayed, closing), at once — Autosave on or
        off, and after a failed save too."""
        if force:
            due = not self.notes.saved
        else:
            due = (
                self._edit_pending
                and self.viewer_model.autosave_notes
                and time.monotonic() - self._edited_at >= NOTES_SAVE_DEBOUNCE_S
            )

        if not due:
            return

        self._edit_pending = False
        self._save()

    def _save(self):
        """Save the edited notes into the sidecar, reporting a failure once
        per target."""
        notes = self.notes
        directory = self._directory

        # Nowhere to keep them: the box is disabled and the notes empty.
        if directory is None:
            return

        # Deleted meanwhile (the viewer's Delete, say): its notes went with
        # it, and saving would only fail.
        if not directory.is_dir():
            logger.info(
                f"Not saving {self.subject} '{notes.target}' in deleted {directory}"
            )

            return

        if self.save_notes(directory, notes.target, notes.note):
            notes.saved_note = notes.note
            self._unsaved_target = ""

            return

        if notes.target != self._unsaved_target:
            self._unsaved_target = notes.target
            error(
                None,
                f"Could not save {self.subject} '{notes.target}' in {directory}. "
                "Save tries again, as do showing other notes and closing the "
                "viewer; notes that still cannot be saved then are lost.",
                title=self.title,
            )


def experiment_notes_controller(viewer_model):
    """The controller of the Experiment Notes section."""
    return NotesController(
        viewer_model=viewer_model,
        notes=viewer_model.experiment_notes,
        locate_notes=_displayed_experiment_notes,
        load_notes=lambda directory, _name: read_experiment_notes(directory),
        save_notes=lambda directory, _name, text: save_experiment_notes(
            directory, text
        ),
        subject="the notes of experiment",
        title=EXPERIMENT_NOTES_TITLE,
    )


def image_notes_controller(viewer_model):
    """The controller of the Metadata section's image note."""
    return NotesController(
        viewer_model=viewer_model,
        notes=viewer_model.image_notes,
        locate_notes=_displayed_image_notes,
        load_notes=read_image_note,
        save_notes=save_image_note,
        subject="the note of image",
        title=IMAGE_NOTES_TITLE,
    )
