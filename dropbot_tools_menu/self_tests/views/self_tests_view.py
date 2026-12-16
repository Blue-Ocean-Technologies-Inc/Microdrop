# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The DropBot self-test hub panel: the shared hub view with the test board
checklist and the shorted channels. Instantiable alone against a
DropbotSelfTestHubModel (``model.edit_traits(view=self_tests_view)``)."""

# Enthought library imports.
from traitsui.api import HGroup, UItem

# Microdrop package imports.
from self_test_hub.views.hub_view import WRAP_ONLY_HEIGHT, build_self_tests_view

# Local imports.
from .preflight_view import preflight_view
from .test_board_view import build_test_board_group


def build_dropbot_self_tests_view(
    view_id="dropbot_tools_menu.self_tests.views.self_tests_view",
):
    """Build the hub with fresh DropBot view slots."""
    shorts = HGroup(
        UItem(
            "disable_shorts_button",
            enabled_when="can_disable_shorts",
            tooltip="Stop the shorted channels from being actuated. They "
            "replace the channels the hardware disabled before.",
        ),
        UItem("shorts_text", style="readonly", height=WRAP_ONLY_HEIGHT, springy=True),
    )

    return build_self_tests_view(
        title="DropBot® Self Tests",
        intro=(
            "Tick the tests and click Run selected, or click Run all. The "
            "pre-flight check then says what the tests need: realtime mode off, "
            "and the test board inserted for the test board scan. Most tests "
            "only report values; the shorted channels and the test board scan "
            "pass or fail."
        ),
        abort_tooltip="Stop after the running test: it cannot be interrupted",
        save_report_tooltip="HTML report with the figures, or Markdown for a .md name",
        preflight_view=preflight_view,
        setup_group=build_test_board_group(),
        setup_label="Test board",
        footer=shorts,
        footer_label="Shorted channels",
        view_id=view_id,
    )


self_tests_view = build_dropbot_self_tests_view()
