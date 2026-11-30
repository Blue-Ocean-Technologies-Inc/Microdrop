# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Which process a message about local files belongs to."""

# Microdrop utils imports.
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE, is_other_process


def test_own_origin_is_this_process():
    assert not is_other_process(SESSION_LISTENER_QUEUE)


def test_empty_origin_names_no_process():
    assert not is_other_process("")


def test_another_queue_is_another_process():
    assert is_other_process("_another-session")
