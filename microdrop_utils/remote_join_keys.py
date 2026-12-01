# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The raw Redis keys a joined computer and the portable DropBot share.

These are plain keys on the Pi's Redis, not app_globals entries, read and
written by the remote portal (before the application exists) and by the
remote-join status plugin (while it runs), so they live here, outside both.

- ``JOIN_LEASE_KEY`` names the one computer joined to the Pi (JSON: host,
  user, pid, since, and the joined process's router listener queue). It
  expires ``JOIN_LEASE_TTL_S`` after its holder's last refresh; the Pi then
  drops that listener queue and its routes.
- ``INPUT_LOCK_KEY`` exists while the joined computer has locked the Pi's
  own inputs (JSON: host, since), refreshed by it while held.
- ``INPUT_LOCK_OVERRIDDEN_KEY`` is left for a short while by the Pi when its
  user overrides the lock, so the joined computer can say why it went.
- ``APP_EPOCH_KEY`` is set afresh by the Pi's MicroDrop once it started. Its
  Redis keeps nothing across a restart, so a joined computer that finds
  another epoch after an outage knows its routes went with it.

Every write of a key another computer may have claimed since is a
compare-and-set: the scripts below only touch a key still holding the
caller's own value.
"""

# Standard library imports.
import json
import socket
from datetime import datetime

# Third-party imports.
from redis.exceptions import RedisError

# Enthought library imports.
from traits.api import Bool, HasTraits, Property, Str

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: A raw key on the Pi's Redis naming the one computer joined to it, and
#: how long it outlives that computer's last refresh.
JOIN_LEASE_KEY = "microdrop:remote_join:client"
JOIN_LEASE_TTL_S = 30

#: Exists while the joined computer has locked the Pi's own inputs; it
#: lives as long as the lease does past its last refresh.
INPUT_LOCK_KEY = "microdrop:remote_join:input_lock"

#: Left by the Pi when its user overrides the input lock, for long enough
#: that the joined computer's next poll sees it.
INPUT_LOCK_OVERRIDDEN_KEY = "microdrop:remote_join:input_lock_overridden"
INPUT_LOCK_OVERRIDDEN_TTL_S = 15

#: A random token the portable's MicroDrop writes once it started.
APP_EPOCH_KEY = "microdrop:remote_join:app_epoch"

#: The join lease's field naming the joined process's listener queue.
LEASE_QUEUE_FIELD = "queue"

#: Compare-and-expire and compare-and-delete: KEYS[1] is only touched while
#: it still holds ARGV[1], so a value someone else set meanwhile survives.
COMPARE_AND_EXPIRE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('EXPIRE', KEYS[1], ARGV[2])
end
return 0
"""
COMPARE_AND_DELETE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
"""


def this_host_name():
    """Return the name this computer gives itself in the lease and the lock."""
    return socket.gethostname()


def now_text():
    """Return the current local time as the keys' ``since`` field holds it."""
    return datetime.now().isoformat(sep=" ", timespec="seconds")


def parse_holder_value(value):
    """Return the fields of a lease or lock value, or {} when it is absent
    or not a JSON object."""

    if isinstance(value, bytes):
        value = value.decode(errors="replace")

    try:
        fields = json.loads(value)

    except (TypeError, ValueError):
        return {}

    return fields if isinstance(fields, dict) else {}


def lease_held_message(name, holder_value):
    """Return what the user is told when another computer holds the lease."""
    holder = parse_holder_value(holder_value)
    host = holder.get("host", "another computer")
    since = holder.get("since", "an unknown time")

    return (
        f"{name} is already being mirrored by {host} (since {since}). "
        "Close MicroDrop there first."
    )


def new_input_lock_value():
    """Return an input lock naming this computer."""
    return json.dumps({"host": this_host_name(), "since": now_text()})


def release_input_lock_held_by(client, host):
    """Delete the input lock when it names ``host``; return whether it did.

    For a leaving computer that no longer knows its exact lock value: what
    it reads is compared again as it is deleted, so a lock set meanwhile
    survives.
    """

    try:
        value = client.get(INPUT_LOCK_KEY)

        if value is None or parse_holder_value(value).get("host") != host:
            return False

        release = client.register_script(COMPARE_AND_DELETE_SCRIPT)

        return bool(release(keys=[INPUT_LOCK_KEY], args=[value]))

    except RedisError as exc:
        logger.warning(f"Could not release the input lock: {exc}")

        return False


class RemoteJoinHolder(HasTraits):
    """Who holds a lease or lock key, as its JSON value says."""

    #: The holding computer's host name; "" while the key is absent or
    #: unreadable.
    host = Str()

    #: The user that computer runs MicroDrop as; the lock does not say.
    user = Str()

    #: When it was claimed, as ``now_text`` writes it.
    since = Str()

    #: Whether a readable value names a holder.
    present = Property(Bool, observe="host")

    def _get_present(self):
        return bool(self.host)

    def update_from_value(self, value):
        """Take the holder from a raw key value; None clears it."""
        fields = parse_holder_value(value)

        self.trait_set(
            host=str(fields.get("host", "")),
            user=str(fields.get("user", "")),
            since=str(fields.get("since", "")),
        )

    def clear(self):
        """Forget the holder."""
        self.update_from_value(None)
