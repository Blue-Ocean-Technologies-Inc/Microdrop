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
star, the tag chips with their add-tag and Manage Tags buttons, and the
favourites-only, tag, folder depth and file type filters of the
Experiments section, and the Experiment Notes section, bound to the image
viewer model's ``favourite_button``, ``displayed_tags``, ``tags``,
``favourites_only``, ``folder_depth``, ``shown_file_types`` and
``experiment_notes``.
"""

# Enthought library imports.
from traitsui.api import (
    CheckListEditor,
    HGroup,
    InstanceEditor,
    Item,
    UItem,
    VGroup,
    spring,
)

# Microdrop style imports.
from microdrop_style.fonts.fontnames import MDI_ICON_FONT_FAMILY
from microdrop_style.icons.icons import (
    ICON_SETTINGS,
    MDI_ICON_STAR,
    MDI_ICON_STAR_OUTLINE,
)

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import HoverScrollEnumEditor, IconButtonEditor

# Local imports.
from .consts import FOLDER_DEPTH_CHOICES, FOLDER_DEPTH_LABELS
from .notes_text_editor import notes_view
from .tag_chips_editor import AddTagEditor, TagChipsEditor, TagFilterEditor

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

#: Narrows the Experiment dropdown to the favourites, and to the
#: experiments carrying every tag ticked in the Tags menu; below them, the
#: image lists to the folder levels searched and to the ticked file types,
#: one box per type the displayed experiment has, with its image count.
experiment_filters_group = VGroup(
    HGroup(
        Item(
            "favourites_only",
            label="Favourites only",
            tooltip="List only the starred experiments (together with the search)",
        ),
        UItem("object.tags.tag_filter", editor=TagFilterEditor(tags="object.tags")),
        spring,
    ),
    Item(
        "folder_depth",
        label="Folder depth",
        editor=HoverScrollEnumEditor(
            values=list(FOLDER_DEPTH_CHOICES), format_func=FOLDER_DEPTH_LABELS.get
        ),
        tooltip="How many folder levels below the browsed folder are searched "
        "for images; a limit keeps a large folder (e.g. Downloads) quick. It "
        "applies to experiments too: browsing a captures folder, a capture "
        "session's images sit 2-3 levels down (e.g. session_2/fluorescence/"
        "cy5)",
        width=130,
    ),
    Item(
        "shown_file_types",
        label="File type",
        style="custom",
        editor=CheckListEditor(name="file_type_choices", cols=3),
        tooltip="Show only images of the ticked file types (the count is the "
        "experiment's images of that type); an Image Group left without "
        "images is hidden",
        visible_when="file_type_choices",
    ),
)

#: The displayed experiment's tags as coloured chips; × removes one.
experiment_tags_item = UItem(
    "displayed_tags",
    editor=TagChipsEditor(),
    enabled_when="displayed_experiment",
)

#: Tags the displayed experiment with a tag used before or a new one.
add_tag_item = UItem(
    "displayed_tags",
    editor=AddTagEditor(tags="object.tags"),
    enabled_when="displayed_experiment",
)

#: Opens Manage Tags, which renames, recolours or deletes tags; it edits
#: the catalogue, so it needs no experiment displayed.
manage_tags_item = UItem(
    "object.tags.manage_button",
    editor=IconButtonEditor(glyph=ICON_SETTINGS, tooltip="Manage tags"),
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
