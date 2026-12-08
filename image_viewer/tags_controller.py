# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keeps the image viewer's experiment tags in step with each experiment's
notes sidecar and the tag catalogue with the preferences: every sidecar is
read once (its tags joining the catalogue), the displayed experiment's
again whenever it comes on screen, and a chip-row edit or a Manage Tags
change is saved as it is made."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import HasTraits, Instance, Set, Str, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import CANCEL, YES, confirm, error

# Microdrop utils imports.
from microdrop_utils.color_helpers import rgb_to_hex

# Local imports.
from .consts import EXPERIMENT_TAGS_TITLE
from .experiment_notes import read_experiment_tags, save_experiment_tags
from .experiment_tags import (
    catalogue_to_json,
    merge_into_catalogue,
    parse_catalogue,
    replace_tag,
    tag_names,
)
from .model import ImageViewerModel
from .notes_controller import displayed_experiment_directory
from .tag_dialogs import manage_tags_view
from .tags_model import TagManager


class TagsController(HasTraits):
    """Reads and saves the tags of the viewer model's experiments, and
    keeps their catalogue."""

    viewer_model = Instance(ImageViewerModel)

    #: Experiments whose sidecar has been read into the tags, so a changed
    #: experiment list reads only the new ones.
    _read_experiments = Set(Str)

    #: The open Manage Tags dialog's form, None while it is closed.
    _manager = Instance(TagManager)

    def traits_init(self):
        tags = self.viewer_model.tags
        tags.catalogue = parse_catalogue(self.viewer_model.preferences.tag_catalogue)

        self._read_new_tags()

    @observe("viewer_model:experiments.items")
    def _read_new_tags(self, event=None):
        """Read the tags of experiments not seen before, adding them to the
        catalogue, and forget those of experiments gone from the list."""
        model = self.viewer_model
        tags = model.tags
        names = set(model.experiment_names)
        read = {
            name: read_experiment_tags(Path(captures).parent)
            for name, captures in model.experiments
            if name not in self._read_experiments
        }
        experiment_tags = {
            name: experiment_tags
            for name, experiment_tags in tags.experiment_tags.items()
            if name in names
        }

        self._read_experiments = (self._read_experiments & names) | set(read)

        if experiment_tags | read != tags.experiment_tags:
            tags.experiment_tags = experiment_tags | read

        self._add_to_catalogue([tag for found in read.values() for tag in found])

    @observe("viewer_model:displayed_experiment")
    def _reread_displayed_tags(self, event):
        """Read the displayed experiment's tags again: the sidecar is the
        truth, and it may have changed since it was read. They do not join
        the catalogue here, so a tag deleted from it stays out of it until
        the experiments are next read."""
        directory = displayed_experiment_directory(self.viewer_model)

        if directory is None:
            return

        self._read_experiments.add(event.new)
        self._cache({event.new: read_experiment_tags(directory)})

    @observe("viewer_model:tags:displayed_tags_edited")
    def _save_displayed_tags(self, event):
        """Save the tags the user gave the displayed experiment."""
        model = self.viewer_model
        name = model.displayed_experiment
        directory = displayed_experiment_directory(model)

        if directory is None:
            return

        if not save_experiment_tags(directory, event.new):
            error(
                None,
                f"Could not save the tags of experiment '{name}'.",
                title=EXPERIMENT_TAGS_TITLE,
            )

            return

        self._cache({name: list(event.new)})
        self._add_to_catalogue(event.new)

    @observe("viewer_model:tags:catalogue.items")
    def _persist_catalogue(self, event):
        """Keep the catalogue in the preferences."""
        model = self.viewer_model
        model.preferences.tag_catalogue = catalogue_to_json(model.tags.catalogue)

    @observe("viewer_model:tags:manage_button")
    def _open_manager(self, event):
        """Show the Manage Tags dialog until it is closed."""
        self._manager = TagManager(tags=self.viewer_model.tags)

        self._manager.edit_traits(view=manage_tags_view, kind="livemodal")

        self._manager = None

    @observe("_manager:apply_button")
    def _apply_tag_change(self, event):
        """Rename and recolour the selected tag in the catalogue, and on the
        experiments carrying it when asked."""
        manager = self._manager
        tags = self.viewer_model.tags
        old_name = manager.selected_tag
        tag = (manager.name.strip(), rgb_to_hex(manager.color))

        if tag[0] != old_name and tag[0] in tags.catalogue:
            error(
                None,
                f"There is already a tag named '{tag[0]}'.",
                title=EXPERIMENT_TAGS_TITLE,
            )

            return

        catalogue = {
            name: color for name, color in tags.catalogue.items() if name != old_name
        }

        # Left alone, the experiments still carry the old name, so the
        # filter keeps matching them by it.
        if manager.apply_to_experiments:
            self._retag_experiments(old_name, tag)

            tags.tag_filter = [
                tag[0] if name == old_name else name for name in tags.tag_filter
            ]

        tags.catalogue = catalogue | {tag[0]: tag[1]}
        manager.selected_tag = tag[0]

    @observe("_manager:delete_button")
    def _delete_tag(self, event):
        """Delete the selected tag from the catalogue and, once the user
        confirms, from the experiments carrying it."""
        manager = self._manager
        tags = self.viewer_model.tags
        name = manager.selected_tag
        carriers = [
            experiment
            for experiment, experiment_tags in tags.experiment_tags.items()
            if name in tag_names(experiment_tags)
        ]

        if carriers:
            answer = confirm(
                None,
                f"The tag '{name}' is on {len(carriers)} experiment(s) in the "
                "Experiments list. Remove it from them as well?",
                title=EXPERIMENT_TAGS_TITLE,
                informative="Kept on them, it comes back to the list of tags "
                "offered when those experiments are next read.",
                cancel=True,
                yes_label="Remove from experiments",
                no_label="Keep on experiments",
            )

            if answer == CANCEL:
                return

            if answer == YES:
                self._retag_experiments(name, None)

        tags.catalogue = {
            tag: color for tag, color in tags.catalogue.items() if tag != name
        }
        tags.tag_filter = [tag for tag in tags.tag_filter if tag != name]
        manager.selected_tag = next(iter(tags.catalogue_names), "")

    def _retag_experiments(self, name, replacement):
        """Replace the tag ``name`` with the ``(name, colour)``
        ``replacement`` (remove it, for None) in the sidecar of every listed
        experiment carrying it, reporting those that could not be saved."""
        retagged = {}
        unsaved = []

        for experiment, captures in self.viewer_model.experiments:
            directory = Path(captures).parent
            experiment_tags = read_experiment_tags(directory)

            if name not in tag_names(experiment_tags):
                continue

            new_tags = replace_tag(experiment_tags, name, replacement)

            if save_experiment_tags(directory, new_tags):
                retagged[experiment] = new_tags
            else:
                unsaved.append(experiment)

        self._cache(retagged)

        if unsaved:
            error(
                None,
                f"Could not change the tag '{name}' on: {', '.join(unsaved)}.",
                title=EXPERIMENT_TAGS_TITLE,
            )

    def _cache(self, experiment_tags):
        """Put ``{experiment name: tags}`` in the model's experiment tags."""
        tags = self.viewer_model.tags
        cached = tags.experiment_tags | experiment_tags

        if cached != tags.experiment_tags:
            tags.experiment_tags = cached

    def _add_to_catalogue(self, new_tags):
        """Add the ``new_tags`` the catalogue lacks to it."""
        tags = self.viewer_model.tags
        catalogue = merge_into_catalogue(tags.catalogue, new_tags)

        if catalogue != tags.catalogue:
            tags.catalogue = catalogue
