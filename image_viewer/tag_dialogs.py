# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""TraitsUI views of the experiment tag dialogs: New Tag (a NewTag form)
and Manage Tags (a TagManager form). Each opens standalone on its model,
e.g. ``NewTag().edit_traits(view=new_tag_view)``."""

# Enthought library imports.
from traitsui.api import (
    CancelButton,
    EnumEditor,
    HGroup,
    Item,
    OKButton,
    UItem,
    VGroup,
    View,
    spring,
)

#: A new tag's name and colour; OK adds it to the displayed experiment.
new_tag_view = View(
    VGroup(
        Item("name", tooltip="The tag's name, shown on its label"),
        Item(
            "color_rgb",
            label="Colour",
            tooltip="The tag's colour",
            enabled_when="not hint",
        ),
        UItem("hint", style="readonly", visible_when="hint"),
    ),
    title="New tag",
    buttons=[OKButton, CancelButton],
    resizable=True,
)

#: One catalogue tag at a time: rename or recolour it (Apply), or delete it.
manage_tags_view = View(
    VGroup(
        Item(
            "selected_tag",
            label="Tag",
            editor=EnumEditor(name="object.tags.catalogue_names"),
            tooltip="The tag to change",
        ),
        Item("name", tooltip="The tag's new name"),
        Item(
            "color_rgb",
            label="Colour",
            tooltip="The tag's new colour",
        ),
        Item(
            "apply_to_experiments",
            label="Change the experiments too",
            tooltip="Apply also renames and recolours the tag on every "
            "experiment in the Experiments list that carries it (otherwise "
            "only the list of tags offered changes)",
        ),
        HGroup(
            spring,
            UItem(
                "apply_button",
                tooltip="Rename and recolour the tag",
                enabled_when="selected_tag and name.strip()",
            ),
            UItem(
                "delete_button",
                tooltip="Delete the tag from the list of tags offered (and, "
                "if you confirm, from the experiments carrying it)",
                enabled_when="selected_tag",
            ),
        ),
    ),
    title="Manage tags",
    buttons=[OKButton],
    resizable=True,
)
