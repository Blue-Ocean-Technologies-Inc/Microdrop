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
``experiment_favourite``, ``favourites_only`` and ``experiment_notes``;
and the toolbar every notes box shares.
"""

# Enthought library imports.
from traitsui.api import HGroup, Item, UItem, VGroup, spring

# Microdrop style imports.
from microdrop_style.fonts.fontnames import MDI_ICON_FONT_FAMILY
from microdrop_style.icons.icons import ICON_SAVE, MDI_ICON_STAR, MDI_ICON_STAR_OUTLINE

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import IconButtonEditor, IconToggleEditor

# Local imports.
from .notes_text_editor import NotesTextEditor


def notes_toolbar(status_name, save_name, saved_name, save_tooltip, *items):
    """A notes box's toolbar: its saved / unsaved hint, then ``items``, then
    its Save button, enabled while the notes have unsaved changes."""
    return HGroup(
        UItem(status_name, style="readonly"),
        spring,
        *items,
        UItem(
            save_name,
            editor=IconButtonEditor(glyph=ICON_SAVE, tooltip=save_tooltip),
            enabled_when=f"not {saved_name}",
        ),
    )


#: Marks or unmarks the displayed experiment as a favourite.
favourite_toggle = UItem(
    "experiment_favourite",
    editor=IconToggleEditor(
        on_glyph=MDI_ICON_STAR,
        off_glyph=MDI_ICON_STAR_OUTLINE,
        font_family=MDI_ICON_FONT_FAMILY,
        tooltip="Mark the displayed experiment as a favourite (starred in the list)",
    ),
    enabled_when="displayed_experiment",
)

#: Narrows the Experiment dropdown to the favourites.
favourites_only_item = Item(
    "favourites_only",
    label="Favourites only",
    tooltip="List only the starred experiments (together with the search)",
)

# The displayed experiment's own notes, saved into its folder once typing
# pauses (with Autosave on) or on Save. Resizable so the box takes the
# section's spare height.
experiment_notes_group = VGroup(
    notes_toolbar(
        "experiment_notes_status",
        "save_notes_button",
        "experiment_notes_saved",
        "Save the notes now",
        Item(
            "autosave_notes",
            label="Autosave",
            tooltip="Save the notes once typing pauses, and an image's note when "
            "another image is shown; off, only Save saves them (switching "
            "experiment or closing still saves the experiment's notes)",
        ),
    ),
    UItem(
        "experiment_notes",
        editor=NotesTextEditor(placeholder="Add your own notes for this experiment…"),
        resizable=True,
        enabled_when="displayed_experiment",
        tooltip="Your notes on the displayed experiment, saved in its folder",
    ),
    visible_when="show_experiment_notes",
    show_border=True,
)
