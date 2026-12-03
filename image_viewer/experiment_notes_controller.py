# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps the image viewer's experiment favourites and notes in step with
each experiment's notes sidecar: every sidecar is read once for the
favourites, the displayed experiment's again whenever it comes on screen,
a star toggle is saved as it is made, and a notes edit once typing pauses
when autosave is on, else on Save (and at once, either way, when another
experiment comes on screen or the viewer closes)."""

# Standard library imports.
import time
from pathlib import Path

# Enthought library imports.
from traits.api import Bool, Float, HasTraits, Instance, Set, Str, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import error

# Local imports.
from .consts import EXPERIMENT_NOTES_SAVE_DEBOUNCE_S
from .experiment_notes import (
    favourite_experiment_names,
    read_experiment_notes,
    save_experiment_notes,
)
from .model import ImageViewerModel

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Title of the dialogs reporting a sidecar that could not be saved.
EXPERIMENT_NOTES_TITLE = "Experiment notes"


class ExperimentNotesController(HasTraits):
    """Reads and saves the favourite mark and notes of the viewer model's
    experiments."""

    viewer_model = Instance(ImageViewerModel)

    #: Experiments whose sidecar has been read into the favourites, so a
    #: changed experiment list reads only the new ones.
    _read_experiments = Set(Str)

    #: The experiment whose favourite mark and notes the model holds, and
    #: its folder (None when no experiment is displayed): a pending notes
    #: edit is saved there even once another experiment is displayed.
    _notes_experiment = Str()
    _notes_directory = Instance(Path)

    #: The notes as last read or saved: an edit equal to them needs no save.
    _saved_notes = Str()

    #: Whether a notes edit awaits saving, and when it was made
    #: (time.monotonic()). A failed save clears it: the next edit retries.
    _notes_pending = Bool(False)
    _notes_edited_at = Float()

    #: The experiment whose notes failed to save and was reported, so a
    #: failing folder warns once rather than on every save.
    _unsaved_experiment = Str()

    @observe("viewer_model:experiments.items")
    def _read_new_favourites(self, event):
        """Read the favourite marks of experiments not seen before and
        forget those of experiments gone from the list."""
        model = self.viewer_model
        names = set(model.experiment_names)
        unread = [
            (name, captures)
            for name, captures in model.experiments
            if name not in self._read_experiments
        ]
        favourites = (model.favourite_experiments & names) | (
            favourite_experiment_names(unread)
        )

        self._read_experiments = (self._read_experiments & names) | {
            name for name, _captures in unread
        }

        if favourites != model.favourite_experiments:
            model.favourite_experiments = favourites

    @observe("viewer_model:displayed_experiment")
    def _show_displayed_notes(self, event):
        """Load the newly displayed experiment's favourite mark and notes,
        saving the outgoing experiment's pending notes edit first."""
        model = self.viewer_model
        name = model.displayed_experiment

        # Also announced when only the experiment list changed.
        if name == self._notes_experiment:
            return

        self.flush_notes(force=True)

        captures = model.experiment_captures(name) if name else None
        directory = None if captures is None else Path(captures).parent
        favourite, notes = (
            (False, "") if directory is None else read_experiment_notes(directory)
        )

        # The sidecar is the truth: it may have changed since it was read.
        if directory is not None:
            self._read_experiments.add(name)

            if favourite:
                model.favourite_experiments.add(name)
            else:
                model.favourite_experiments.discard(name)

        self.trait_set(
            _notes_experiment=name,
            _notes_directory=directory,
            _saved_notes=notes,
            _unsaved_experiment="",
        )
        model.trait_set(experiment_favourite=favourite, experiment_notes=notes)

    @observe("viewer_model:experiment_favourite")
    def _save_favourite(self, event):
        """Save a star toggle at once; a failed save puts the star back."""
        model = self.viewer_model
        name = self._notes_experiment

        # Already in step: a load, or the revert below.
        if (name in model.favourite_experiments) == event.new:
            return

        directory = self._notes_directory

        if directory is None or not save_experiment_notes(
            directory, favourite=event.new
        ):
            model.experiment_favourite = event.old

            if directory is not None:
                error(
                    None,
                    f"Could not save the favourite mark of experiment '{name}'.",
                    title=EXPERIMENT_NOTES_TITLE,
                )

            return

        if event.new:
            model.favourite_experiments.add(name)
        else:
            model.favourite_experiments.discard(name)

    @observe("viewer_model:experiment_notes")
    def _note_notes_edit(self, event):
        """Mark a notes edit for flush_notes to save once typing pauses."""
        self._notes_pending = (
            self._notes_directory is not None and event.new != self._saved_notes
        )
        self._notes_edited_at = time.monotonic()

    @observe("_saved_notes, _notes_directory, viewer_model:experiment_notes")
    def _show_notes_saved(self, event):
        """Tell the view whether the shown notes are as last saved."""
        model = self.viewer_model
        model.experiment_notes_saved = (
            self._notes_directory is None or model.experiment_notes == self._saved_notes
        )

    @observe("viewer_model:save_notes_button")
    def _save_notes_now(self, event):
        """Save the notes at once. Unlike a timed save it retries after a
        failure, and reports a failure again."""
        self._notes_pending = (
            self._notes_directory is not None
            and self.viewer_model.experiment_notes != self._saved_notes
        )
        self._unsaved_experiment = ""

        self.flush_notes(force=True)

    def flush_notes(self, force=False):
        """Save the pending notes edit once typing has paused for
        EXPERIMENT_NOTES_SAVE_DEBOUNCE_S while autosave is on, or at once
        when ``force``d. Driven by the dock pane's drain tick."""
        if not self._notes_pending:
            return

        # Autosave off holds edits for Save, but a forced flush (Save, an
        # experiment switch, closing) still writes them rather than drop them.
        if not force and (
            not self.viewer_model.autosave_notes
            or time.monotonic() - self._notes_edited_at
            < EXPERIMENT_NOTES_SAVE_DEBOUNCE_S
        ):
            return

        self._notes_pending = False
        name = self._notes_experiment
        directory = self._notes_directory
        notes = self.viewer_model.experiment_notes

        # Deleted meanwhile (the viewer's Delete, say): its notes went with
        # it, and saving would only fail.
        if not directory.is_dir():
            logger.info(f"Notes of deleted experiment '{name}' not saved")

            return

        if save_experiment_notes(directory, notes=notes):
            self._saved_notes = notes
            self._unsaved_experiment = ""

            return

        if name != self._unsaved_experiment:
            self._unsaved_experiment = name
            error(
                None,
                f"Could not save the notes of experiment '{name}'. Each "
                "further edit tries again; notes not yet saved when another "
                "experiment is shown or the viewer closes are lost.",
                title=EXPERIMENT_NOTES_TITLE,
            )
