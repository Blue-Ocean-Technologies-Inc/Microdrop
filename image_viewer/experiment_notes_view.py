# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TraitsUI items for the user's experiment annotations: the favourite
star and favourites-only filter of the Experiments section, and the
Experiment Notes section, bound to the image viewer model's
``favourite_button``, ``favourites_only`` and ``experiment_notes``.
"""

# Enthought library imports.
from traitsui.api import HGroup, InstanceEditor, Item, UItem, VGroup, spring

# Microdrop style imports.
from microdrop_style.fonts.fontnames import MDI_ICON_FONT_FAMILY
from microdrop_style.icons.icons import MDI_ICON_STAR, MDI_ICON_STAR_OUTLINE

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import IconButtonEditor

# Local imports.
from .notes_text_editor import notes_view

#: Stars or unstars the displayed experiment: a filled star while it is a
#: favourite, an outline otherwise (one Button, two glyphs).
favourite_toggle = HGroup(
    UItem(
        "favourite_button",
        editor=IconButtonEditor(
            glyph=MDI_ICON_STAR,
            font_family=MDI_ICON_FONT_FAMILY,
            tooltip="Unmark the displayed experiment as a favourite",
        ),
        visible_when="experiment_favourite",
    ),
    UItem(
        "favourite_button",
        editor=IconButtonEditor(
            glyph=MDI_ICON_STAR_OUTLINE,
            font_family=MDI_ICON_FONT_FAMILY,
            tooltip="Mark the displayed experiment as a favourite (starred in "
            "the list)",
        ),
        visible_when="not experiment_favourite",
        enabled_when="displayed_experiment",
    ),
)

#: Narrows the Experiment dropdown to the favourites.
favourites_only_item = Item(
    "favourites_only",
    label="Favourites only",
    tooltip="List only the starred experiments (together with the search)",
)

# The displayed experiment's own notes, saved into its folder once typing
# pauses (with Autosave on), on Save, and when another experiment is shown
# or the viewer closes. Resizable so the box takes the section's spare
# height.
experiment_notes_group = VGroup(
    HGroup(
        spring,
        Item(
            "autosave_notes",
            label="Autosave",
            tooltip="Save the experiment's notes and the image's note once "
            "typing pauses; off, only Save saves them while typing (showing "
            "other notes or closing the viewer still saves them)",
        ),
    ),
    UItem(
        "experiment_notes",
        style="custom",
        editor=InstanceEditor(
            view=notes_view(
                placeholder="Add your own notes for this experiment…",
                note_tooltip="Your notes on the displayed experiment, saved in "
                "its folder",
                save_tooltip="Save the notes now",
            )
        ),
        resizable=True,
    ),
    visible_when="show_experiment_notes",
    show_border=True,
)
