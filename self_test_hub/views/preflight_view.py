# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The pre-flight section of a device without a checklist of its own: the
waiting tests, and Refresh / Start / Cancel. Instantiable alone against a
BasePreflightModel."""

# Enthought library imports.
from traitsui.api import HGroup, UItem, VGroup, View

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_CLOSE, ICON_PLAY, ICON_REFRESH

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import IconButtonEditor


def refresh_item(tooltip):
    """A new Refresh glyph; ``tooltip`` says what it reads on the device."""
    return UItem(
        "refresh_button", editor=IconButtonEditor(glyph=ICON_REFRESH, tooltip=tooltip)
    )


def decision_items():
    """New Start and Cancel glyphs for the waiting run."""
    return [
        UItem(
            "start_button",
            editor=IconButtonEditor(glyph=ICON_PLAY, tooltip="Start the tests"),
            enabled_when="can_start",
        ),
        UItem(
            "cancel_button",
            editor=IconButtonEditor(glyph=ICON_CLOSE, tooltip="Do not run the tests"),
        ),
    ]


preflight_view = View(
    VGroup(
        UItem("tests_text", style="readonly", resizable=True),
        UItem("error", style="readonly", resizable=True, visible_when="error"),
        UItem(
            "start_hint", style="readonly", resizable=True, visible_when="start_hint"
        ),
        HGroup(
            *decision_items(),
            refresh_item("Read the board state again"),
        ),
        label="Pre-flight check",
        show_border=True,
    ),
)
