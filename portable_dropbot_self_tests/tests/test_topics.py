# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portable's literal topics are the ones the shared factories make, so
both descriptions of the contract stay one."""

# Third-party imports.
import pytest

# Microdrop package imports.
from self_test_hub import consts as hub_consts

# Local imports.
from .. import consts

PORTABLE_DEVICE = "portable_dropbot"


@pytest.mark.parametrize(
    "factory, topic",
    [
        (hub_consts.self_test_run_topic, consts.SELF_TEST_RUN),
        (hub_consts.self_test_abort_topic, consts.SELF_TEST_ABORT),
        (hub_consts.self_test_preflight_read_topic, consts.SELF_TEST_PREFLIGHT_READ),
        (
            hub_consts.self_test_preflight_updated_topic,
            consts.SELF_TEST_PREFLIGHT_UPDATED,
        ),
        (hub_consts.self_test_progress_topic, consts.SELF_TEST_PROGRESS),
        (hub_consts.self_test_result_topic, consts.SELF_TEST_RESULT),
        (hub_consts.self_test_finished_topic, consts.SELF_TEST_FINISHED),
    ],
)
def test_the_factories_make_the_portables_topics(factory, topic):
    assert factory(PORTABLE_DEVICE) == topic
