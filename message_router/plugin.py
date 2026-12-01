# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import uuid

# Third-party imports.
import dramatiq
from redis.exceptions import RedisError

# Enthought library imports.
from envisage.api import ExtensionPoint, Plugin
from traits.api import Dict, Instance, List, Str, observe, on_trait_change

# Microdrop package imports.
from notifications.consts import (
    LOG_RECORDED_EXTRA,
    SEVERITY_WARNING,
    notification_publisher,
)

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import remove_middleware_from_dramatiq_broker
from microdrop_utils.dramatiq_pub_sub_helpers import MessageRouterActor
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE
from microdrop_utils.remote_join import JoinedRemote, is_joined_remote, joined_remote
from microdrop_utils.remote_join_keys import (
    APP_EPOCH_KEY,
    JOIN_LEASE_KEY,
    parse_holder_value,
)
from microdrop_utils.session_heartbeat import (
    SessionHeartbeat,
    session_owner,
    sibling_queues_sharing_actors,
    sweep_dead_listener_queues,
)

# Local imports.
from .actor_routes import ActorRoutesMiddleware
from .consts import ACTOR_TOPIC_ROUTES, PKG, PKG_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# remove prometheus metrics for now
remove_middleware_from_dramatiq_broker(
    middleware_name="dramatiq.middleware.prometheus", broker=dramatiq.get_broker()
)


class MessageRouterPlugin(Plugin):
    id = PKG + ".plugin"
    name = f"{PKG_name} Plugin"
    router_actor = Instance(MessageRouterActor)

    #: Advertises this process's listener queue as alive, so the startup
    #: sweep of a sibling process leaves it alone.
    heartbeat = Instance(SessionHeartbeat)

    #: Holds each listener actor's routes until this process declares it.
    routes_middleware = Instance(ActorRoutesMiddleware)

    listener_queue = SESSION_LISTENER_QUEUE

    #: The portable this process joined; None on its own Redis.
    joined = Instance(JoinedRemote)

    # This tells us that the plugin offers the 'greetings' extension point,
    # and that plugins that want to contribute to it must each provide a list
    # of strings (Str).
    actor_topic_routing = ExtensionPoint(
        List(Dict(Str, List)),
        id=ACTOR_TOPIC_ROUTES,
        desc="actor topic routing information: keys should be different "
        "actors. And values for each are a list of topics that it acts upon",
    )

    def _router_actor_default(self):
        """Trait initializer for pubsub actor"""
        return MessageRouterActor(listener_queue=self.listener_queue)

    def _heartbeat_default(self):
        return SessionHeartbeat(
            redis_client=dramatiq.get_broker().client,
            listener_queue=self.listener_queue,
        )

    def _routes_middleware_default(self):
        return ActorRoutesMiddleware(
            broker=dramatiq.get_broker(),
            router_data=self.router_actor.message_router_data,
        )

    def start(self):
        self.joined = joined_remote()

        # Wire the registry's extension-point listeners to this plugin's
        # traits so the handlers below fire when contributions change at
        # runtime. Opt-in (envisage never calls it for you), and only
        # possible here: the registry is reachable once the plugin is
        # attached to the application, not at construction.
        self.connect_extension_point_traits()

        # Heartbeat, then sweep, then register. A sibling process sharing
        # this Redis writes its heartbeat before its pairs reach the map, so
        # a sibling starting alongside us is never mistaken for a dead one.
        self.heartbeat.start()

        try:
            sweep_dead_listener_queues(
                broker=dramatiq.get_broker(),
                router_data=self.router_actor.message_router_data,
                own_queue=self.listener_queue,
            )
        except RedisError:
            # Housekeeping must never stop the instrument from starting.
            logger.exception(
                "startup sweep of dead listener queues failed; continuing without it"
            )

        dramatiq.get_broker().add_middleware(self.routes_middleware)

        # assign topics to actors when plugin starts
        self._update_router_subscriptions(added=self.actor_topic_routing, removed=[])

    def stop(self):
        """Withdraw this session's subscriptions and drop its listener queue.

        The subscriber map lives in Redis and outlives the process: any
        (actor, queue) pair left behind keeps receiving every routed
        message into a queue nobody consumes, so it grows without bound.
        """
        self._update_router_subscriptions(added=[], removed=self.actor_topic_routing)

        broker = dramatiq.get_broker()

        if self.routes_middleware in broker.middleware:
            broker.middleware.remove(self.routes_middleware)

        broker.flush(self.listener_queue)
        logger.info(f"router listener queue {self.listener_queue} dropped")

        self.heartbeat.stop()

    @observe("application:started")
    def _set_app_epoch(self, event):
        """Mark this MicroDrop's start for a computer joined to it: its Redis
        keeps nothing across a restart, so a new epoch tells that computer
        its routes are gone."""

        if is_joined_remote():
            return

        epoch = uuid.uuid4().hex

        try:
            dramatiq.get_broker().client.set(APP_EPOCH_KEY, epoch)

        except RedisError as error:
            logger.warning(f"app epoch not set: {error}")

            return

        logger.info(f"app epoch set: {epoch}")

    @observe("joined:link:relinked")
    def _resubscribe_after_relink(self, event):
        """Empty this process's listener queue when its backlog is stale and,
        when the portable dropped them, put its routes back; then say the
        state can be asked for.

        Runs on the join supervisor's thread. A backlog stale once the state
        is asked for again is not replayed; a short blip's is. Any failure
        hands the link back to the supervisor, whose next relink restores
        everything.
        """
        routes_lost = event.new
        link = self.joined.link
        broker = dramatiq.get_broker()

        try:
            # Before the routes: a portable starting up sweeps the listener
            # queues without a heartbeat.
            self.heartbeat.write_key()

            if link.backlog_stale:
                broker.flush(self.listener_queue)

            routed = not routes_lost or self._update_router_subscriptions(
                added=self.actor_topic_routing, removed=[]
            )

        except RedisError as error:
            logger.warning(f"router not restored after the relink: {error}")
            link.restore_failed = f"router: {error}"

            return

        if not routed:
            logger.warning("router routes not all registered again after the relink")
            link.restore_failed = "router: routes not registered again"

            return

        emptied = f"; queue {self.listener_queue} emptied" if link.backlog_stale else ""
        rerouted = "; routes registered again" if routes_lost else ""

        logger.info(f"router restored after the relink{emptied}{rerouted}")
        link.resubscribed = True

    @observe("application:started")
    def _warn_if_another_instance_shares_redis(self, event):
        """Warn when a live sibling session plays this process's role.

        Checked once every plugin has started, so the notifications
        listener exists to show the warning. A sibling subscribing the same
        listener actors receives the same requests and signals as this
        process, and competes with it for the DropBot. A remote join shares
        the Redis on purpose: the joined GUI never warns, and its host does
        not warn about the computer holding its join lease.
        """

        if is_joined_remote():
            return

        own_actor_names = {
            actor_name
            for actor_topics_routes in self.actor_topic_routing
            for actor_name in actor_topics_routes
        }

        try:
            shared = sibling_queues_sharing_actors(
                self.router_actor.message_router_data.topic_subscriber_map,
                own_queue=self.listener_queue,
                own_actor_names=own_actor_names,
            )
            client = dramatiq.get_broker().client
            owners = [session_owner(client, queue) for queue in sorted(shared)]
            lease = parse_holder_value(client.get(JOIN_LEASE_KEY))
        except RedisError:
            logger.exception("check for another MicroDrop instance failed")

            return

        joined_owner = f"{lease.get('host')}:{lease.get('pid')}" if lease else None

        # An expired heartbeat is a crashed session, not a running one.
        owners = [owner for owner in owners if owner not in (None, joined_owner)]

        if not owners:
            return

        detail = (
            f"Another MicroDrop instance ({', '.join(owners)}, as host:PID) is "
            f"connected to the same Redis server. Both receive the same "
            f"requests and signals and compete for the DropBot, so commands "
            f"such as a self-test Cancel can reach the wrong instance. Close "
            f"one of them."
        )
        logger.warning(detail, extra=LOG_RECORDED_EXTRA)

        notification_publisher.publish(
            {
                "title": "Another MicroDrop instance is running",
                "detail": detail,
                "severity": SEVERITY_WARNING,
                "category": "hardware",
                "source": PKG,
                "needs_attention": True,
            }
        )

    def _update_router_subscriptions(self, added, removed):
        """Apply contribution deltas to the router's topic->subscriber map.

        Removals run first so a wholesale reassignment (old list removed,
        new list added in one event) keeps any (actor, topic) pair common
        to both — the other order would strip the freshly re-added pair.

        Returns
        -------
        bool
            False when an added route could not reach the subscriber map.
        """
        data = self.router_actor.message_router_data

        for actor_topics_routes in removed:
            for actor_name, topics_list in actor_topics_routes.items():
                routed = self.routes_middleware.remove_routes(actor_name, topics_list)

                for topic in routed:
                    try:
                        data.remove_subscriber_from_topic(topic, actor_name)
                        logger.debug(f"router unsubscribed {actor_name} from {topic}")
                    except (KeyError, ValueError):
                        # Two contributions can declare the same (actor,
                        # topic) pair; the flat map holds it once, so the
                        # second removal finds nothing. Not an error.
                        logger.warning(
                            f"router unsubscribe skipped: "
                            f"{actor_name} not subscribed to {topic}"
                        )

        subscribed = [
            self.routes_middleware.add_routes(actor_name, topics_list)
            for actor_topics_routes in added
            for actor_name, topics_list in actor_topics_routes.items()
        ]

        return all(subscribed)

    @on_trait_change("actor_topic_routing_items")
    def _on_actor_topic_routing_items_changed(self, event):
        """A contribution changed while the app is running.

        Plugin-driven changes (a contributing plugin mutating OR
        reassigning its contribution trait, plugins added/removed from
        the manager) always carry an index, which ExtensionPoint.connect
        surfaces as this synthetic "<name>_items" property event. No
        real ``actor_topic_routing_items`` trait exists, so the
        string-matched on_trait_change must bind it — observe() rejects
        unknown names. ``event`` is the ExtensionPointChangedEvent.
        """
        logger.info(
            f"actor topic routing changed: added={event.added}, "
            f"removed={event.removed}, index={event.index}"
        )
        self._update_router_subscriptions(event.added, event.removed)

    @observe("actor_topic_routing")
    def _on_actor_topic_routing_changed(self, event):
        """Index-less wholesale replacement of the extension point
        (registry.set_extensions) — never fired for plugin contribution
        changes; covered for completeness. The connect listener delivers
        removed contributions as ``event.old`` and added as ``event.new``.
        """
        logger.info(
            f"actor topic routing replaced: removed={event.old}, added={event.new}"
        )
        self._update_router_subscriptions(added=event.new, removed=event.old)
