# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The router restores this process after a join relink, or says it could
not."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
from redis.exceptions import ConnectionError as RedisConnectionError

# Enthought library imports.
from traits.api import HasTraits, Instance, List, observe

# Microdrop utils imports.
from microdrop_utils.remote_join import JoinLink

# Local imports.
from .. import plugin as router_plugin

QUEUE = "_ours"


class FakeBroker:
    def __init__(self):
        self.flushed = []
        self.down = False

    def flush(self, queue):
        if self.down:
            raise RedisConnectionError("refused")

        self.flushed.append(queue)


class LinkEvents(HasTraits):
    """Keeps what the router told the supervisor and the resync."""

    link = Instance(JoinLink)

    failures = List()

    resubscribed = List()

    @observe("link:restore_failed")
    def _failed(self, event):
        self.failures.append(event.new)

    @observe("link:resubscribed")
    def _resubscribed(self, event):
        self.resubscribed.append(True)


def restore(monkeypatch, routes_lost, backlog_stale, broker, routed=True):
    """Run the router's relink handler on fakes; return the link's events."""
    monkeypatch.setattr(router_plugin.dramatiq, "get_broker", lambda: broker)

    link = JoinLink(backlog_stale=backlog_stale)
    events = LinkEvents(link=link)
    router = SimpleNamespace(
        heartbeat=SimpleNamespace(write_key=lambda: None),
        listener_queue=QUEUE,
        joined=SimpleNamespace(link=link),
        actor_topic_routing=[{"listener": ["a/b"]}],
        _update_router_subscriptions=lambda added, removed: routed,
    )

    router_plugin.MessageRouterPlugin._resubscribe_after_relink(
        router, SimpleNamespace(new=routes_lost)
    )

    return events


def test_a_blip_keeps_the_backlog(monkeypatch):
    broker = FakeBroker()
    events = restore(monkeypatch, routes_lost=False, backlog_stale=False, broker=broker)

    assert broker.flushed == []
    assert events.resubscribed == [True]


def test_a_stale_backlog_is_emptied(monkeypatch):
    broker = FakeBroker()
    events = restore(monkeypatch, routes_lost=True, backlog_stale=True, broker=broker)

    assert broker.flushed == [QUEUE]
    assert events.resubscribed == [True]


def test_routes_not_registered_again_fail_the_restore(monkeypatch):
    events = restore(
        monkeypatch,
        routes_lost=True,
        backlog_stale=True,
        broker=FakeBroker(),
        routed=False,
    )

    assert len(events.failures) == 1
    assert events.resubscribed == []


def test_a_redis_error_fails_the_restore(monkeypatch):
    broker = FakeBroker()
    broker.down = True
    events = restore(monkeypatch, routes_lost=False, backlog_stale=True, broker=broker)

    assert events.failures == ["router: refused"]
    assert events.resubscribed == []
