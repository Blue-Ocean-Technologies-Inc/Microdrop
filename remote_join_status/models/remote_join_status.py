# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free state of a remote join, as this MicroDrop sees it.

On the portable (``ROLE_HOST``) it says which computer mirrors it and
whether that computer locked its inputs, and holds the "Allow new
computers to connect" switch; on a joined computer
(``ROLE_CLIENT``) it says what was joined and carries the "Lock portable
inputs" toggle. No IO: the poller hands in each snapshot of the keys on
the GUI thread.
"""

# Standard library imports.
from datetime import datetime

# Enthought library imports.
from traits.api import (
    Bool,
    Bytes,
    Enum,
    Float,
    HasTraits,
    Instance,
    Int,
    Property,
    Str,
    Union,
)

# Microdrop utils imports.
from microdrop_utils.remote_join import (
    LINK_CONNECTED,
    LINK_LOST,
    LINK_RECONNECTING,
    JoinedRemote,
)
from microdrop_utils.remote_join_keys import RemoteJoinHolder, this_host_name

# Local imports.
from ..consts import (
    CLIENT_GLYPH,
    CLIENT_LOCKED_GLYPH,
    CLIENT_LOST_GLYPH,
    CLIENT_RECONNECTING_GLYPH,
    ENROLLMENT_GLYPH_COLOR,
    HOST_GLYPH,
    HOST_LOCKED_GLYPH,
    IDLE_GLYPH_COLOR,
    JOINED_GLYPH_COLOR,
    LOCKED_GLYPH_COLOR,
    LOST_GLYPH_COLOR,
    RECONNECTING_GLYPH_COLOR,
    ROLE_CLIENT,
    ROLE_HOST,
)
from .new_computer_enrollment import NewComputerEnrollment


def since_text(since, now):
    """Return e.g. ``"10:02:11 (1 h 05 min ago)"``, with the date in front
    when ``since`` is not today, or the bare ``since`` when it is not a
    time."""

    try:
        started = datetime.fromisoformat(since)

    except ValueError:
        return since or "Unknown"

    current = datetime.fromtimestamp(now)
    seconds = (current - started).total_seconds()
    hours, minutes = divmod(max(0, int(seconds // 60)), 60)
    duration = f"{hours} h {minutes:02d} min" if hours else f"{minutes} min"
    clock = f"{started:%H:%M:%S}"

    if started.date() != current.date():
        clock = f"{started:%Y-%m-%d} {clock}"

    return f"{clock} ({duration} ago)"


class JoinStatusSnapshot(HasTraits):
    """One poll of the keys, handed from the poller to the GUI thread."""

    #: The raw join lease and input lock values; None while absent.
    lease_value = Union(None, Bytes, Str)
    lock_value = Union(None, Bytes, Str)

    #: Why this computer's input lock is gone (overridden on the Pi, or it
    #: could not be set); "" while it holds, or holds none.
    lock_lost_notice = Str()

    #: Why the keys could not be read; "" when they were.
    error = Str()

    #: The poller's action count when the poll started: a snapshot older
    #: than the last action requested does not undo what it did.
    generation = Int()


class RemoteJoinStatus(HasTraits):
    """Who mirrors whom, and the input lock."""

    #: The portable whose Redis was joined, or the computer that joined it.
    role = Enum(ROLE_HOST, ROLE_CLIENT)

    #: What was joined (client only).
    joined = Instance(JoinedRemote, ())

    #: The computer holding the Pi's join lease.
    lease = Instance(RemoteJoinHolder, ())

    #: The computer holding the Pi's input lock.
    lock = Instance(RemoteJoinHolder, ())

    #: This computer's name, as the lease and the lock give it.
    this_host = Str()

    #: Client: the user's "Lock portable inputs" toggle.
    lock_inputs = Bool(False)

    #: Client: why the toggle turned itself off; "" since the user last
    #: turned it on.
    lock_notice = Str()

    #: Why the last poll could not read the keys; "" when it could.
    error = Str()

    #: Client: the link to the portable, mirrored from ``joined.link`` on
    #: the GUI thread.
    link_state = Enum(LINK_CONNECTED, LINK_RECONNECTING, LINK_LOST)

    #: Client: why the link went down; "" while connected.
    link_detail = Str()

    #: Client: another computer took the portable; the join will not
    #: come back.
    link_taken = Bool(False)

    #: Unix time (s) of the last snapshot; durations count to it.
    checked_at = Float()

    #: Host on a portable: the "Allow new computers to connect" switch.
    enrollment = Instance(NewComputerEnrollment, ())

    #: Whether the status-bar icon shows: on a portable always, so its
    #: switch can be reached; on another host only while a computer mirrors
    #: it.
    visible = Property(Bool, observe=["role", "lease.present", "enrollment.supported"])

    #: Whether the Pi's own inputs are locked right now.
    inputs_locked = Property(Bool, observe="lock.present")

    #: Material Symbols ligature of the status-bar icon.
    glyph = Property(
        Str, observe=["role", "inputs_locked", "lock_inputs", "link_state"]
    )

    #: CSS colour of the status-bar glyph.
    glyph_color = Property(
        Str,
        observe=[
            "role",
            "inputs_locked",
            "lock_inputs",
            "link_state",
            "lease.present",
            "enrollment.enabled",
        ],
    )

    #: The status-bar icon's tooltip.
    tooltip = Property(
        Str,
        observe=[
            "role",
            "lease.[host, present]",
            "inputs_locked",
            "joined.[name, host]",
            "lock_notice",
            "error",
            "link_state",
            "link_detail",
            "link_taken",
            "enrollment.enabled",
        ],
    )

    #: Details rows; see each getter.
    lease_text = Property(Str, observe=["role", "lease.[host, user]", "this_host"])
    lease_since_text = Property(Str, observe=["lease.since", "checked_at"])
    lock_text = Property(Str, observe=["lock.[host, since]", "checked_at"])
    pi_text = Property(Str, observe="joined.[name, host]")
    versions_text = Property(Str, observe="joined.[local_version, remote_version]")
    tunnel_text = Property(Str, observe="joined.local_port")
    connected_since_text = Property(Str, observe=["joined.since", "checked_at"])

    #: What the Pi's input-lock overlay says.
    lock_message = Property(Str, observe="lock.host")

    def _this_host_default(self):
        return this_host_name()

    # --- Snapshots -----------------------------------------------------------

    def apply_snapshot(self, snapshot, now, keys_current=True):
        """Take a poll of the keys made at unix time ``now``; with
        ``keys_current`` False only its news of a lost lock."""
        self.error = snapshot.error

        # Unread keys keep what was last known.
        if keys_current and not snapshot.error:
            self.lease.update_from_value(snapshot.lease_value)
            self.lock.update_from_value(snapshot.lock_value)

        if snapshot.lock_lost_notice:
            self.lock_notice = snapshot.lock_lost_notice
            self.lock_inputs = False

        self.checked_at = now

    # --- Property getters ----------------------------------------------------

    def _get_visible(self):
        return (
            self.role == ROLE_CLIENT or self.lease.present or self.enrollment.supported
        )

    def _get_inputs_locked(self):
        return self.lock.present

    def _get_glyph(self):
        if self.role == ROLE_HOST:
            return HOST_LOCKED_GLYPH if self.inputs_locked else HOST_GLYPH

        if self.link_state == LINK_RECONNECTING:
            return CLIENT_RECONNECTING_GLYPH

        if self.link_state == LINK_LOST:
            return CLIENT_LOST_GLYPH

        return CLIENT_LOCKED_GLYPH if self.lock_inputs else CLIENT_GLYPH

    def _get_glyph_color(self):
        if self.role == ROLE_CLIENT and self.link_state == LINK_RECONNECTING:
            return RECONNECTING_GLYPH_COLOR

        if self.role == ROLE_CLIENT and self.link_state == LINK_LOST:
            return LOST_GLYPH_COLOR

        locked = self.inputs_locked if self.role == ROLE_HOST else self.lock_inputs

        if locked:
            return LOCKED_GLYPH_COLOR

        # A portable no computer mirrors: teal while new ones may sign in.
        if self.role == ROLE_HOST and not self.lease.present:
            return (
                ENROLLMENT_GLYPH_COLOR if self.enrollment.enabled else IDLE_GLYPH_COLOR
            )

        return JOINED_GLYPH_COLOR

    def _get_tooltip(self):
        if self.role == ROLE_HOST:
            mirrored = self.lease.present
            lines = [f"Mirrored by {self.lease.host}" if mirrored else "Not mirrored"]

            if self.inputs_locked:
                lines.append("Inputs locked")

            if self.enrollment.enabled:
                lines.append(
                    f"New computers can connect — {self.enrollment.countdown_text}"
                )

        else:
            lines = [f"Joined {self.joined.name} ({self.joined.host})"]
            lines.extend(self._link_lines())

            if self.lock_notice:
                lines.append(self.lock_notice)

        if self.error:
            lines.append(f"Status unknown: {self.error}")

        return "\n".join(lines)

    def _link_lines(self):
        """Tooltip lines on the link to the portable while it is down."""

        if self.link_taken:
            return ["Another computer took the portable; join it again to resume"]

        if self.link_state == LINK_RECONNECTING:
            detail = f" ({self.link_detail})" if self.link_detail else ""

            return [f"Reconnecting to {self.joined.name}…{detail}"]

        if self.link_state == LINK_LOST:
            return ["Portable unreachable; still retrying"]

        return []

    def _get_lease_text(self):
        lease = self.lease

        if not lease.present:
            return "Not held"

        if self.role == ROLE_CLIENT and lease.host == self.this_host:
            return "Held by this computer"

        return f"{lease.host} as {lease.user}" if lease.user else lease.host

    def _get_lease_since_text(self):
        return since_text(self.lease.since, self.checked_at) if self.lease.since else ""

    def _get_lock_text(self):
        if not self.lock.present:
            return "Not locked"

        since = since_text(self.lock.since, self.checked_at)

        return f"Locked from {self.lock.host} since {since}"

    def _get_pi_text(self):
        return f"{self.joined.name} ({self.joined.host})"

    def _get_versions_text(self):
        local = self.joined.local_version or "unknown"
        remote = self.joined.remote_version or "unknown"

        if local == remote:
            return f"{remote} on both"

        return f"{remote} on the portable, {local} here"

    def _get_tunnel_text(self):
        return f"localhost:{self.joined.local_port}"

    def _get_connected_since_text(self):
        return since_text(self.joined.since, self.checked_at)

    def _get_lock_message(self):
        return f"Controlled from {self.lock.host} — inputs locked"
