# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Routes reach the subscriber map only once their actor is declared."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
from redis.exceptions import ConnectionError as RedisConnectionError

# Local imports.
from ..actor_routes import ActorRoutesMiddleware


class _RouterData:
    def __init__(self):
        self.pairs = []
        self.down = False

    def add_subscriber_to_topic(self, topic, actor_name):
        if self.down:
            raise RedisConnectionError("refused")

        if (topic, actor_name) not in self.pairs:
            self.pairs.append((topic, actor_name))


def _middleware(*declared):
    broker = SimpleNamespace(actors={name: object() for name in declared})

    return ActorRoutesMiddleware(broker=broker, router_data=_RouterData())


def _declare(middleware, actor_name):
    middleware.broker.actors[actor_name] = object()
    middleware.after_declare_actor(
        middleware.broker, SimpleNamespace(actor_name=actor_name)
    )


def test_a_declared_actor_is_routed_at_once():
    middleware = _middleware("pane_listener")

    middleware.add_routes("pane_listener", ["a/b", "a/c"])

    assert middleware.router_data.pairs == [
        ("a/b", "pane_listener"),
        ("a/c", "pane_listener"),
    ]


def test_an_undeclared_actor_is_routed_when_declared():
    middleware = _middleware()

    middleware.add_routes("pane_listener", ["a/b"])

    assert middleware.router_data.pairs == []

    _declare(middleware, "pane_listener")

    assert middleware.router_data.pairs == [("a/b", "pane_listener")]


def test_removing_pending_routes_leaves_nothing_to_unsubscribe():
    middleware = _middleware()
    middleware.add_routes("pane_listener", ["a/b"])

    routed = middleware.remove_routes("pane_listener", ["a/b"])
    _declare(middleware, "pane_listener")

    assert routed == []
    assert middleware.router_data.pairs == []


def test_removing_routed_topics_returns_them():
    middleware = _middleware("pane_listener")
    middleware.add_routes("pane_listener", ["a/b"])

    assert middleware.remove_routes("pane_listener", ["a/b"]) == ["a/b"]


def test_a_failed_subscribe_is_reported():
    middleware = _middleware("pane_listener")
    middleware.router_data.down = True

    assert not middleware.add_routes("pane_listener", ["a/b"])

    middleware.router_data.down = False

    assert middleware.add_routes("pane_listener", ["a/b"])
    assert middleware.add_routes("not_declared_yet", ["a/c"])
