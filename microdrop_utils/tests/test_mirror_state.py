# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""MirrorState: versioned writes, read-all, observers fed a snapshot on every
(re)subscribe plus newer announced versions, never their own writes, and
blobs. Two MirrorStates on one in-memory fake Redis stand for two processes;
the fake runs the write script's semantics in Python, not its Lua."""

# Standard library imports.
import hashlib
import json
import queue
import threading
import time

# Third-party imports.
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

# Microdrop utils imports.
from microdrop_utils.mirror_state import (
    MIRROR_CHANGED_CHANNEL,
    MIRROR_STATE_KEY,
    MirrorEntry,
    MirrorState,
    get_mirror_state,
    mirror_blob_key,
)

#: Seconds a test waits for the subscriber thread to deliver.
WAIT_S = 2.0


class _FakePubSub:
    def __init__(self, redis):
        self._redis = redis
        self.messages = queue.Queue()

    def subscribe(self, channel):
        self._redis.subscribers.setdefault(channel, []).append(self)
        self.messages.put({"type": "subscribe", "data": 1})

    def get_message(self, timeout=0.0):

        if self._redis.block_reads.is_set():
            self._redis.release.wait(WAIT_S)

        if self._redis.drop_connection.is_set():
            self._redis.drop_connection.clear()

            raise RedisConnectionError("connection dropped")

        try:
            return self.messages.get(timeout=timeout)

        except queue.Empty:
            return None

    def close(self):

        for subscribers in self._redis.subscribers.values():
            if self in subscribers:
                subscribers.remove(self)


class _FakeRedis:
    """Hashes, plain keys, pub/sub and the write script, as bytes like
    redis-py. Set ``drop_connection`` to fail the next subscriber read,
    ``block_reads`` to hang subscriber reads until ``release`` is set, and
    ``fail_writes`` to make the write script raise. ``events`` logs blob
    puts and deletes and field writes in order."""

    def __init__(self):
        self.hashes = {}
        self.values = {}
        self.subscribers = {}
        self.drop_connection = threading.Event()
        self.block_reads = threading.Event()
        self.release = threading.Event()
        self.fail_writes = False
        self.events = []

    def hget(self, key, field):
        return self.hashes.get(key, {}).get(field.encode())

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    def set(self, key, value):
        self.events.append(("put", key))
        self.values[key] = value

    def get(self, key):
        return self.values.get(key)

    def delete(self, key):
        self.events.append(("delete", key))
        self.values.pop(key, None)

    def publish(self, channel, message):

        for pubsub in list(self.subscribers.get(channel, [])):
            pubsub.messages.put({"type": "message", "data": message.encode()})

    def pubsub(self, ignore_subscribe_messages=False):
        return _FakePubSub(self)

    def register_script(self, script):

        def write(keys, args):
            field, _, origin_json, value_json, skip_unchanged, channel = args

            if self.fail_writes:
                raise RedisConnectionError("write failed")

            self.events.append(("write", field))
            fields = self.hashes.setdefault(keys[0], {})
            current = fields.get(field.encode())
            version = 0

            if current is not None:
                entry = json.loads(current)
                version = entry["version"]

                if skip_unchanged == "1" and entry["value"] == json.loads(value_json):
                    return 0

            version += 1
            origin = json.loads(origin_json)

            fields[field.encode()] = json.dumps(
                {"version": version, "origin": origin, "value": json.loads(value_json)}
            ).encode()
            self.publish(
                channel,
                json.dumps({"field": field, "version": version, "origin": origin}),
            )

            return version

        return write


class _Recorder:
    """An observer callback recording ``(field, entry)`` calls."""

    def __init__(self):
        self.calls = []
        self._condition = threading.Condition()

    def __call__(self, field, entry):

        with self._condition:
            self.calls.append((field, entry))
            self._condition.notify_all()

    def wait_for(self, count):
        """Wait until ``count`` calls arrived; return whether they did."""

        with self._condition:
            return self._condition.wait_for(lambda: len(self.calls) >= count, WAIT_S)


def _mirror(redis, origin):
    return MirrorState(
        redis_client=redis,
        origin=origin,
        dispatch=lambda callback, *args: callback(*args),
        poll_s=0.01,
        retry_min_s=0.01,
        retry_max_s=0.05,
    )


def _settle():
    """Give the subscriber thread time to deliver what it would."""
    time.sleep(0.1)


def test_write_bumps_the_version_and_read_all_returns_entries():
    redis = _FakeRedis()
    pi = _mirror(redis, "pi")

    assert pi.write("light", {"on": True}) == 1
    assert pi.write("light", {"on": False}) == 2

    assert pi.read_all() == {"light": MirrorEntry(2, "pi", {"on": False})}


def test_skip_unchanged_writes_and_announces_nothing():
    redis = _FakeRedis()
    pi = _mirror(redis, "pi")
    pubsub = redis.pubsub()
    pubsub.subscribe(MIRROR_CHANGED_CHANNEL)

    pi.write("light", {"on": True})

    assert pi.write("light", {"on": True}, skip_unchanged=True) is None
    assert pi.read_all()["light"].version == 1
    assert pubsub.messages.qsize() == 2  # the subscribe confirmation and one write


def test_observer_gets_current_values_then_newer_versions():
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    recorder = _Recorder()

    pi.write("light", 1)
    pi.write("fan", 1)
    laptop.observe_fields(["light"], recorder)

    assert recorder.wait_for(1)

    pi.write("light", 2)

    assert recorder.wait_for(2)

    laptop.stop()

    assert recorder.calls == [
        ("light", MirrorEntry(1, "pi", 1)),
        ("light", MirrorEntry(2, "pi", 2)),
    ]


def test_observer_never_gets_its_own_writes():
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    recorder = _Recorder()

    laptop.write("light", 1)
    laptop.observe_fields(["light"], recorder)
    laptop.write("light", 2)
    pi.write("light", 3)

    assert recorder.wait_for(1)

    _settle()
    laptop.stop()

    assert recorder.calls == [("light", MirrorEntry(3, "pi", 3))]


def test_reconnect_delivers_a_change_whose_notification_was_lost():
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    recorder = _Recorder()

    pi.write("light", 1)
    laptop.observe_fields(["light"], recorder)

    assert recorder.wait_for(1)

    # The write lands in the hash while no subscriber hears it.
    subscribers = redis.subscribers.pop(MIRROR_CHANGED_CHANNEL)
    pi.write("light", 2)
    redis.subscribers[MIRROR_CHANGED_CHANNEL] = subscribers
    redis.drop_connection.set()

    assert recorder.wait_for(2)

    laptop.stop()

    assert recorder.calls[1] == ("light", MirrorEntry(2, "pi", 2))


def test_silently_renewed_subscription_resyncs():
    """redis-py renews a dropped subscription without raising; only the new
    subscribe confirmation shows it."""
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    recorder = _Recorder()

    pi.write("light", 1)
    laptop.observe_fields(["light"], recorder)

    assert recorder.wait_for(1)

    subscribers = redis.subscribers[MIRROR_CHANGED_CHANNEL]
    redis.subscribers[MIRROR_CHANGED_CHANNEL] = []
    pi.write("light", 2)
    redis.subscribers[MIRROR_CHANGED_CHANNEL] = subscribers

    for pubsub in subscribers:
        pubsub.messages.put({"type": "subscribe", "data": 1})

    assert recorder.wait_for(2)

    laptop.stop()

    assert recorder.calls[1] == ("light", MirrorEntry(2, "pi", 2))


def test_late_observer_gets_current_values_without_repeating_earlier_ones():
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    first, second = _Recorder(), _Recorder()

    pi.write("light", 1)
    laptop.observe_fields(["light"], first)

    assert first.wait_for(1)

    laptop.observe_fields(["light"], second)

    assert second.wait_for(1)

    _settle()
    laptop.stop()

    assert len(first.calls) == 1
    assert second.calls == [("light", MirrorEntry(1, "pi", 1))]


def test_unobserved_callback_and_fields_get_nothing():
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    kept, dropped = _Recorder(), _Recorder()

    laptop.observe_fields(["light"], kept)
    laptop.observe_fields(["light"], dropped)
    laptop.unobserve_fields(dropped)
    pi.write("fan", 1)
    pi.write("light", 1)

    assert kept.wait_for(1)

    _settle()
    laptop.stop()

    assert kept.calls == [("light", MirrorEntry(1, "pi", 1))]
    assert dropped.calls == []


def test_stop_ends_the_subscriber_thread():
    laptop = _mirror(_FakeRedis(), "laptop")

    laptop.observe_fields(["light"], _Recorder())
    thread = laptop._subscriber_thread
    laptop.stop()

    assert not thread.is_alive()
    assert laptop._subscriber_thread is None


def test_put_and_get_blob_by_sha256():
    redis = _FakeRedis()
    pi = _mirror(redis, "pi")
    data = b"<svg/>"

    sha256 = pi.put_blob(data)

    assert sha256 == hashlib.sha256(data).hexdigest()
    assert pi.get_blob(sha256) == data
    assert pi.get_blob("0" * 64) is None


def test_write_blob_deletes_the_old_blob_only_after_the_field_write():
    redis = _FakeRedis()
    pi = _mirror(redis, "pi")

    old_sha256 = pi.write_blob("device", b"<svg id='a'/>", extra={"name": "a.svg"})

    assert pi.read_all()["device"].value == {"sha256": old_sha256, "name": "a.svg"}

    redis.events.clear()
    new_sha256 = pi.write_blob("device", b"<svg id='b'/>")

    assert redis.events == [
        ("put", mirror_blob_key(new_sha256)),
        ("write", "device"),
        ("delete", mirror_blob_key(old_sha256)),
    ]
    assert pi.get_blob(old_sha256) is None
    assert pi.get_blob(new_sha256) == b"<svg id='b'/>"
    assert pi.read_all()["device"].value == {"sha256": new_sha256}
    assert set(redis.values) == {mirror_blob_key(new_sha256)}


def test_write_blob_of_the_same_bytes_keeps_the_blob():
    redis = _FakeRedis()
    pi = _mirror(redis, "pi")
    sha256 = pi.write_blob("device", b"<svg/>")

    assert pi.write_blob("device", b"<svg/>") == sha256
    assert pi.get_blob(sha256) == b"<svg/>"


def test_failed_field_write_leaves_the_old_blob_intact():
    redis = _FakeRedis()
    pi = _mirror(redis, "pi")
    old_sha256 = pi.write_blob("device", b"<svg id='a'/>")

    redis.fail_writes = True

    with pytest.raises(RedisConnectionError):
        pi.write_blob("device", b"<svg id='b'/>")

    assert pi.get_blob(old_sha256) == b"<svg id='a'/>"
    assert pi.read_all()["device"].value == {"sha256": old_sha256}


def test_malformed_field_is_skipped_by_read_all():
    redis = _FakeRedis()
    pi = _mirror(redis, "pi")

    pi.write("light", 1)
    redis.hashes[MIRROR_STATE_KEY][b"broken"] = b"not json"

    assert pi.read_all() == {"light": MirrorEntry(1, "pi", 1)}


def test_malformed_announcements_are_skipped_and_the_next_one_delivered():
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    recorder = _Recorder()

    pi.write("light", 1)
    laptop.observe_fields(["light"], recorder)

    assert recorder.wait_for(1)

    for payload in (
        "not json",
        '{"field": ["light"], "version": 5, "origin": "pi"}',
        '{"field": "light", "version": "five", "origin": "pi"}',
        '{"version": 5, "origin": "pi"}',
    ):
        redis.publish(MIRROR_CHANGED_CHANNEL, payload)

    pi.write("light", 2)

    assert recorder.wait_for(2)

    laptop.stop()

    assert recorder.calls[1] == ("light", MirrorEntry(2, "pi", 2))


def test_raising_observer_does_not_end_the_subscriber_thread():
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    recorder = _Recorder()

    def flaky(field, entry):

        if entry.version == 1:
            raise RuntimeError("observer bug")

        recorder(field, entry)

    pi.write("light", 1)
    laptop.observe_fields(["light"], flaky)
    thread = laptop._subscriber_thread

    _settle()
    pi.write("light", 2)

    assert recorder.wait_for(1)
    assert thread.is_alive()

    laptop.stop()


def test_stop_that_times_out_keeps_the_thread_and_observe_does_not_duplicate_it(
    monkeypatch,
):
    redis = _FakeRedis()
    pi, laptop = _mirror(redis, "pi"), _mirror(redis, "laptop")
    recorder = _Recorder()
    monkeypatch.setattr(laptop, "_join_timeout_s", lambda: 0.05, raising=False)

    pi.write("light", 1)
    laptop.observe_fields(["light"], recorder)

    assert recorder.wait_for(1)

    thread = laptop._subscriber_thread
    redis.block_reads.set()
    _settle()

    laptop.stop()

    assert thread.is_alive()
    assert laptop._subscriber_thread is thread

    laptop.observe_fields(["light"], recorder)

    assert laptop._subscriber_thread is thread

    redis.block_reads.clear()
    redis.release.set()
    pi.write("light", 2)

    assert recorder.wait_for(3)

    subscribers = [
        t for t in threading.enumerate() if t.name == "mirror-state-subscriber"
    ]

    assert subscribers.count(thread) == 1
    assert len([t for t in subscribers if t.is_alive()]) == 1

    laptop.stop()

    assert not thread.is_alive()


def test_restart_after_stop_uses_a_fresh_stop_event():
    laptop = _mirror(_FakeRedis(), "laptop")

    laptop.observe_fields(["light"], _Recorder())
    first_event, first_thread = laptop._stop_event, laptop._subscriber_thread
    laptop.stop()
    laptop.observe_fields(["light"], _Recorder())

    assert laptop._stop_event is not first_event
    assert first_event.is_set()
    assert not first_thread.is_alive()
    assert laptop._subscriber_thread.is_alive()

    laptop.stop()


def test_get_mirror_state_takes_an_explicit_origin(monkeypatch):
    monkeypatch.setattr("microdrop_utils.mirror_state._process_mirror_state", None)

    mirror = get_mirror_state("host:1:backend")

    assert mirror.origin == "host:1:backend"
    assert get_mirror_state() is mirror

    with pytest.raises(ValueError):
        get_mirror_state("host:1:frontend")
