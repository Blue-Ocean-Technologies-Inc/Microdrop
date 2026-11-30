# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Which queues a process's Dramatiq worker consumes."""

# Microdrop utils imports.
from microdrop_utils import broker_server_helpers
from microdrop_utils.listener_queue import (
    LISTENER_QUEUE_PREFIX,
    SESSION_LISTENER_QUEUE,
)


def test_a_process_on_its_own_redis_consumes_every_declared_queue(monkeypatch):
    monkeypatch.setattr(broker_server_helpers, "is_joined_remote", lambda: False)

    assert broker_server_helpers.consumed_queues() is None


def test_a_joined_process_consumes_only_its_listener_queue(monkeypatch):
    monkeypatch.setattr(broker_server_helpers, "is_joined_remote", lambda: True)

    queues = broker_server_helpers.consumed_queues()

    assert queues == {SESSION_LISTENER_QUEUE}
    assert "default" not in queues


def test_the_listener_queue_is_a_per_process_queue():
    assert SESSION_LISTENER_QUEUE.startswith(LISTENER_QUEUE_PREFIX)
    assert SESSION_LISTENER_QUEUE != LISTENER_QUEUE_PREFIX
