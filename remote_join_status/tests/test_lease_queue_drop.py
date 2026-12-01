# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portable drops the listener queue of a join lease that went."""

# Standard library imports.
import json

# Microdrop utils imports.
from microdrop_utils.remote_join_keys import JOIN_LEASE_KEY, LEASE_QUEUE_FIELD

# Local imports.
from ..consts import ROLE_HOST
from ..services.join_status_poller import JoinStatusPoller


class FakeRedis:
    def __init__(self):
        self.keys = {}

    def get(self, key):
        return self.keys.get(key)


def lease(queue):
    return json.dumps({"host": "laptop", LEASE_QUEUE_FIELD: queue})


def poller_dropping_into(dropped):
    return JoinStatusPoller(
        role=ROLE_HOST,
        drop_queue=lambda broker, router_data, queue: dropped.append(queue),
    )


def test_a_lapsed_lease_drops_its_queue_once():
    dropped = []
    poller = poller_dropping_into(dropped)
    client = FakeRedis()

    poller._drop_lapsed_lease_queue(client, lease("_a"))
    poller._drop_lapsed_lease_queue(client, lease("_a"))
    poller._drop_lapsed_lease_queue(client, None)
    poller._drop_lapsed_lease_queue(client, None)

    assert dropped == ["_a"]


def test_a_lease_claimed_back_meanwhile_keeps_its_queue():
    dropped = []
    poller = poller_dropping_into(dropped)
    client = FakeRedis()

    poller._drop_lapsed_lease_queue(client, lease("_a"))
    client.keys[JOIN_LEASE_KEY] = lease("_a")
    poller._drop_lapsed_lease_queue(client, None)

    assert dropped == []


def test_a_lease_taken_over_drops_the_old_queue():
    dropped = []
    poller = poller_dropping_into(dropped)
    client = FakeRedis()

    poller._drop_lapsed_lease_queue(client, lease("_a"))
    client.keys[JOIN_LEASE_KEY] = lease("_b")
    poller._drop_lapsed_lease_queue(client, lease("_b"))

    assert dropped == ["_a"]
