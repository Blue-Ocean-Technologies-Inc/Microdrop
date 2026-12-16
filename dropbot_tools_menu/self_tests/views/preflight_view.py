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

#: As text where it is used: pyface looks in no Path, and shows "?" instead.
TEST_BOARD_IMAGES = Path(__file__).parents[2] / "resources" / "self_test_images"

#: The last image of the loading sequence: the test board in place.
TEST_BOARD_IMAGE = "image5.png"

#: The image is square.
TEST_BOARD_IMAGE_SIZE_PX = 160

test_board = VGroup(
    HGroup(Label("Insert the DropBot test board, as shown.")),
    # The editor shows its own image; the trait only gives it an item. Both
    # sizes are fixed: the pane would else make room for the full image.
    HGroup(
        UItem(
            "test_board_required",
            editor=ImageEditor(
                image=ImageResource(
                    TEST_BOARD_IMAGE, search_path=[str(TEST_BOARD_IMAGES)]
                ),
                scale=True,
                preserve_aspect_ratio=True,
            ),
            width=-TEST_BOARD_IMAGE_SIZE_PX,
            height=-TEST_BOARD_IMAGE_SIZE_PX,
        ),
    ),
    HGroup(
        UItem(
            "test_board_acknowledged",
            tooltip="The DropBot cannot tell the test board from a chip",
        ),
        Label("The test board is inserted"),
    ),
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
            UItem("refresh_button", tooltip="Read the DropBot's state again"),
            UItem("start_button", enabled_when="can_start"),
            UItem("cancel_button"),
        ),
        label="Pre-flight check",
        show_border=True,
    ),
)
