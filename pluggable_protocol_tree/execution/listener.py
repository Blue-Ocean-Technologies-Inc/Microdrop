# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Dramatiq listener actor + active-step pointer.

The actor itself receives every message published on any topic the
plugin's start() method aggregated from contributed handlers'
wait_for_topics. It routes payloads into the active step's mailbox via
``route_to_active_step`` — the same function tests can call directly to
bypass Dramatiq.

Only one protocol runs at a time, so a single module-level pointer is
enough. set/clear are guarded by a lock so the listener thread and the
executor's main loop don't see a torn read on the pointer transition
between steps.
"""

# Standard library imports.
import threading
from typing import Optional

# Third-party imports.
import dramatiq

# Microdrop package imports.
from pluggable_protocol_tree.consts import EXECUTOR_LISTENER_NAME
from pluggable_protocol_tree.execution.step_context import StepContext

_active_step_ctx: Optional[StepContext] = None
_active_lock = threading.Lock()

#: ``next_message_event``'s waits: topic -> (payload, Event).
_awaited_messages = {}


def set_active_step(step_ctx: StepContext) -> None:
    """Called by the executor at the start of each step (before any
    hook runs)."""
    global _active_step_ctx
    with _active_lock:
        _active_step_ctx = step_ctx


def clear_active_step() -> None:
    """Called by the executor at the end of each step. Subsequent
    incoming messages on what *was* the step's topics are dropped
    silently until the next set_active_step()."""
    global _active_step_ctx
    with _active_lock:
        _active_step_ctx = None


def get_active_step() -> Optional[StepContext]:
    """For tests + the dramatiq actor."""
    with _active_lock:
        return _active_step_ctx


def next_message_event(topic, payload):
    """Return an Event set when ``payload`` next arrives on ``topic``, a step
    active or not. A later call for the topic replaces it."""
    event = threading.Event()

    with _active_lock:
        _awaited_messages[topic] = (payload, event)

    return event


def _release_awaited(topic, payload):
    with _active_lock:
        awaited, event = _awaited_messages.get(topic, (None, None))

        if event is None or awaited != payload:
            return

        del _awaited_messages[topic]

    event.set()


def warm_broker_connection() -> None:
    """Touch the Dramatiq broker so the first publish_message during a
    step doesn't pay first-connection latency.

    The first call to ``broker.enqueue(...)`` against a RedisBroker
    establishes the underlying TCP connection and pulls in middleware —
    we've measured ~2 seconds on the first call after process start.
    Subsequent calls reuse the connection (microseconds). Doing a cheap
    ``client.ping()`` here at protocol start hides that from the first
    step's measured duration.

    Best-effort — silently skips if no broker is configured, the broker
    doesn't expose a client (e.g. StubBroker), or the ping itself
    fails. The first real publish will pay the cost in those cases.
    """
    try:
        broker = dramatiq.get_broker()
        client = getattr(broker, "client", None)
        if client is not None and hasattr(client, "ping"):
            client.ping()
    except Exception:
        pass


def route_to_active_step(topic: str, payload) -> None:
    """Deposit a payload into the active step's mailbox for ``topic``.
    Drops silently if no protocol is running, or if the active step
    didn't pre-open a mailbox for ``topic``.

    Direct entry point for both the dramatiq actor and unit tests.
    """
    _release_awaited(topic, payload)
    ctx = get_active_step()
    if ctx is None:
        return
    ctx.deposit(topic, payload)


@dramatiq.actor(actor_name=EXECUTOR_LISTENER_NAME, queue_name="default")
def executor_listener(message: str, topic: str, timestamp: float = None) -> None:
    """Receives every message routed by message_router_actor on any
    topic the plugin aggregated from contributed handlers'
    wait_for_topics. Signature mirrors the project's message-router
    contract: ``(message, topic, timestamp)`` — see
    DramatiqControllerBase._listener_actor_default for reference.

    The payload is whatever ``publish_message(message=..., topic=...)``
    sent, after str()-conversion via TimestampedMessage. Handlers that
    publish JSON-encoded dicts json.loads() the result on the
    receiving side.
    """
    route_to_active_step(topic, message)
