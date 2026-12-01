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

# Third-party imports.
from redis.exceptions import ConnectionError as RedisConnectionError

# Microdrop utils imports.
from microdrop_utils.remote_join_keys import (
    JOIN_LEASE_KEY,
    LEASE_QUEUE_FIELD,
    parse_holder_value,
)

# Local imports.
from ..consts import ROLE_HOST
from ..services.join_status_poller import JoinStatusPoller


class FakePortable:
    """The lease key and the atomic drop the poller asks for."""

    def __init__(self):
        self.keys = {}
        self.dropped = []
        self.down = False

    def drop(self, broker, router_data, queue):
        if self.down:
            raise RedisConnectionError("refused")

        lease = parse_holder_value(self.keys.get(JOIN_LEASE_KEY))

        if lease.get(LEASE_QUEUE_FIELD) == queue:
            return False

        self.dropped.append(queue)

        return True


def lease(queue):
    return json.dumps({"host": "laptop", LEASE_QUEUE_FIELD: queue})


def poller_on(portable):
    return JoinStatusPoller(role=ROLE_HOST, drop_queue=portable.drop)


def test_a_lapsed_lease_drops_its_queue_once():
    portable = FakePortable()
    poller = poller_on(portable)

    poller._drop_lapsed_lease_queue(lease("_a"))
    poller._drop_lapsed_lease_queue(lease("_a"))
    poller._drop_lapsed_lease_queue(None)
    poller._drop_lapsed_lease_queue(None)

    assert portable.dropped == ["_a"]


def test_a_lease_claimed_back_meanwhile_keeps_its_queue():
    portable = FakePortable()
    poller = poller_on(portable)

    poller._drop_lapsed_lease_queue(lease("_a"))
    portable.keys[JOIN_LEASE_KEY] = lease("_a")
    poller._drop_lapsed_lease_queue(None)

    assert portable.dropped == []
    assert poller._lease_queue == "_a"


def test_a_lease_taken_over_drops_the_old_queue():
    portable = FakePortable()
    poller = poller_on(portable)

    poller._drop_lapsed_lease_queue(lease("_a"))
    portable.keys[JOIN_LEASE_KEY] = lease("_b")
    poller._drop_lapsed_lease_queue(lease("_b"))

    assert portable.dropped == ["_a"]


def test_a_failed_drop_is_tried_again():
    portable = FakePortable()
    poller = poller_on(portable)

    poller._drop_lapsed_lease_queue(lease("_a"))
    portable.down = True
    poller._drop_lapsed_lease_queue(None)

    assert portable.dropped == []

    portable.down = False
    poller._drop_lapsed_lease_queue(None)
    poller._drop_lapsed_lease_queue(None)

    assert portable.dropped == ["_a"]
