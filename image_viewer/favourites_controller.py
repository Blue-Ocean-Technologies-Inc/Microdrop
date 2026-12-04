# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps the image viewer's favourite experiments in step with each
experiment's notes sidecar: every sidecar is read once, the displayed
experiment's again whenever it comes on screen, and a star click is saved
as it is made."""

# Enthought library imports.
from traits.api import HasTraits, Instance, Set, Str, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import error

# Local imports.
from .consts import EXPERIMENT_NOTES_TITLE
from .experiment_notes import favourite_experiment_names, read_favourite, save_favourite
from .model import ImageViewerModel
from .notes_controller import displayed_experiment_directory


class FavouritesController(HasTraits):
    """Reads and saves the favourite marks of the viewer model's
    experiments."""

    viewer_model = Instance(ImageViewerModel)

    #: Experiments whose sidecar has been read into the favourites, so a
    #: changed experiment list reads only the new ones.
    _read_experiments = Set(Str)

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
    def _reread_displayed_favourite(self, event):
        """Read the displayed experiment's mark again: the sidecar is the
        truth, and it may have changed since it was read."""
        directory = displayed_experiment_directory(self.viewer_model)

        if directory is None:
            return

        self._read_experiments.add(event.new)
        self._mark(event.new, read_favourite(directory))

    @observe("viewer_model:favourite_button")
    def _toggle_favourite(self, event):
        """Star or unstar the displayed experiment, saved at once."""
        model = self.viewer_model
        name = model.displayed_experiment
        directory = displayed_experiment_directory(model)

        if directory is None:
            return

        favourite = not model.experiment_favourite

        if not save_favourite(directory, favourite):
            error(
                None,
                f"Could not save the favourite mark of experiment '{name}'.",
                title=EXPERIMENT_NOTES_TITLE,
            )

            return

        self._mark(name, favourite)

    def _mark(self, name, favourite):
        """Put ``name`` in the favourites, or take it out."""
        if favourite:
            self.viewer_model.favourite_experiments.add(name)
        else:
            self.viewer_model.favourite_experiments.discard(name)
