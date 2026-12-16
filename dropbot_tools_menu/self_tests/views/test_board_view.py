# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""How to insert the DropBot test board: the section of the self-test window,
and the dialog with every step that its button opens."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from pyface.api import ImageResource
from pyface.qt import QtWidgets
from traitsui.api import HGroup, ImageEditor, Label, UItem, VGroup

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_OPEN_IN_NEW

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import IconButtonEditor

# Local imports.
from ...consts import TEST_BOARD_DOCS_URL
from ...self_test_dialogs import SelfTestIntroDialog

#: As text where it is used: pyface looks in no Path, and shows "?" instead.
TEST_BOARD_IMAGES = Path(__file__).parents[2] / "resources" / "self_test_images"

#: The images are square; the five fit side by side in the opening pane.
TEST_BOARD_THUMBNAIL_PX = 92


class LoadTestBoardDialog(SelfTestIntroDialog):
    """The animated loading steps, to keep open beside the window: it asks
    nothing, so it blocks nothing and only closes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Insert the DropBot Test Board")
        self.setModal(False)

        buttons = self.findChild(QtWidgets.QDialogButtonBox)
        buttons.setStandardButtons(QtWidgets.QDialogButtonBox.StandardButton.Close)


def build_test_board_group():
    """The content of the Test board section, new on every call: the steps in
    small, in the order the dialog plays them."""
    return VGroup(
        HGroup(
            Label(
                "The Test board scan needs the DropBot test board: "
                f'<a href="{TEST_BOARD_DOCS_URL}">documentation</a>'
            ),
            UItem(
                "test_board_steps_button",
                editor=IconButtonEditor(
                    glyph=ICON_OPEN_IN_NEW, tooltip="Show the steps larger"
                ),
            ),
        ),
        HGroup(
            *(_thumbnail(path.name) for path in sorted(TEST_BOARD_IMAGES.glob("*.png")))
        ),
    )


def _thumbnail(image_name):
    """The editor shows its own image; the trait only gives it an item. Both
    sizes are fixed: the pane would else make room for the full image."""
    return UItem(
        "show_setup",
        editor=ImageEditor(
            image=ImageResource(image_name, search_path=[str(TEST_BOARD_IMAGES)]),
            scale=True,
            preserve_aspect_ratio=True,
        ),
        width=-TEST_BOARD_THUMBNAIL_PX,
        height=-TEST_BOARD_THUMBNAIL_PX,
    )
