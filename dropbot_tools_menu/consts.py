# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Third-party imports.
from pydantic import BaseModel

# Microdrop package imports.
from dropbot_controller.consts import (
    CHIP_INSERTED,
    DROPBOT_DISCONNECTED,
    SELF_TEST_FINISHED,
    SELF_TEST_PREFLIGHT_UPDATED,
    SELF_TEST_PROGRESS,
    SELF_TEST_RESULT,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

#: Open the DropBot self-test window, as Tools > Dropbot > Self Tests...
#: does; the user starts the run there. Handled on the frontend by this
#: plugin; the self-test reminder's "Open self tests" publishes it.
RUN_SELF_TESTS_REQUEST = "ui/dropbot_tools_menu/run_self_tests"


#: How to load the test board, with its revisions and parts.
TEST_BOARD_DOCS_URL = (
    "https://github.com/sci-bots/dropbot-v3/wiki/DropBot-Test-Board"
    "#loading-dropbot-test-board"
)


class RunSelfTestsRequest(BaseModel):
    """Open the self-test window, as the Tools menu does. No fields."""


run_self_tests_request_publisher = ValidatedTopicPublisher(
    topic=RUN_SELF_TESTS_REQUEST, validator_class=RunSelfTestsRequest
)

#: The self-test window's plugin-lifetime listener (its model outlives the
#: window, so reopening it mid-run or after a run still shows the state).
SELF_TEST_LISTENER = f"{PKG}_self_tests_listener"

# Topics this plugin wants some actors to subscribe to:
ACTOR_TOPIC_DICT = {
    f"{PKG}_listener": [
        CHIP_INSERTED,
        DROPBOT_DISCONNECTED,
        RUN_SELF_TESTS_REQUEST,
    ],
    SELF_TEST_LISTENER: [
        SELF_TEST_PREFLIGHT_UPDATED,
        SELF_TEST_PROGRESS,
        SELF_TEST_RESULT,
        SELF_TEST_FINISHED,
    ],
}

# ---------------------------------------------------------------------------
# Self-test reminder (Needs attention)
# ---------------------------------------------------------------------------
#: A full self-test run older than this many days is stale. A constant for
#: now; a preference can replace it.
SELF_TEST_STALE_DAYS = 10

#: The reminder's card: one thread, updated in place (never run, stale,
#: gone), and one condition, resolved the moment a full run completes.
SELF_TEST_REMINDER_THREAD_ID = f"{PKG}.self_test_reminder"
SELF_TEST_REMINDER_CONDITION_ID = f"{PKG}.self_test_needed"

#: When the last full run completed, in the notifications data folder
#: (``notifications.consts.notifications_data_dir``); written only by this
#: plugin, the moment a run completes. One value for any board: the
#: frontend has no stable id for the connected DropBot.
SELF_TEST_STATE_FILENAME = "self_test.json"
SELF_TEST_LAST_RUN_KEY = "last_full_run_completed"
