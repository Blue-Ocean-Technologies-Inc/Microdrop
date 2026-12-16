# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The pre-flight section of the DropBot hub: the chip, the test board, and
Start / Cancel. Instantiable alone against a DropbotPreflightModel."""

# Enthought library imports.
from traitsui.api import HGroup, Item, Label, UItem, VGroup, View

# Microdrop package imports.
from self_test_hub.views.preflight_view import decision_items, refresh_item

test_board = HGroup(
    UItem(
        "test_board_acknowledged",
        tooltip="The DropBot cannot tell the test board from a chip",
    ),
    Label("The test board is inserted"),
    visible_when="test_board_required",
)

preflight_view = View(
    VGroup(
        # Rows of their own: beside a labelled item, the texts would line up
        # with its value.
        HGroup(UItem("tests_text", style="readonly", resizable=True, springy=True)),
        HGroup(Item("chip_text", style="readonly", label="Chip or test board")),
        test_board,
        UItem("start_hint", style="readonly", resizable=True),
        HGroup(
            *decision_items(),
            refresh_item("Read the DropBot's state again"),
        ),
        label="Pre-flight check",
        show_border=True,
    ),
)
