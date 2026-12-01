# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Latest-value UI state shared between frontends through Redis.

A mirrored piece of GUI state (the actuated electrodes, the loaded device,
a camera alignment, …) is one field of a Redis hash; every frontend on that
Redis reads and observes it. Plain Redis only, no Dramatiq: the values are
latest-value state, not commands, so a lost notification costs nothing as
long as the current value can be read again.

Keys
----
- ``MIRROR_STATE_KEY`` (``microdrop:mirror:state``) — a hash; each field
  holds the JSON ``{"version": int, "origin": str, "value": ...}``.
- ``MIRROR_CHANGED_CHANNEL`` (``microdrop:mirror:changed``) — a pub/sub
  channel; each write publishes ``{"field", "version", "origin"}`` on it.
- ``microdrop:blob:<sha256>`` — a binary blob too big for a field (a
  device SVG), referenced from a field by its sha256. No TTL: the writer
  that replaces a blob deletes it, after the field no longer references it.

Guarantees
----------
- A write is one Lua script: the field's version goes up by one, the entry
  is stored and the change published atomically, so versions of a field
  are totally ordered. With ``skip_unchanged`` an equal value writes and
  publishes nothing.
- An observer gets every field it observes once at start, and again after
  every reconnect, from one ``HGETALL``; between those it gets each newer
  version announced on the channel. A notification lost in between is
  therefore harmless, but an observer may skip intermediate versions.
- An observer never gets the values its own process wrote.
- A blob is replaced in three steps (``write_blob``): put the new blob,
  write the field referencing it, then delete the old blob. A failure
  between the steps leaves the old blob in place (at worst the new one is
  orphaned), never a field pointing at a deleted blob.
- Only Redis 3.0 commands (HGET, HSET, HGETALL, PUBLISH, SUBSCRIBE,
  EVALSHA/EVAL, GET, SET, DEL): the Windows environment ships Redis 3.0.

Origins and failures
--------------------
- ``origin`` defaults to ``host:pid``. A frontend and a backend living in
  one process share that default, so if both write and observe they must
  pass distinct origins, e.g. ``get_mirror_state(f"{host}:{pid}:backend")``,
  or each would drop the other's writes as its own.
- ``write`` and the blob calls run on the caller's thread: when Redis is
  unreachable they block up to the client timeouts (``MIRROR_REDIS_TIMEOUT_S``)
  and raise ``RedisError``. Callers decide whether to retry.
"""

# Standard library imports.
import hashlib
import json
import os
import socket
import threading
from collections import namedtuple

# Third-party imports.
from redis import Redis
from redis.exceptions import RedisError

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    Callable,
    Dict,
    Float,
    HasTraits,
    Instance,
    List,
    Str,
)

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import redis_endpoint

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The hash holding one field per mirrored piece of state.
MIRROR_STATE_KEY = "microdrop:mirror:state"

#: The channel every write announces its field and new version on.
MIRROR_CHANGED_CHANNEL = "microdrop:mirror:changed"

#: Prefix of the key holding a blob, followed by the blob's sha256.
MIRROR_BLOB_KEY_PREFIX = "microdrop:blob:"

#: Seconds a Redis call may block its caller, the GUI thread included.
MIRROR_REDIS_TIMEOUT_S = 1.0

#: Seconds the subscriber waits for a message before it looks for new
#: observers and for ``stop``.
MIRROR_POLL_S = 0.5

#: Bounds (s) of the doubling wait before the subscriber reconnects.
MIRROR_RETRY_MIN_S = 0.5
MIRROR_RETRY_MAX_S = 10.0

#: KEYS[1] the state hash. ARGV: field, field as JSON, origin as JSON,
#: value as canonical JSON, "1" to skip an unchanged value, the channel.
#: The entry is laid out here with the value last, so its JSON text is what
#: follows the first ``"value":`` (the origin before it is a JSON string,
#: whose inner quotes are escaped). Returns the new version, 0 if skipped.
WRITE_SCRIPT = """
local current = redis.call('HGET', KEYS[1], ARGV[1])
local version = 0

if current then
    version = tonumber(string.match(current, '^{"version":(%d+),')) or 0

    local _, value_start = string.find(current, '"value":', 1, true)

    if ARGV[5] == '1' and value_start
        and string.sub(current, value_start + 1, -2) == ARGV[4] then
        return 0
    end
end

version = version + 1

redis.call('HSET', KEYS[1], ARGV[1],
    '{"version":' .. version .. ',"origin":' .. ARGV[3]
    .. ',"value":' .. ARGV[4] .. '}')

redis.call('PUBLISH', ARGV[6],
    '{"field":' .. ARGV[2] .. ',"version":' .. version
    .. ',"origin":' .. ARGV[3] .. '}')

return version
"""

#: One field's current entry, as read from the hash.
MirrorEntry = namedtuple("MirrorEntry", "version origin value")


def mirror_blob_key(sha256):
    """Return the Redis key of the blob with digest ``sha256``."""
    return f"{MIRROR_BLOB_KEY_PREFIX}{sha256}"


def _canonical_json(value):
    """Equal values give equal text, so the script can compare them."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _text(raw):
    return raw.decode() if isinstance(raw, bytes) else raw


def _parse_entry(field, raw):
    """Return the ``MirrorEntry`` stored as ``raw``, ``None`` if malformed."""

    try:
        entry = json.loads(raw)

        return MirrorEntry(int(entry["version"]), entry["origin"], entry["value"])

    except (ValueError, TypeError, KeyError) as error:
        logger.warning(f"mirror state field {field!r} is malformed: {error}")

        return None


def _default_redis_client():
    host, port = redis_endpoint()

    return Redis(
        host=host,
        port=port,
        socket_connect_timeout=MIRROR_REDIS_TIMEOUT_S,
        socket_timeout=MIRROR_REDIS_TIMEOUT_S,
    )


class MirrorState(HasTraits):
    """Write, read and observe the mirrored state on one Redis.

    One subscriber thread serves every observer, started by the first
    ``observe_fields``. Writes and blob calls run on the caller's thread and raise
    ``RedisError`` when Redis cannot be reached.
    """

    #: Redis client; any object with redis-py's API (tests pass a fake).
    #: Made at first use on this process's endpoint, so a process that moves
    #: its endpoint (a joined laptop) must do so first.
    redis_client = Any()

    #: Tags this process's writes, so its own observers skip them.
    origin = Str()

    #: Runs ``callback(field, entry)`` on the GUI thread; injectable for tests.
    dispatch = Callable()

    #: Seconds between the subscriber's looks for new observers and ``stop``.
    poll_s = Float(MIRROR_POLL_S)

    #: Bounds (s) of the doubling wait before the subscriber reconnects.
    retry_min_s = Float(MIRROR_RETRY_MIN_S)
    retry_max_s = Float(MIRROR_RETRY_MAX_S)

    #: ``(fields, callback)`` of every observer.
    _observers = List()

    #: Observers not yet given the current values.
    _fresh_observers = List()

    #: Guards both observer lists, which the subscriber thread reads.
    #: Not Instance(threading.Lock): on Python 3.12 Lock is a factory.
    _observers_lock = Any(factory=threading.Lock)

    #: Field to the newest version observers were given; subscriber thread only.
    _versions = Dict(Str, Any)

    #: Whether the subscriber is between a Redis error and its next resync;
    #: subscriber thread only.
    _redis_lost = Bool()

    #: Seconds the subscriber waits before its next reconnect.
    _retry_s = Float()

    #: The write script, registered at the first write.
    _write_script = Any()

    #: Serializes starting and stopping the subscriber thread.
    _subscriber_lock = Any(factory=threading.Lock)

    #: Set to stop the current subscriber thread (each thread gets its own).
    _stop_event = Instance(threading.Event)

    #: The subscriber thread, while it runs.
    _subscriber_thread = Instance(threading.Thread)

    def _redis_client_default(self):
        return _default_redis_client()

    def _origin_default(self):
        return f"{socket.gethostname()}:{os.getpid()}"

    def _dispatch_default(self):
        # Imported here: a process that only writes (a backend) has no GUI.
        from pyface.api import GUI

        return GUI.invoke_later

    # ------------------------------------------------------------------
    # Fields
    # ------------------------------------------------------------------

    def write(self, field, value, skip_unchanged=False):
        """Store ``value`` (JSON-serializable) as ``field`` and announce it.

        Returns
        -------
        int or None
            The field's new version; ``None`` when ``skip_unchanged`` found
            an equal value already stored, so nothing was written.
        """

        if self._write_script is None:
            self._write_script = self.redis_client.register_script(WRITE_SCRIPT)

        version = self._write_script(
            keys=[MIRROR_STATE_KEY],
            args=[
                field,
                json.dumps(field),
                json.dumps(self.origin),
                _canonical_json(value),
                "1" if skip_unchanged else "0",
                MIRROR_CHANGED_CHANNEL,
            ],
        )

        return version or None

    def read_all(self):
        """Return every field's current ``MirrorEntry``, by field name."""
        entries = {}

        raw_entries = self.redis_client.hgetall(MIRROR_STATE_KEY)

        for raw_field, raw_entry in raw_entries.items():
            field = _text(raw_field)
            entry = _parse_entry(field, raw_entry)

            if entry is not None:
                entries[field] = entry

        return entries

    # ------------------------------------------------------------------
    # Blobs
    # ------------------------------------------------------------------

    def put_blob(self, data):
        """Store the bytes ``data`` and return their sha256 hex digest."""
        sha256 = hashlib.sha256(data).hexdigest()
        self.redis_client.set(mirror_blob_key(sha256), data)

        return sha256

    def get_blob(self, sha256):
        """Return the blob with digest ``sha256``, ``None`` if it is gone.

        A blob is gone once its writer replaced it; a field referencing the
        replacement is then written or already there.
        """
        return self.redis_client.get(mirror_blob_key(sha256))

    def write_blob(self, field, data, extra=None):
        """Store ``data`` as a blob and make ``field`` reference it.

        The field's value becomes ``{"sha256": <digest>, **extra}``. The
        blob the field referenced before is deleted last, so a failure
        before the field is written leaves the old blob intact. A blob has
        one owning field, so only that field's writer may replace it.

        Returns
        -------
        str
            The new blob's sha256 hex digest.
        """
        old_entry = self._read_entry(field)
        old_sha256 = None

        if old_entry is not None and isinstance(old_entry.value, dict):
            old_sha256 = old_entry.value.get("sha256")

        sha256 = self.put_blob(data)

        self.write(field, {"sha256": sha256, **(extra or {})})

        if old_sha256 and old_sha256 != sha256:
            self.redis_client.delete(mirror_blob_key(old_sha256))

        return sha256

    def _read_entry(self, field):
        """Return ``field``'s current ``MirrorEntry``, ``None`` if absent."""
        raw_entry = self.redis_client.hget(MIRROR_STATE_KEY, field)

        if raw_entry is None:
            return None

        return _parse_entry(field, raw_entry)

    # ------------------------------------------------------------------
    # Observing
    # ------------------------------------------------------------------

    def observe_fields(self, fields, callback):
        """Call ``callback(field, entry)`` on the GUI thread for ``fields``.

        It gets each field's current value first, then every newer version
        another process writes.
        """
        observer = (frozenset(fields), callback)

        with self._observers_lock:
            self._observers.append(observer)
            self._fresh_observers.append(observer)

        self._ensure_subscriber()

    def unobserve_fields(self, callback):
        """Stop calling ``callback``; an equal bound method matches too."""

        with self._observers_lock:
            self._observers = [o for o in self._observers if o[1] != callback]
            self._fresh_observers = [
                o for o in self._fresh_observers if o[1] != callback
            ]

    def stop(self):
        """Stop the subscriber thread; a later ``observe_fields`` starts it again.

        If the thread outlives the join (blocked in a Redis call) it is kept,
        so ``observe_fields`` never starts a second one beside it.
        """

        with self._subscriber_lock:
            thread = self._subscriber_thread

            if thread is None:
                return

            self._stop_event.set()
            thread.join(timeout=self._join_timeout_s())

            if thread.is_alive():
                logger.warning("mirror state subscriber did not stop in time")

                return

            self._subscriber_thread = None

        logger.debug("mirror state subscriber stopped")

    def _join_timeout_s(self):
        return self.poll_s + MIRROR_REDIS_TIMEOUT_S + 1

    def _ensure_subscriber(self):
        """Start the subscriber unless one is alive; a stopping one that
        outlasts a further join is reused, its stop request withdrawn."""

        with self._subscriber_lock:
            thread = self._subscriber_thread

            if thread is not None and thread.is_alive():
                if not self._stop_event.is_set():
                    return

                thread.join(timeout=self._join_timeout_s())

                if thread.is_alive():
                    logger.warning(
                        "mirror state subscriber is still stopping; reusing it"
                    )
                    self._stop_event.clear()

                    return

            stop_event = threading.Event()
            self._stop_event = stop_event
            self._subscriber_thread = threading.Thread(
                target=self._subscribe_until_stopped,
                args=(stop_event,),
                name="mirror-state-subscriber",
                daemon=True,
            )
            self._subscriber_thread.start()

    def _subscribe_until_stopped(self, stop_event):
        """Subscribe and listen; after a Redis error wait and redo both,
        logging the first failure of an outage and its end.

        ``stop_event`` is this thread's own, so a later thread's event is
        never what it reads.
        """
        self._retry_s = self.retry_min_s

        while not stop_event.is_set():
            pubsub = None

            try:
                pubsub = self.redis_client.pubsub()
                pubsub.subscribe(MIRROR_CHANGED_CHANNEL)
                self._listen(pubsub, stop_event)

            except RedisError as error:
                if not self._redis_lost:
                    logger.warning(f"mirror state subscriber lost Redis: {error}")

                self._redis_lost = True

                stop_event.wait(self._retry_s)
                self._retry_s = min(self._retry_s * 2, self.retry_max_s)

            finally:
                if pubsub is not None:
                    pubsub.close()

    def _listen(self, pubsub, stop_event):
        """Resync at every subscribe confirmation, deliver announced changes,
        and give new observers the current values once subscribed.

        redis-py renews a dropped subscription by itself, without raising, and
        only its confirmation tells; a resync after it covers what was
        announced meanwhile. Resyncing after the confirmation, not after
        sending SUBSCRIBE, means every later write is announced to us.

        Anything but ``RedisError`` raised while handling one message is
        logged and that message skipped: one bad announcement or callback
        must not end the thread.
        """
        subscribed = False

        while not stop_event.is_set():
            message = None

            try:
                if subscribed and self._fresh_observers:
                    self._deliver_snapshot()

                message = pubsub.get_message(timeout=self.poll_s)

                if message is None:
                    continue

                if message["type"] == "subscribe":
                    subscribed = True
                    self._resync()

                elif message["type"] == "message":
                    self._on_changed(message["data"])

            except RedisError:
                raise

            except Exception:
                logger.exception(f"mirror state dropped a message: {message!r}")

    def _resync(self):
        """Give every observer every current value: notifications may have
        been lost, and Redis may have restarted with versions from 1."""
        self._versions.clear()
        self._deliver_snapshot()

        if self._redis_lost:
            logger.info("mirror state subscriber reconnected")

        self._redis_lost = False
        self._retry_s = self.retry_min_s

    def _deliver_snapshot(self):
        """Read every field; give a changed one to all its observers and an
        unchanged one only to observers that never had it."""

        with self._observers_lock:
            observers = list(self._observers)
            fresh_observers = list(self._fresh_observers)
            self._fresh_observers = []

        for field, entry in self.read_all().items():
            changed = entry.version != self._versions.get(field)
            self._versions[field] = entry.version

            if entry.origin == self.origin:
                continue

            targets = observers if changed else fresh_observers

            self._dispatch(targets, field, entry)

    def _on_changed(self, data):
        """Give the announced field's current value to its observers."""

        try:
            change = json.loads(data)
            field = change["field"]
            version = change["version"]
            origin = change["origin"]

            if not isinstance(field, str) or not isinstance(version, int):
                raise TypeError(f"bad field or version in {change!r}")

        except (ValueError, TypeError, KeyError) as error:
            logger.warning(f"mirror state change is malformed: {error}")

            return

        known_version = self._versions.get(field, 0)

        if origin == self.origin or version <= known_version:
            return

        with self._observers_lock:
            observers = list(self._observers)

        if not any(field in fields for fields, _ in observers):
            return

        raw_entry = self.redis_client.hget(MIRROR_STATE_KEY, field)

        if raw_entry is None:
            return

        entry = _parse_entry(field, raw_entry)

        # The field may have moved on since; a newer version is still news.
        if entry is None or entry.version <= known_version:
            return

        self._versions[field] = entry.version

        if entry.origin != self.origin:
            self._dispatch(observers, field, entry)

    def _dispatch(self, observers, field, entry):

        for fields, callback in observers:
            if field in fields:
                self.dispatch(callback, field, entry)


#: This process's ``MirrorState``, made by the first ``get_mirror_state``.
_process_mirror_state = None


def get_mirror_state(origin=None):
    """Return this process's ``MirrorState``, shared so that one subscriber
    thread serves all of its observers.

    ``origin`` (default ``host:pid``) is taken by the first call; a later
    call naming a different one raises ``ValueError``, since the process
    holds one ``MirrorState``.
    """
    global _process_mirror_state

    if _process_mirror_state is None:
        _process_mirror_state = (
            MirrorState() if origin is None else MirrorState(origin=origin)
        )

    elif origin is not None and origin != _process_mirror_state.origin:
        raise ValueError(
            f"mirror state already made with origin {_process_mirror_state.origin!r}"
        )

    return _process_mirror_state
