# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free state of the portable's "Allow new computers to connect" switch.

While it is on, the portable's sshd accepts password sign-in, so a computer
can log in once to add its key; the root helper turns it off again after a
fixed window. No IO: the enrollment service hands in each answer of the
helper on the GUI thread, and a monotonic clock tick for the countdown.
"""

# Enthought library imports.
from traits.api import Bool, Float, HasTraits, Int, List, Property, Str, Union

# Microdrop utils imports.
from microdrop_utils.remote_join_keys import this_host_name

# Local imports.
from ..consts import SSH_ENROLLMENT_CHECKING_HINT, SSH_ENROLLMENT_NOT_SET_UP_HINT


class EnrollmentStatus(HasTraits):
    """One answer of the helper, handed from the service to the GUI thread."""

    #: Whether the helper is installed and sudo lets this user run it.
    available = Bool(False)

    #: Whether sshd accepts password sign-in.
    enabled = Bool(False)

    #: Seconds until the helper's timer turns sign-in off; None without one.
    remaining_s = Union(None, Int)

    #: Whether ``enabled`` and ``remaining_s`` are the helper's answer; False
    #: when the call failed before it answered, so the last known state
    #: stands.
    state_known = Bool(True)

    #: Monotonic time (s) of the answer; ``remaining_s`` counts from it.
    checked_at = Float()

    #: ``"<key type> SHA256:<hash>"`` per host key (read while enabled).
    host_keys = List(Str)

    #: The portable's addresses (read while enabled).
    addresses = List(Str)

    #: Why the last change or read failed; "" when it did not.
    error = Str()

    #: The service's request count when the answer was asked for: an answer
    #: older than the last request does not undo the toggle.
    generation = Int()


class NewComputerEnrollment(HasTraits):
    """The switch, the helper's state and what a joining computer needs."""

    #: Whether this MicroDrop offers the switch: a portable no computer
    #: joins from here.
    supported = Bool(False)

    #: Whether the helper answered: installed, and allowed by sudo.
    available = Bool(False)

    #: Why the switch is disabled; "" while it can be used.
    hint = Str(SSH_ENROLLMENT_CHECKING_HINT)

    #: The user's switch; follows the helper's state between changes.
    allowed = Bool(False)

    #: Whether sshd accepts password sign-in, as the helper last said.
    enabled = Bool(False)

    #: Whether a change the user asked for is still running.
    busy = Bool(False)

    #: Seconds left at ``checked_at``; None when no timer will end it.
    remaining_s = Union(None, Int)

    #: Monotonic time (s) of the helper's last answer.
    checked_at = Float()

    #: Monotonic time (s) of the last countdown tick.
    now = Float()

    #: ``"<key type> SHA256:<hash>"`` per host key, preferred type first.
    host_keys = List(Str)

    #: The portable's addresses.
    addresses = List(Str)

    #: This portable's host name.
    host_name = Str()

    #: Why the last change or read failed; "" when it did not.
    error = Str()

    #: Whether the switch can be used now.
    can_toggle = Property(Bool, observe=["available", "busy"])

    #: Seconds left now; None when no timer will end it.
    seconds_left = Property(
        Union(None, Int), observe=["remaining_s", "checked_at", "now"]
    )

    #: Details rows; see each getter.
    countdown_text = Property(Str, observe=["enabled", "seconds_left"])
    address_text = Property(Str, observe=["host_name", "addresses.items"])
    host_key_text = Property(Str, observe="host_keys.items")

    def _host_name_default(self):
        return this_host_name()

    def apply_status(self, status):
        """Take an answer of the helper; the switch follows it. One without
        the state keeps the last known state, the countdown included."""
        self.available = status.available
        self.hint = "" if status.available else SSH_ENROLLMENT_NOT_SET_UP_HINT
        self.error = status.error

        if status.state_known:
            self.remaining_s = status.remaining_s
            self.checked_at = status.checked_at
            self.now = status.checked_at
            self.host_keys = status.host_keys
            self.addresses = status.addresses
            self.enabled = status.enabled

        # The state first: the controller acts on a switch that differs.
        self.allowed = self.enabled
        self.busy = False

    # --- Property getters ----------------------------------------------------

    def _get_can_toggle(self):
        return self.available and not self.busy

    def _get_seconds_left(self):
        if self.remaining_s is None:
            return None

        return max(0, round(self.checked_at + self.remaining_s - self.now))

    def _get_countdown_text(self):
        if not self.enabled:
            return ""

        if self.seconds_left is None:
            return "On with no time limit (turned on outside MicroDrop)"

        minutes, seconds = divmod(self.seconds_left, 60)

        return f"Turns off in {minutes}:{seconds:02d}"

    def _get_address_text(self):
        if not self.addresses:
            return self.host_name

        return f"{self.host_name} ({', '.join(self.addresses)})"

    def _get_host_key_text(self):
        return "\n".join(self.host_keys) or "Unknown"
