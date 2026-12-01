# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Run the portable's SSH enrollment helper off the GUI thread.

The helper (``system/microdrop-ssh-enrollment``) is the only part that
needs root; it runs through ``sudo -n``, so a portable without its sudoers
rule fails at once instead of prompting. Each call prints the resulting
state as JSON, which becomes an :class:`EnrollmentStatus` for the GUI
thread.

The thread reads the state once at start and whenever asked; while sign-in
is on it reads it every ``SSH_ENROLLMENT_POLL_INTERVAL_S`` (and just after
the timer is due) and ticks the countdown every ``SSH_ENROLLMENT_TICK_S``.
While it is off it sleeps until asked: every call is a sudo log line. A
read that fails (a timeout, the helper erring) leaves the last known state
standing and, while sign-in is on, is retried at the next interval.
"""

# Standard library imports.
import base64
import binascii
import hashlib
import json
import os
import queue
import subprocess
import threading
import time
from glob import glob

# Enthought library imports.
from pyface.api import GUI
from traits.api import Bool, Callable, Float, HasTraits, Instance, Int, Str

# Local imports.
from ..consts import (
    POLLER_STOP_TIMEOUT_S,
    SSH_ENROLLMENT_HELPER,
    SSH_ENROLLMENT_POLL_INTERVAL_S,
    SSH_ENROLLMENT_STATUS,
    SSH_ENROLLMENT_TICK_S,
    SSH_ENROLLMENT_TIMEOUT_S,
    SSH_HOST_KEY_GLOB,
    SSH_HOST_KEY_TYPE_ORDER,
)
from ..models.new_computer_enrollment import EnrollmentStatus

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: How sudo's own lines start, as against the helper's.
SUDO_ERROR_PREFIX = "sudo:"

#: What sudo -n says when it will not run the helper for this user (in the
#: C locale ``run_helper`` sets). Other sudo lines, such as "unable to
#: resolve host", are warnings printed before the helper runs.
SUDO_REFUSALS = (
    "a password is required",
    "a terminal is required",
    "is not allowed to execute",
    "is not in the sudoers file",
    "command not found",
)

#: Why a change or read failed when the helper took too long.
TIMEOUT_ERROR = "The portable didn't answer in time"


def run_helper(action):
    """Run the helper with ``action`` through ``sudo -n``.

    Returns
    -------
    subprocess.CompletedProcess
        With the helper's stdout and stderr as text.

    Raises
    ------
    subprocess.TimeoutExpired
        When it took longer than ``SSH_ENROLLMENT_TIMEOUT_S``.
    """

    try:
        return subprocess.run(
            ["sudo", "-n", SSH_ENROLLMENT_HELPER, action],
            capture_output=True,
            text=True,
            timeout=SSH_ENROLLMENT_TIMEOUT_S,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )

    except PermissionError as exc:
        # On a timeout run() kills sudo, which runs as root: the kill is
        # refused, and that hides the timeout.
        if isinstance(exc.__context__, subprocess.TimeoutExpired):
            raise exc.__context__ from None

        raise


def is_sudo_refusal(stderr):
    """Whether sudo itself refused to run the helper, as against warning
    before running it, or the helper failing."""

    return any(
        line.startswith(SUDO_ERROR_PREFIX)
        and any(refusal in line for refusal in SUDO_REFUSALS)
        for line in stderr.splitlines()
    )


def host_key_fingerprint_lines(paths):
    """Return ``"<key type> SHA256:<hash>"`` for each readable public host
    key in ``paths``, the type a joining computer prefers first.

    The hash is what ``ssh-keygen -lf`` prints, and what the joining
    computer's Confirm Host Key dialog shows next to the same key type.
    """
    keys = []

    for path in paths:
        try:
            with open(path, encoding="ascii") as file:
                key_type, blob = file.read().split()[:2]

            digest = hashlib.sha256(base64.b64decode(blob, validate=True)).digest()

        except (OSError, ValueError, binascii.Error) as exc:
            logger.warning(f"Could not read the host key {path}: {exc}")
            continue

        fingerprint = base64.b64encode(digest).decode().rstrip("=")
        keys.append((key_type, f"{key_type} SHA256:{fingerprint}"))

    def preference(key):
        key_type = key[0]

        if key_type in SSH_HOST_KEY_TYPE_ORDER:
            return SSH_HOST_KEY_TYPE_ORDER.index(key_type)

        return len(SSH_HOST_KEY_TYPE_ORDER)

    return [line for _, line in sorted(keys, key=preference)]


def read_host_keys():
    """Return this computer's host-key fingerprint lines."""
    return host_key_fingerprint_lines(sorted(glob(SSH_HOST_KEY_GLOB)))


def read_addresses():
    """Return this computer's network addresses (``hostname -I``)."""

    try:
        result = subprocess.run(
            ["hostname", "-I"],
            capture_output=True,
            text=True,
            timeout=SSH_ENROLLMENT_TIMEOUT_S,
            check=True,
        )

    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning(f"Could not read this portable's addresses: {exc}")

        return []

    return result.stdout.split()


def parse_helper_output(stdout):
    """Return ``(enabled, remaining_s)`` from the helper's JSON line.

    Raises
    ------
    ValueError
        When the line is not the helper's JSON.
    """
    state = json.loads(stdout.strip().splitlines()[-1])
    remaining_s = state["remaining_s"]

    if not isinstance(state["enabled"], bool) or not (
        remaining_s is None or isinstance(remaining_s, int)
    ):
        raise ValueError(f"unexpected state {state!r}")

    return state["enabled"], remaining_s


class SshEnrollmentService(HasTraits):
    """Turn password sign-in on and off and read its state off the GUI
    thread."""

    #: Called on the GUI thread with each EnrollmentStatus.
    on_status = Callable()

    #: Called on the GUI thread with the monotonic time, every tick while
    #: sign-in is on.
    on_tick = Callable()

    #: Runs the helper with an action; injectable for tests.
    runner = Callable(run_helper)

    #: Where the helper is installed; without it sudo is not even asked.
    helper_path = Str(SSH_ENROLLMENT_HELPER)

    #: Read the host-key lines and the addresses; injectable for tests.
    host_keys_reader = Callable(read_host_keys)
    addresses_reader = Callable(read_addresses)

    #: Returns the monotonic time (s); injectable for tests.
    clock = Callable(time.monotonic)

    #: Bumped on the GUI thread by every change requested; answers carry
    #: the value their poll started with.
    generation = Int()

    #: The thread while started.
    _thread = Instance(threading.Thread)

    _stopping = Instance(threading.Event, ())

    #: Set to poll at once instead of at the next tick.
    _wake = Instance(threading.Event, ())

    #: Helper actions waiting for the thread.
    _actions = Instance(queue.SimpleQueue, ())

    #: Set on the GUI thread to read the state at the next poll.
    _refresh = Bool(False)

    # --- Thread only ---------------------------------------------------------

    #: Whether sign-in was on at the last answer.
    _enabled = Bool(False)

    #: Monotonic time (s) of the next read while sign-in is on.
    _next_read_at = Float()

    #: The generation of the last answer handed on; -1 before the first.
    _answered_generation = Int(-1)

    #: Whether a missing helper was logged.
    _logged_unavailable = Bool(False)

    # --- Public interface ----------------------------------------------------

    def start(self):
        """Read the state now, then as described in the module docstring."""

        if self._thread is not None and self._thread.is_alive():
            return

        self._stopping.clear()
        self._thread = threading.Thread(
            target=self._run, name="ssh-enrollment", daemon=True
        )
        self._thread.start()

    def stop(self):
        """Stop the thread; an open window stays open until its timer."""

        if self._thread is None:
            return

        self._stopping.set()
        self._wake.set()
        self._thread.join(POLLER_STOP_TIMEOUT_S)

        if self._thread.is_alive():
            logger.warning("The SSH enrollment thread did not stop in time")

        self._thread = None

    def request_change(self, action):
        """Run the helper's ``on`` or ``off`` on the thread."""
        # Queued before the bump: a poll that saw the new generation has
        # run the action first.
        self._actions.put(action)
        self.generation += 1
        self._wake.set()

    def request_refresh(self):
        """Read the helper's state at once."""
        self._refresh = True
        self._wake.set()

    def poll_once(self):
        """Run the waiting changes and read the state when it is due.

        Returns
        -------
        EnrollmentStatus or None
            The answer to hand on, or None when nothing was due.
        """
        generation = self.generation
        status = self._run_pending_changes()
        refresh, self._refresh = self._refresh, False
        now = self.clock()

        due = (
            refresh
            or generation != self._answered_generation
            or (self._enabled and now >= self._next_read_at)
        )

        if status is None and not due:
            return None

        if status is None:
            status = self.call_helper(SSH_ENROLLMENT_STATUS)

        status.generation = generation
        self._answered_generation = generation

        # A failed read leaves the last known state standing; while sign-in
        # is on it is read again at the next interval.
        if not status.state_known:
            self._next_read_at = now + SSH_ENROLLMENT_POLL_INTERVAL_S

            return status

        if status.enabled:
            status.host_keys = self.host_keys_reader()
            status.addresses = self.addresses_reader()

        self._enabled = status.enabled
        self._next_read_at = now + self._read_interval(status)

        return status

    def call_helper(self, action):
        """Run the helper's ``action``; return the state it reports, or why
        it could not."""
        status = EnrollmentStatus(checked_at=self.clock(), state_known=False)

        if not os.path.isfile(self.helper_path):
            self._log_unavailable(f"{self.helper_path} is not installed")

            return status

        try:
            result = self.runner(action)

        except subprocess.TimeoutExpired:
            status.available = True
            status.error = TIMEOUT_ERROR
            logger.error(
                f"SSH enrollment helper {action} did not answer within "
                f"{SSH_ENROLLMENT_TIMEOUT_S} s"
            )

            return status

        except (OSError, subprocess.SubprocessError) as exc:
            self._log_unavailable(f"sudo could not run it: {exc}")

            return status

        stderr = result.stderr.strip()

        try:
            state = parse_helper_output(result.stdout)

        except (ValueError, KeyError, IndexError) as exc:
            state, parse_error = None, exc

        # sudo's warnings come before the helper's JSON: only without it can
        # sudo have refused to run the helper at all.
        if state is None and result.returncode != 0 and is_sudo_refusal(stderr):
            self._log_unavailable(stderr)

            return status

        status.available = True

        if state is not None:
            status.enabled, status.remaining_s = state
            status.state_known = True

        if result.returncode != 0:
            status.error = (
                stderr.splitlines()[-1] if stderr else "The SSH helper failed"
            )
            logger.error(f"SSH enrollment helper {action} failed: {stderr}")

        elif state is None:
            status.error = "The SSH helper gave an unexpected answer"
            logger.error(
                f"SSH enrollment helper {action} answered {result.stdout!r}: "
                f"{parse_error}"
            )

        return status

    # --- Protected interface -------------------------------------------------

    def _run(self):
        try:
            while not self._stopping.is_set():
                self._wake.clear()
                status = self.poll_once()

                if self._stopping.is_set():
                    break

                if status is not None:
                    GUI.invoke_later(self.on_status, status)

                elif self._enabled:
                    GUI.invoke_later(self.on_tick, self.clock())

                # While off, sleep until a request or stop wakes the thread.
                self._wake.wait(SSH_ENROLLMENT_TICK_S if self._enabled else None)

        except Exception:
            logger.exception("The SSH enrollment thread stopped")

    def _run_pending_changes(self):
        """Run the queued actions; return the last one's answer, if any."""
        status = None

        while True:
            try:
                action = self._actions.get_nowait()

            except queue.Empty:
                return status

            status = self._change(action)

    def _change(self, action):
        status = self.call_helper(action)

        if status.available and not status.error:
            logger.info(f"SSH password sign-in turned {action}")

            return status

        # The change failed part-way, or not at all: the switch shows what
        # the helper says now, with why.
        current = self.call_helper(SSH_ENROLLMENT_STATUS)
        current.error = status.error or current.error

        return current

    def _read_interval(self, status):
        """Seconds until the next read while sign-in is on: the poll
        interval, or just after the timer is due when that is sooner."""

        if status.remaining_s is None:
            return SSH_ENROLLMENT_POLL_INTERVAL_S

        return min(SSH_ENROLLMENT_POLL_INTERVAL_S, status.remaining_s + 1)

    def _log_unavailable(self, reason):
        if not self._logged_unavailable:
            logger.info(f"Allow new computers to connect is unavailable: {reason}")
            self._logged_unavailable = True
