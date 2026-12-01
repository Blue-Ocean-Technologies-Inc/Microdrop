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
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

# Third-party imports.
from dramatiq import Worker, get_broker, set_broker
from dramatiq.brokers.redis import RedisBroker
from dramatiq.middleware import CurrentMessage
from redis.exceptions import ConnectionError as RedisConnectionError

# Microdrop utils imports.
from microdrop_utils.child_process_lifetime import (
    kill_child_with_parent,
    parent_death_preexec_fn,
)
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE
from microdrop_utils.redis_manager import rebind_redis_hash_proxies
from microdrop_utils.remote_join import is_joined_remote, joined_host_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# Redis settings — loaded from the project-level redis_settings.json.
# This file is gitignored (host-specific config). Copy redis_settings.example.json
# to redis_settings.json and edit to match your environment.
# Falls back to 127.0.0.1:6379 if the file is missing.
# ---------------------------------------------------------------------------
_REDIS_SETTINGS_PATH = Path(__file__).resolve().parent.parent / "redis_settings.json"


def load_redis_settings() -> dict:
    """
    Load Redis host/port from the project-level redis_settings.json.

    Returns:
        dict with 'host' and 'port' keys.
    """
    defaults = {"host": "127.0.0.1", "port": 6379}
    try:
        with open(_REDIS_SETTINGS_PATH) as f:
            return {**defaults, **json.load(f)}
    except (FileNotFoundError, json.JSONDecodeError):
        return defaults


settings = load_redis_settings()

#: The Redis server this process talks to: redis_settings.json, unless
#: set_redis_endpoint() pointed the process elsewhere. Read them at call
#: time (``broker_server_helpers.REDIS_PORT``), never as an import-time copy.
REDIS_HOST = settings["host"]
REDIS_PORT = settings["port"]

# ---------------------------------------------------------------------------
# Dramatiq worker settings — loaded from the project-level
# dramatiq_settings.json (gitignored host-specific config, like
# redis_settings.json). Copy dramatiq_settings.example.json to
# dramatiq_settings.json and edit; falls back to the defaults below.
# ---------------------------------------------------------------------------
_DRAMATIQ_SETTINGS_PATH = (
    Path(__file__).resolve().parent.parent / "dramatiq_settings.json"
)

DEFAULT_WORKER_THREADS = 4
DEFAULT_WORKER_TIMEOUT_MS = 100


def load_dramatiq_worker_settings() -> dict:
    """
    Load Dramatiq worker kwargs from the project-level dramatiq_settings.json.

    worker_threads (int): The number of worker threads to spawn.
    worker_timeout (int): The number of milliseconds workers should wake up
        after if the queue is idle.

    Returns:
        dict with 'worker_threads' and 'worker_timeout' keys, falling back to
        the defaults above when the file is missing or lacks the keys.
    """
    defaults = {
        "worker_threads": DEFAULT_WORKER_THREADS,
        "worker_timeout": DEFAULT_WORKER_TIMEOUT_MS,
    }
    try:
        with open(_DRAMATIQ_SETTINGS_PATH) as f:
            loaded = {**defaults, **json.load(f)}
    except (FileNotFoundError, json.JSONDecodeError):
        loaded = defaults
    return {
        "worker_threads": int(loaded["worker_threads"]),
        "worker_timeout": int(loaded["worker_timeout"]),
    }


def redis_endpoint(host=None, port=None):
    """Return ``(host, port)``, each falling back to this process's endpoint."""
    return (
        REDIS_HOST if host is None else host,
        REDIS_PORT if port is None else port,
    )


def set_redis_endpoint(host, port):
    """Point every Redis client of this process at ``host:port``.

    Updates the endpoint the helpers here default to and installs a new
    global broker on it. Actors bind to the broker that is global when they
    are declared, and the shared app-globals proxies keep the client they
    were built with, so both already made are moved onto the new broker.
    Call it before the workers start.
    """
    global REDIS_HOST, REDIS_PORT

    REDIS_HOST, REDIS_PORT = host, port
    logger.info(f"Redis endpoint for this process: {host}:{port}")

    old_broker = get_broker()
    endpoint = configure_dramatiq_broker()
    new_broker = get_broker()

    for actor_name in old_broker.get_declared_actors():
        actor = old_broker.get_actor(actor_name)
        actor.broker = new_broker
        new_broker.declare_actor(actor)

    rebind_redis_hash_proxies(new_broker.client)

    # Nothing uses the old broker's connections any more.
    try:
        old_broker.close()
        old_broker.client.close()

    except Exception:
        logger.warning("Could not close the previous Redis broker", exc_info=True)

    return endpoint


def configure_dramatiq_broker(host=None, port=None):
    """
    Configure the global Dramatiq RedisBroker on this process's endpoint.

    This MUST be called before any other module calls dramatiq.get_broker().
    """
    host, port = redis_endpoint(host, port)
    url = f"redis://{host}:{port}/0"
    set_broker(RedisBroker(url=url))
    return host, port, url


def is_redis_running(host=None, port=None) -> bool:
    """Instantly checks if the Redis port is open and accepting connections."""
    host, port = redis_endpoint(host, port)

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        # 10 millisecond timeout for instant feedback
        s.settimeout(0.01)
        try:
            s.connect((host, port))
            return True
        except OSError:
            # Catch ConnectionRefusedError or TimeoutError
            return False


def start_redis_server(
    timeout: float = 3.0, host=None, port=None
) -> Optional[subprocess.Popen]:
    """
    Starts the Redis server using the local redis.conf file.

    Args:
        timeout: Maximum time in seconds to wait for the server to start.
        host: Network interface for redis-server to bind to.
        port: Port for redis-server to listen on.

    Returns:
        The subprocess.Popen instance if a new server was started,
        or None if it was already running or failed to start.
    """
    host, port = redis_endpoint(host, port)

    if is_redis_running(host=host, port=port):
        print("Redis server is already running.")
        return None

    # 1. Robust path construction
    conf_path = os.path.join(os.path.dirname(__file__), "redis.conf")

    # 2. Handle missing executable gracefully
    try:
        print(f"Trying to start redis server process on {host}:{port}")
        process = subprocess.Popen(
            [
                "redis-server",
                conf_path,
                "--port",
                str(port),
                "--bind",
                host,
            ],
            preexec_fn=parent_death_preexec_fn(),
        )
    except FileNotFoundError:
        print("FAILURE: Failed to start: 'redis-server' executable not found in PATH.")
        return None

    # A crash or kill -9 skips stop_redis_server; without this the orphaned
    # server outlives us and the next launch finds it running but unowned.
    kill_child_with_parent(process)

    print("Waiting for Redis server to start...")

    # 3. Accurate time tracking using monotonic clock
    start_time = time.monotonic()

    while not is_redis_running(host=host, port=port):
        # 4. Fail fast if the process crashed immediately (e.g., bad config)
        if process.poll() is not None:
            print(
                "Redis server process terminated unexpectedly with code "
                f"{process.returncode}."
            )
            return process

        # Check against actual elapsed time
        if time.monotonic() - start_time > timeout:
            print(f"Timeout after {timeout} seconds waiting for redis server start.")
            process.terminate()
            return process

        time.sleep(0.01)

    print("Redis server is running.")
    return process


def stop_redis_server(process):
    """Stop the Redis server."""
    if process is None:
        print(
            "Redis server is not running, or was not started by this process, "
            "cannot stop it."
        )
        return
    else:
        try:
            process.terminate()
            print("Redis server stopped.")
        except Exception as e:
            print(f"Failed to stop Redis server: {e}")


def remove_middleware_from_dramatiq_broker(
    middleware_name: str, broker: "dramatiq.broker.Broker"
):
    # Remove Prometheus middleware if it exists
    broker.middleware[:] = [
        m for m in broker.middleware if m.__module__ != middleware_name
    ]


def consumed_queues():
    """Return the queues this process's worker consumes; None for all declared.

    A joined GUI shares the other machine's Redis, whose ``"default"`` queue
    carries messages for that machine's router and actors: consuming it
    would take them away from it, and dead-letter those for actors the GUI
    does not run. The router fans everything the GUI subscribes to out to
    its own listener queue, so that queue is the only one it consumes.
    """
    if is_joined_remote():
        return {SESSION_LISTENER_QUEUE}

    return None


def start_workers(**kwargs) -> "dramatiq.worker.Worker":
    """
    A startup routine for apps that make use of dramatiq.
    """

    BROKER = get_broker()

    # Add the CurrentMessage middleware so you we can inspect the timestamp
    BROKER.add_middleware(CurrentMessage())

    # Flush any old messages, start the worker, then run your app logic.
    # A joined process shares the other machine's live queues: keep them.
    if is_joined_remote():
        logger.info(f"Joined {joined_host_name()}: not flushing its Dramatiq queues")

    else:
        BROKER.flush_all()

    worker = Worker(broker=BROKER, queues=consumed_queues(), **kwargs)
    worker.start()

    return worker


@contextmanager
def redis_server_context(host=None, port=None, timeout: float = 3.0):
    """
    Context manager for apps that make use of a redis server.

    Args:
        host: Redis server host address (default: this process's endpoint).
        port: Redis server port (default: this process's endpoint).
        timeout: Maximum time in seconds to wait for the server to start.
    """
    process = None
    try:
        process = start_redis_server(timeout=timeout, host=host, port=port)

        yield  # This is where the main logic will execute within the context

    finally:
        # Shutdown routine
        stop_redis_server(process)


@contextmanager
def dramatiq_workers_context(**kwargs):
    """
    Context manager for apps that make use of dramatiq. They need the workers to exist.
    """
    remove_middleware_from_dramatiq_broker(
        middleware_name="dramatiq.middleware.prometheus", broker=get_broker()
    )

    # Outside the try: if the workers never start (e.g. Redis is not
    # running), that error propagates as-is — there is no worker to stop.
    try:
        worker = start_workers(**kwargs)
    except RedisConnectionError:
        logger.warning(
            f"Cannot reach the Redis server at {REDIS_HOST}:{REDIS_PORT} — is it "
            "running? Start a Redis server on that address, then start this "
            "again."
        )
        raise

    try:
        yield worker  # This is where the main logic will execute within the context
    finally:
        worker.stop()


# Example usage
if __name__ == "__main__":
    import dramatiq

    from microdrop_utils.dramatiq_pub_sub_helpers import (
        MessageRouterActor,
        publish_message,
    )

    def example_app_routine():
        # Given that I have a database
        database = {}

        @dramatiq.actor
        def put(message, topic):
            database[topic] = message

        test_topic = "test_topic"
        test_message = "test_message"
        # after declaring the actor, I add it to the message router and ascribe
        # a topic to it that it will listen to.
        mra = MessageRouterActor()
        mra.message_router_data.add_subscriber_to_topic(
            topic=test_topic, subscribing_actor_name="put"
        )
        # Now I publish a message to the message router actor to the test topic
        # for triggering it.
        publish_message(test_message, test_topic, "message_router_actor")
        publish_message(message="test", topic="test")
        while True:
            if test_topic in database:
                print(
                    f"Message: {database[test_topic]} successfully published on "
                    f"topic {test_topic}"
                )
                exit(0)

    with redis_server_context(), dramatiq_workers_context():
        example_app_routine()
