# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Route a listener actor's topics only once this process declares it.

A route sends the actor's messages to this process's listener queue, and
the worker consuming that queue dead-letters a message for an actor this
process has not declared (``ActorNotFound``). Listener actors are declared
when their plugin starts or later still (a dock pane, a deferred plugin),
while a sibling or joined process may already be publishing; so a route
reaches the shared subscriber map only once its actor exists here.
"""

# Standard library imports.
import threading
from collections import defaultdict

# Third-party imports.
from dramatiq import Middleware
from redis.exceptions import RedisError

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ActorRoutesMiddleware(Middleware):
    """Hold each listener actor's routes until the broker declares it."""

    def __init__(self, broker, router_data):
        self.broker = broker
        self.router_data = router_data

        #: Actor name -> topics waiting for that actor's declaration.
        self._pending = defaultdict(list)

        # Held across the declared check and the pending update: an actor
        # can be declared on any thread, and must not slip between the two.
        self._lock = threading.Lock()

    def add_routes(self, actor_name, topics):
        """Subscribe ``actor_name`` to ``topics`` now if it is declared,
        otherwise as soon as it is.

        Returns
        -------
        bool
            False when the subscriber map could not be written.
        """

        with self._lock:
            if actor_name in self.broker.actors:
                return self._subscribe(actor_name, topics)

            self._pending[actor_name].extend(topics)

        logger.debug(f"router routes for {actor_name} wait for its actor: {topics}")

        return True

    def remove_routes(self, actor_name, topics):
        """Forget the pending ones of ``topics``.

        Returns
        -------
        list of str
            The topics already in the subscriber map, for the caller to
            unsubscribe.
        """
        routed = []

        with self._lock:
            pending = self._pending.get(actor_name, [])

            for topic in topics:
                if topic in pending:
                    pending.remove(topic)

                else:
                    routed.append(topic)

            if not pending:
                self._pending.pop(actor_name, None)

        return routed

    def after_declare_actor(self, broker, actor):
        with self._lock:
            topics = self._pending.pop(actor.actor_name, [])

            if topics:
                self._subscribe(actor.actor_name, topics)

    def _subscribe(self, actor_name, topics):
        """Return whether every one of ``topics`` reached the map."""

        try:
            for topic in topics:
                self.router_data.add_subscriber_to_topic(topic, actor_name)

        except RedisError as error:
            logger.error(f"router could not subscribe {actor_name}: {error}")

            return False

        logger.debug(f"router subscribed {actor_name} to {topics}")

        return True
