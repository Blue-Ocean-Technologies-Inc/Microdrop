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

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from pyface.api import ImageResource
from traitsui.api import HGroup, ImageEditor, Item, Label, UItem, VGroup, View

TEST_BOARD_IMAGES = Path(__file__).parents[2] / "resources" / "self_test_images"

#: The last image of the loading sequence: the test board in place.
TEST_BOARD_IMAGE = "image5.png"
TEST_BOARD_IMAGE_HEIGHT_PX = 160

test_board = VGroup(
    Label("Insert the DropBot test board, as shown."),
    # The editor shows its own image; the trait only gives it an item.
    UItem(
        "test_board_required",
        editor=ImageEditor(
            image=ImageResource(TEST_BOARD_IMAGE, search_path=[TEST_BOARD_IMAGES]),
            scale=True,
            preserve_aspect_ratio=True,
        ),
        height=-TEST_BOARD_IMAGE_HEIGHT_PX,
    ),
    Item(
        "test_board_acknowledged",
        label="The test board is inserted",
        tooltip="The DropBot cannot tell the test board from a chip",
    ),
    visible_when="test_board_required",
)

preflight_view = View(
    VGroup(
        UItem("tests_text", style="readonly", resizable=True),
        Item("chip_text", style="readonly", resizable=True, label="Chip or test board"),
        test_board,
        UItem("start_hint", style="readonly", resizable=True),
        HGroup(
            UItem("refresh_button", tooltip="Read the DropBot's state again"),
            UItem("start_button", enabled_when="can_start"),
            UItem("cancel_button"),
        ),
        label="Pre-flight check",
        show_border=True,
    ),
)
