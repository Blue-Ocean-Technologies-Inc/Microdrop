# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free Traits model holding sanitized channel access status for the UI."""

# Standard library imports.
from datetime import datetime
from time import time_ns

# Enthought library imports.
from traits.api import Any, Bool, Dict, Event, HasTraits, Instance, Int, List, Str

# Microdrop package imports.
from plugin_access_controller.consts import (
    AccessStatusMessage,
    ChannelEligibility,
    ChannelStatus,
    ChannelVisibility,
)

# Microdrop utils imports.
from microdrop_utils.plugin_access import get_environment_id
from microdrop_utils.plugin_access_decisions import (
    LOCK_PENDING,
    LOCK_SIGN_IN,
    RETRYABLE_LOCK_KINDS,
)
from microdrop_utils.plugin_access_identity import is_older_snapshot, parse_utc
from microdrop_utils.plugin_sources import (
    channel_host,
    channel_name,
    normalize_channel_url,
)

#: Appended to the lock reason of rows whose lock glyph checks access again.
RETRY_HINT = "Click to retry."


def lock_tooltip_for_channel(channel_url, reason="", kind=LOCK_SIGN_IN):
    """Lock tooltip of a row: the sign-in wording naming the channel and host
    when signing in unlocks it, otherwise ``reason`` itself."""
    if kind == LOCK_PENDING:
        return f"{pending_tooltip_for_channel(channel_url)} {RETRY_HINT}"

    if kind in RETRYABLE_LOCK_KINDS:
        return f"{reason or 'Could not check access.'} {RETRY_HINT}"

    if kind != LOCK_SIGN_IN:
        return reason or "This plugin is locked."

    normalized = normalize_channel_url(channel_url) if channel_url else ""
    name = channel_name(normalized) if normalized else ""
    host = channel_host(normalized) if normalized else ""

    if name and host:
        return f"Sign in to {name} on {host} to use this plugin."

    return reason or "Sign in to use this plugin."


def pending_tooltip_for_channel(channel_url):
    """Tooltip of a row whose channel access is still being checked."""
    normalized = normalize_channel_url(channel_url) if channel_url else ""
    channel = channel_name(normalized) if normalized else ""

    return f"Checking access to {channel}…" if channel else "Checking access…"


def unlock_tooltip_for_channel(channel_url, name):
    """Sign-in action tooltip, also the accessible name, for unlocking ``name``."""
    normalized = normalize_channel_url(channel_url) if channel_url else ""
    channel = channel_name(normalized) if normalized else ""
    host = channel_host(normalized) if normalized else ""

    if channel and host:
        return f"Sign in to {channel} on {host} to unlock {name}."

    return f"Sign in to unlock {name}."


def locked_choice_tooltip(name, enabled, kind=LOCK_SIGN_IN, reason=""):
    """Tooltip, also the accessible name, of a locked group's frozen choice:
    the sign-in instruction for sign-in locks, a checking note while access is
    pending, otherwise the row's own lock ``reason``."""
    state = "enabled" if enabled else "disabled"

    if kind == LOCK_PENDING:
        return f"{name}: checking access. Saved setting is {state}."

    if kind != LOCK_SIGN_IN:
        return f"{name} is locked. Saved setting is {state}. {reason}".rstrip()

    if enabled:
        return (
            f"{name} is locked. Saved setting is enabled. "
            "Sign in to use it or change this setting."
        )

    return (
        f"{name} is locked. Saved setting is disabled. Sign in to change this setting."
    )


class PluginAccessModel(HasTraits):
    """Frontend model of sanitized per-channel access status and lock state."""

    #: Local installation identifier; foreign snapshots are ignored.
    environment_id = Str()

    #: Highest revision applied from backend snapshots.
    revision = Int(0)

    #: When the backend built the applied snapshot; orders equal revisions.
    checked_at = Instance(datetime)

    #: Normalized channel URL -> ChannelStatus.
    channels = Dict(Str, Any)

    #: True while a protocol run is active (defers unloading locked plugins).
    protocol_running = Bool(False)

    #: Group names waiting to unload once the running protocol ends.
    deferred_unload_groups = List(Str)

    #: Monotonic per-host generation counter for local credential announcements.
    host_generations = Dict(Str, Int)

    #: True once the backend has finished its first startup probe round.
    initial_probe_complete = Bool(False)

    #: Fired after any snapshot updates this model.
    status_changed = Event()

    def _environment_id_default(self):
        return get_environment_id()

    def next_host_generation(self, host):
        """Return a generation ordered across frontend sessions by wall time."""
        clean_host = (host or "").strip().lower()
        next_gen = max(time_ns(), self.host_generations.get(clean_host, 0) + 1)
        self.host_generations[clean_host] = next_gen

        return next_gen

    def apply_snapshot(self, message):
        """Apply ``AccessStatusMessage`` if it matches ``self.environment_id``
        and is not older than ``self.revision``. Returns True when applied."""
        if not isinstance(message, AccessStatusMessage):
            message = AccessStatusMessage.model_validate(message)

        if message.environment_id != self.environment_id:
            return False

        checked_at = parse_utc(message.checked_at)

        if is_older_snapshot(
            message.revision, checked_at, self.revision, self.checked_at
        ):
            return False

        updated = {}

        for url, status in message.channels.items():
            normalized = normalize_channel_url(status.channel_url or url)
            updated[normalized] = status
            host = channel_host(normalized)

            if host:
                self.host_generations[host] = max(
                    self.host_generations.get(host, 0), status.generation
                )

        self.revision = message.revision
        self.checked_at = checked_at
        self.initial_probe_complete = bool(message.initial_probe_complete)
        self.channels = updated
        self.status_changed = True

        return True

    def channel_status(self, channel_url):
        """Return ``ChannelStatus`` for ``channel_url``, or None if unknown."""
        if not channel_url:
            return None

        return self.channels.get(normalize_channel_url(channel_url))

    def is_channel_locked(self, channel_url):
        """True when ``channel_url`` is known to be locked."""
        status = self.channel_status(channel_url)

        if status is None:
            return False

        return status.eligibility is ChannelEligibility.LOCKED

    def locked_channels(self):
        """Return all currently locked ``ChannelStatus`` entries."""
        return [
            status
            for status in self.channels.values()
            if isinstance(status, ChannelStatus)
            and status.eligibility is ChannelEligibility.LOCKED
            and status.visibility is not ChannelVisibility.PUBLIC
        ]
