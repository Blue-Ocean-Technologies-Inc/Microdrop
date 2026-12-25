# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
from pathlib import Path

# Microdrop package imports.
from device_viewer.consts import PROTOCOL_GRID_DISPLAY_STATE, PROTOCOL_RUNNING
from mock_dropbot_controller.consts import (
    MOCK_CHANGE_SIM_SETTINGS,  # noqa: F401  # re-exported
    MOCK_SIMULATE_CHIP_INSERT,  # noqa: F401  # re-exported
    MOCK_SIMULATE_CONNECT,  # noqa: F401  # re-exported
    MOCK_SIMULATE_DISCONNECT,  # noqa: F401  # re-exported
    MOCK_SIMULATE_HALT,  # noqa: F401  # re-exported
    MOCK_SIMULATE_SHORTS,  # noqa: F401  # re-exported
)

PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

listener_name = f"{PKG}_listener"

ACTOR_TOPIC_DICT = {
    listener_name: [
        "dropbot/signals/#",
        "hardware/signals/#",
        "mock_dropbot/signals/#",
        PROTOCOL_RUNNING,
        PROTOCOL_GRID_DISPLAY_STATE,
    ]
}

#: Help > Tutorials page, built from resources/practise_without_dropbot.src.html.
PRACTISE_WITHOUT_DROPBOT_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "practise_without_dropbot.html"
)
