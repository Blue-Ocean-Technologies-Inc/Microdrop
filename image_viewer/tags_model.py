# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Models of the experiment tags: the viewer's tag state (the reusable
catalogue, each experiment's tags, the tag filter), and the New Tag and
Manage Tags dialogs' forms. The forms' colours are TraitsUI ``RGBColor``
traits, ``(r, g, b)`` floats converted to "#rrggbb" only when a tag is
saved; that trait comes from the TraitsUI toolkit, so importing this module
loads the Qt backend, though it builds no widgets. The tags controller
does the IO."""

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Dict,
    Event,
    HasTraits,
    Instance,
    List,
    Property,
    Str,
    observe,
)
from traitsui.api import RGBColor

# Microdrop utils imports.
from microdrop_utils.color_helpers import hex_to_rgb, rgb_to_hex

# Local imports.
from .experiment_tags import carries_all_tags, next_tag_color, tag_names


class ExperimentTagsModel(HasTraits):
    """The viewer's experiment tags."""

    #: The reusable tags, ``{name: colour}``: every tag used before,
    #: offered for any experiment. Replaced whole, never changed in place.
    catalogue = Dict(Str, Str)

    #: The catalogue's names, sorted ignoring case.
    catalogue_names = Property(List(Str), observe="catalogue.items")

    #: Each experiment's tags as read from its sidecar: ``{experiment name:
    #: [(name, colour), ...]}``. Replaced whole, never changed in place.
    experiment_tags = Dict(Str, List)

    #: Tags an experiment must carry, every one, to be listed.
    tag_filter = List(Str)

    #: Fired with the ``[(name, colour), ...]`` the user gave the displayed
    #: experiment; the tags controller saves them.
    displayed_tags_edited = Event()

    #: Open the Manage Tags dialog (the chip row's gear).
    manage_button = Button()

    def _get_catalogue_names(self):
        return sorted(self.catalogue, key=str.casefold)

    def tags_of(self, experiment):
        """The named experiment's tags, ``[]`` when it has none."""
        return self.experiment_tags.get(experiment, [])

    def matches_tag_filter(self, experiment):
        """Whether the named experiment carries every filtered tag."""
        return carries_all_tags(self.tags_of(experiment), self.tag_filter)

    def tag_names_of(self, experiment):
        """The names of the named experiment's tags."""
        return tag_names(self.tags_of(experiment))


class NewTag(HasTraits):
    """The New Tag dialog's form: a name and a colour."""

    #: The catalogue the tag joins.
    catalogue = Dict(Str, Str)

    name = Str()

    color = RGBColor()

    #: ``(name, "#rrggbb")`` to add — a catalogue tag of that name keeps
    #: its own colour — or None without a name.
    tag = Property(observe="name, color, catalogue.items")

    #: Says when the name is a catalogue tag's, which keeps its colour.
    hint = Property(Str, observe="name, catalogue.items")

    def _color_default(self):
        return hex_to_rgb(next_tag_color(self.catalogue))

    def _get_tag(self):
        name = self.name.strip()

        if not name:
            return None

        return name, self.catalogue.get(name, rgb_to_hex(self.color))

    def _get_hint(self):
        name = self.name.strip()

        if name not in self.catalogue:
            return ""

        return f"'{name}' is already a tag: it is added in its own colour."


class TagManager(HasTraits):
    """The Manage Tags dialog's form: one catalogue tag at a time, renamed
    or recoloured, or deleted."""

    tags = Instance(ExperimentTagsModel)

    #: The catalogue tag being edited.
    selected_tag = Str()

    #: Its new name and colour.
    name = Str()
    color = RGBColor()

    #: Whether a change also rewrites every experiment in the Experiments
    #: list that carries the tag.
    apply_to_experiments = Bool(True)

    apply_button = Button("Apply")
    delete_button = Button("Delete")

    def traits_init(self):
        if not self.selected_tag:
            self.selected_tag = next(iter(self.tags.catalogue_names), "")

    @observe("selected_tag")
    def _show_selected_tag(self, event):
        """Fill the form with the selected tag's name and colour; with no
        tag selected the picker keeps its colour."""
        self.name = self.selected_tag

        if self.selected_tag in self.tags.catalogue:
            self.color = hex_to_rgb(self.tags.catalogue[self.selected_tag])
