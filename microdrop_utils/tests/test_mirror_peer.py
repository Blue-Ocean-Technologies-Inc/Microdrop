# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""MirrorPeerCheck: a joined laptop always has a peer, a host that cannot
be joined never reads Redis, and a portable reads the join lease at most
every MIRROR_PEER_LEASE_MAX_AGE_S. A fake Redis client; no Redis."""

# Third-party imports.
from redis.exceptions import ConnectionError as RedisConnectionError

# Microdrop utils imports.
from microdrop_utils.mirror_peer import MIRROR_PEER_LEASE_MAX_AGE_S, MirrorPeerCheck


class _FakeRedis:
    def __init__(self):
        self.lease = False
        self.reads = 0
        self.failing = False

    def exists(self, key):
        self.reads += 1

        if self.failing:
            raise RedisConnectionError("gone")

        return int(self.lease)


def _portable_check(redis, now):
    return MirrorPeerCheck(
        joined=lambda: False,
        joinable=lambda: True,
        client_factory=lambda: redis,
        clock=lambda: now[0],
    )


def test_joined_laptop_always_has_a_peer():
    check = MirrorPeerCheck(joined=lambda: True, client_factory=None)

    assert check.peer_present()


def test_host_that_cannot_be_joined_never_reads_redis():
    redis = _FakeRedis()
    check = MirrorPeerCheck(
        joined=lambda: False, joinable=lambda: False, client_factory=lambda: redis
    )

    assert not check.peer_present()
    assert redis.reads == 0


def test_portable_reads_the_lease_at_most_every_max_age():
    redis, now = _FakeRedis(), [100.0]
    check = _portable_check(redis, now)

    assert not check.peer_present()

    redis.lease = True

    assert not check.peer_present()
    assert redis.reads == 1

    now[0] += MIRROR_PEER_LEASE_MAX_AGE_S

    assert check.peer_present()
    assert redis.reads == 2


def test_a_peer_request_counts_as_a_lease_seen():
    redis, now = _FakeRedis(), [100.0]
    check = _portable_check(redis, now)

    assert not check.peer_present()

    check.note_peer()

    assert check.peer_present()
    assert redis.reads == 1


def test_unreadable_lease_counts_as_no_peer():
    redis, now = _FakeRedis(), [100.0]
    redis.failing = True

    assert not _portable_check(redis, now).peer_present()
