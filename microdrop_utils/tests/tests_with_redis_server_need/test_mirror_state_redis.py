# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""MirrorState against a real Redis: the Lua write script, the announcement
payload, observers, reconnects and blobs. Two MirrorStates with their own
clients stand for two processes."""

# Standard library imports.
import hashlib
import json
import threading
import time

# Third-party imports.
import pytest

# Microdrop utils imports.
from microdrop_utils.mirror_state import (
    MIRROR_CHANGED_CHANNEL,
    MIRROR_STATE_KEY,
    MirrorEntry,
    MirrorState,
)

#: Seconds a test waits for the subscriber thread to deliver.
WAIT_S = 3.0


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


@pytest.fixture
def make_mirror(make_redis_client):
    """Return a factory of MirrorStates, each on its own client, stopped
    before their clients close."""
    mirrors = []

    def make(origin):
        mirror = MirrorState(
            redis_client=make_redis_client(),
            origin=origin,
            dispatch=lambda callback, *args: callback(*args),
            poll_s=0.05,
            retry_min_s=0.05,
            retry_max_s=0.2,
        )
        mirrors.append(mirror)

        return mirror

    yield make

    for mirror in mirrors:
        mirror.stop()


def _settle():
    """Give the subscriber thread time to deliver what it would."""
    time.sleep(0.3)


def _subscribe(make_redis_client):
    """Return a pubsub on the change channel whose subscription is confirmed."""
    pubsub = make_redis_client().pubsub()
    pubsub.subscribe(MIRROR_CHANGED_CHANNEL)

    assert pubsub.get_message(timeout=1.0)["type"] == "subscribe"

    return pubsub


def _announcements(pubsub, count):
    messages = [pubsub.get_message(timeout=1.0) for _ in range(count)]
    pubsub.close()

    return [json.loads(message["data"]) for message in messages if message]


def _kill_subscribers(redis):
    """Drop every subscribed connection on the test database; CLIENT KILL
    by address, the form Redis 3.0 has."""
    db = str(redis.get_connection_kwargs()["db"])

    for client in redis.client_list():
        if int(client["sub"]) and client["db"] == db:
            redis.client_kill(client["addr"])


def test_write_bumps_the_version_and_read_all_returns_entries(make_mirror):
    pi = make_mirror("pi")

    assert pi.write("light", {"on": True}) == 1
    assert pi.write("light", {"on": False}) == 2
    assert pi.write("fan", [1, 2]) == 1

    assert pi.read_all() == {
        "light": MirrorEntry(2, "pi", {"on": False}),
        "fan": MirrorEntry(1, "pi", [1, 2]),
    }


def test_stored_entry_is_json_with_escaped_strings(make_mirror):
    pi = make_mirror("pi")
    value = {"b": 'quote " and \\ backslash', "a": "é"}

    pi.write("label", value)
    raw = pi.redis_client.hget(MIRROR_STATE_KEY, "label")

    assert json.loads(raw) == {"version": 1, "origin": "pi", "value": value}


def test_skip_unchanged_writes_and_announces_nothing(make_mirror, make_redis_client):
    pi = make_mirror("pi")
    pubsub = _subscribe(make_redis_client)

    pi.write("light", {"on": True, "level": 3})

    assert pi.write("light", {"level": 3, "on": True}, skip_unchanged=True) is None
    assert pi.write("light", {"on": False}, skip_unchanged=True) == 2
    assert pi.read_all()["light"].version == 2

    versions = [change["version"] for change in _announcements(pubsub, 3)]

    assert versions == [1, 2]


def test_publish_payload_names_field_version_and_origin(make_mirror, make_redis_client):
    pi = make_mirror("pi:1234")
    pubsub = _subscribe(make_redis_client)

    pi.write('odd "field"', 1)
    pi.write('odd "field"', 2)

    assert _announcements(pubsub, 2) == [
        {"field": 'odd "field"', "version": 1, "origin": "pi:1234"},
        {"field": 'odd "field"', "version": 2, "origin": "pi:1234"},
    ]


def test_observer_gets_current_values_then_newer_versions(make_mirror):
    pi = make_mirror("pi")
    laptop = make_mirror("laptop")
    recorder = _Recorder()

    pi.write("light", 1)
    pi.write("fan", 1)
    laptop.observe_fields(["light"], recorder)

    assert recorder.wait_for(1)

    pi.write("fan", 2)
    pi.write("light", 2)

    assert recorder.wait_for(2)

    _settle()
    laptop.stop()

    assert recorder.calls == [
        ("light", MirrorEntry(1, "pi", 1)),
        ("light", MirrorEntry(2, "pi", 2)),
    ]


def test_observer_never_gets_its_own_writes(make_mirror):
    pi = make_mirror("pi")
    laptop = make_mirror("laptop")
    recorder = _Recorder()

    laptop.write("light", 1)
    laptop.observe_fields(["light"], recorder)
    _settle()
    laptop.write("light", 2)
    pi.write("light", 3)

    assert recorder.wait_for(1)

    _settle()
    laptop.stop()

    assert recorder.calls == [("light", MirrorEntry(3, "pi", 3))]


def test_reconnect_delivers_a_change_whose_notification_was_lost(
    make_mirror,
):
    pi = make_mirror("pi")
    laptop = make_mirror("laptop")
    recorder = _Recorder()

    pi.write("light", 1)
    laptop.observe_fields(["light"], recorder)

    assert recorder.wait_for(1)

    # A newer version lands in the hash unannounced, as if it was published
    # while the subscriber was disconnected. Compact JSON, the layout the
    # write script parses its version from.
    pi.redis_client.hset(
        MIRROR_STATE_KEY,
        "light",
        json.dumps({"version": 2, "origin": "pi", "value": 2}, separators=(",", ":")),
    )
    _kill_subscribers(pi.redis_client)

    assert recorder.wait_for(2)

    pi.write("light", 3)

    assert recorder.wait_for(3)

    laptop.stop()

    assert recorder.calls[1:] == [
        ("light", MirrorEntry(2, "pi", 2)),
        ("light", MirrorEntry(3, "pi", 3)),
    ]


def test_put_and_get_blob_by_sha256(make_mirror):
    pi = make_mirror("pi")
    data = bytes(range(256)) * 64

    sha256 = pi.put_blob(data)

    assert sha256 == hashlib.sha256(data).hexdigest()
    assert pi.get_blob(sha256) == data
    assert pi.get_blob("0" * 64) is None


def test_write_blob_replaces_the_blob_and_deletes_the_old_one_last(make_mirror):
    pi = make_mirror("pi")

    old_sha256 = pi.write_blob("device", b"<svg id='a'/>", extra={"name": "a.svg"})

    assert pi.write_blob("device", b"<svg id='a'/>") == old_sha256
    assert pi.get_blob(old_sha256) is not None

    new_sha256 = pi.write_blob("device", b"<svg id='b'/>")

    assert pi.get_blob(old_sha256) is None
    assert pi.get_blob(new_sha256) == b"<svg id='b'/>"
    assert pi.read_all()["device"].value == {"sha256": new_sha256}
