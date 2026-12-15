# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free backend service managing channel visibility, grants, and grace."""

# Standard library imports.
import threading
from datetime import datetime, timedelta, timezone

# Enthought library imports.
from traits.api import Callable, Dict, HasTraits, Instance, Int, Str

# Microdrop utils imports.
from microdrop_utils.plugin_access_identity import CLOCK_ROLLBACK_SKEW_SECONDS
from microdrop_utils.plugin_sources import (
    DEFAULT_PUBLIC_CHANNEL_URL,
    channel_host,
    channel_name,
    channel_url_carries_credentials,
    normalize_channel_url,
)

# Local imports.
from ..consts import (
    AccessStatusMessage,
    ChannelEligibility,
    ChannelStatus,
    ChannelVisibility,
)
from ..preferences import read_offline_grace_seconds
from .access_store import AccessStore
from .channel_probe import (
    AnonymousProbeOutcome,
    AuthCheckOutcome,
    ChannelProbeService,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _utc_now():
    return datetime.now(timezone.utc)


def _format_utc(dt):
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_utc(value):
    if not value or not isinstance(value, str):
        return None

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))

    except ValueError:
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


class ChannelAccessService(HasTraits):
    """Owns channel visibility classification, credential generations, 7-day
    offline grace, coalescing of in-flight probes, and atomic persistence."""

    #: Persistent local installation id.
    environment_id = Str()

    #: This process's session listener queue.
    origin = Str()

    #: Atomic JSON persistence store.
    store = Instance(AccessStore, ())

    #: Anonymous and authenticated channel prober.
    probe = Instance(ChannelProbeService, ())

    #: Injectable UTC clock for pure unit tests.
    clock = Callable(_utc_now)

    #: Injectable grace-window provider returning seconds.
    grace_seconds_provider = Callable(read_offline_grace_seconds)

    #: Monotonic revision number persisted with the environment's state.
    revision = Int(0)

    #: Per-host credential generation counter (kept inside this service).
    host_generations = Dict(Str, Int)

    #: Normalized channel URL -> ChannelStatus.
    channels = Dict(Str, Instance(ChannelStatus))

    def __init__(self, **traits):
        super().__init__(**traits)
        self._lock = threading.RLock()
        self._in_flight = set()
        self._signed_out_hosts = set()
        self.reload_from_disk()

    def reload_from_disk(self):
        """Reload persisted observations and generations from ``store``."""
        with self._lock:
            if self.environment_id:
                (
                    revision,
                    generations,
                    channels,
                    signed_out_hosts,
                ) = self.store.load(self.environment_id)
                self.revision = revision
                self.host_generations = generations
                self.channels = channels
                self._signed_out_hosts = set(signed_out_hosts)

            self._seed_default_public_channel()

    def _seed_default_public_channel(self):
        """Seed the built-in public channel when no record exists for it."""
        default_url = normalize_channel_url(DEFAULT_PUBLIC_CHANNEL_URL)

        if default_url not in self.channels:
            self.channels[default_url] = ChannelStatus(
                channel_url=default_url,
                visibility=ChannelVisibility.PUBLIC,
                eligibility=ChannelEligibility.ALLOWED,
                reason="",
                generation=0,
                last_validated_utc=None,
                valid_until_utc=None,
            )

    def host_generation(self, host):
        """Return the current credential generation for ``host``."""
        clean_host = (host or "").strip().lower()

        with self._lock:
            return self.host_generations.get(clean_host, 0)

    def _within_grace(self, previous, expected_gen, now):
        """True when ``previous`` has an unexpired grant for ``expected_gen``."""
        if previous is None or previous.generation != expected_gen:
            return False

        validated = _parse_utc(previous.last_validated_utc)

        if validated is None:
            return False

        grace_s = max(0, int(self.grace_seconds_provider()))
        hard_deadline = validated + timedelta(seconds=grace_s)
        stored_deadline = _parse_utc(previous.valid_until_utc)
        effective_deadline = (
            min(hard_deadline, stored_deadline)
            if stored_deadline is not None
            else hard_deadline
        )

        skew = timedelta(seconds=CLOCK_ROLLBACK_SKEW_SECONDS)

        if now < validated - skew:
            return False

        return now <= effective_deadline

    def record_credentials_changed(self, host, generation, signed_out):
        """Advance ``host``'s generation; revoke private grants only on sign-out.

        Explicit sign-out ends any offline grace immediately so stale grants
        cannot survive. On sign-in (``signed_out=False``), existing records and
        grants are kept intact until the follow-up probe completes so running
        plugins are not unloaded mid-reverification.
        """
        clean_host = (host or "").strip().lower()

        if not clean_host:
            return self.build_status_message()

        with self._lock:
            current_gen = self.host_generations.get(clean_host, 0)
            next_gen = max(current_gen + 1, int(generation))
            self.host_generations[clean_host] = next_gen

            if signed_out:
                self._signed_out_hosts.add(clean_host)
            else:
                self._signed_out_hosts.discard(clean_host)

            for url, status in list(self.channels.items()):
                if channel_host(url) != clean_host:
                    continue

                if status.visibility is not ChannelVisibility.PRIVATE:
                    continue

                if signed_out:
                    self.channels[url] = ChannelStatus(
                        channel_url=url,
                        visibility=ChannelVisibility.PRIVATE,
                        eligibility=ChannelEligibility.LOCKED,
                        reason=f"Signed out of {clean_host}.",
                        generation=next_gen,
                        last_validated_utc=None,
                        valid_until_utc=None,
                    )
                elif status.eligibility in (
                    ChannelEligibility.ALLOWED,
                    ChannelEligibility.GRACE,
                ):
                    self.channels[url] = status.model_copy(
                        update={"generation": next_gen}
                    )

            if signed_out:
                self.revision += 1

            self._persist_locked()

            return self.build_status_message()

    def probe_channel(self, channel_url, *, expected_generation=None, force=False):
        """Probe ``channel_url`` and update state unless obsolete or coalesced.

        Returns the updated ``ChannelStatus``, or None when skipped because
        another probe for the same ``(channel, generation)`` is in flight or
        because the host's credential generation advanced before completion.
        """
        if channel_url_carries_credentials(channel_url):
            logger.warning("refusing to probe channel URL with embedded credentials")

            return None

        normalized = normalize_channel_url(channel_url)
        host = channel_host(normalized)

        with self._lock:
            current_gen = self.host_generations.get(host, 0)

            if expected_generation is not None and expected_generation < current_gen:
                return None

            gen = current_gen
            key = (normalized, gen)

            if not force and key in self._in_flight:
                return None

            self._in_flight.add(key)
            previous = self.channels.get(normalized)

        try:
            new_status = self._evaluate_channel(normalized, host, gen, previous)

        finally:
            with self._lock:
                self._in_flight.discard(key)

        with self._lock:
            if self.host_generations.get(host, 0) != gen:
                return None

            current = self.channels.get(normalized)
            status_changed = (
                current is None
                or current.visibility is not new_status.visibility
                or current.eligibility is not new_status.eligibility
            )
            self.channels[normalized] = new_status

            if status_changed:
                self.revision += 1
                self._persist_locked()

            return new_status

    def _evaluate_channel(self, normalized, host, gen, previous):
        """Run anonymous (and, if private, authenticated) probes for one channel."""
        now = self.clock()
        now_iso = _format_utc(now)
        anon = self.probe.probe_anonymous(normalized)

        if anon is AnonymousProbeOutcome.PUBLIC:
            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PUBLIC,
                eligibility=ChannelEligibility.ALLOWED,
                reason="",
                generation=gen,
                last_validated_utc=now_iso,
                valid_until_utc=None,
            )

        if anon is AnonymousProbeOutcome.PRIVATE:
            return self._evaluate_private(normalized, host, gen, previous, now)

        # 404 or transient error on anonymous probe: retain previous classification.
        prev_visibility = (
            previous.visibility if previous is not None else ChannelVisibility.UNKNOWN
        )

        if prev_visibility is ChannelVisibility.PUBLIC:
            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PUBLIC,
                eligibility=ChannelEligibility.ALLOWED,
                reason="",
                generation=previous.generation,
                last_validated_utc=previous.last_validated_utc,
                valid_until_utc=None,
            )

        if prev_visibility is ChannelVisibility.PRIVATE:
            if self._within_grace(previous, gen, now):
                return ChannelStatus(
                    channel_url=normalized,
                    visibility=ChannelVisibility.PRIVATE,
                    eligibility=ChannelEligibility.GRACE,
                    reason="Offline; using cached channel access.",
                    generation=previous.generation,
                    last_validated_utc=previous.last_validated_utc,
                    valid_until_utc=previous.valid_until_utc,
                )

            reason = (
                "Channel not found (HTTP 404)."
                if anon is AnonymousProbeOutcome.NOT_FOUND
                else f"Sign in to {channel_name(normalized)} on {host}."
            )

            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=ChannelEligibility.LOCKED,
                reason=reason,
                generation=gen,
                last_validated_utc=None,
                valid_until_utc=None,
            )

        return ChannelStatus(
            channel_url=normalized,
            visibility=ChannelVisibility.UNKNOWN,
            eligibility=ChannelEligibility.LOCKED,
            reason="Channel visibility could not be verified.",
            generation=gen,
            last_validated_utc=None,
            valid_until_utc=None,
        )

    def _evaluate_private(self, normalized, host, gen, previous, now):
        """Evaluate authenticated access for a channel classified as private."""
        with self._lock:
            is_signed_out = host in self._signed_out_hosts

        if is_signed_out:
            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=ChannelEligibility.LOCKED,
                reason=f"Signed out of {host}.",
                generation=gen,
                last_validated_utc=None,
                valid_until_utc=None,
            )

        auth = self.probe.probe_authenticated(normalized)
        now_iso = _format_utc(now)

        if auth is AuthCheckOutcome.AUTHORIZED:
            grace_s = max(0, int(self.grace_seconds_provider()))
            valid_until = _format_utc(now + timedelta(seconds=grace_s))

            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=ChannelEligibility.ALLOWED,
                reason="",
                generation=gen,
                last_validated_utc=now_iso,
                valid_until_utc=valid_until,
            )

        if auth in (AuthCheckOutcome.DENIED, AuthCheckOutcome.MISSING_CREDENTIAL):
            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=ChannelEligibility.LOCKED,
                reason=f"Sign in to {channel_name(normalized)} on {host}.",
                generation=gen,
                last_validated_utc=None,
                valid_until_utc=None,
            )

        if auth is AuthCheckOutcome.NOT_FOUND:
            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=ChannelEligibility.LOCKED,
                reason="Channel not found (HTTP 404).",
                generation=gen,
                last_validated_utc=None,
                valid_until_utc=None,
            )

        # Transient failure during authenticated check: allow grace if valid.
        if self._within_grace(previous, gen, now):
            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=ChannelEligibility.GRACE,
                reason="Offline; using cached channel access.",
                generation=previous.generation,
                last_validated_utc=previous.last_validated_utc,
                valid_until_utc=previous.valid_until_utc,
            )

        return ChannelStatus(
            channel_url=normalized,
            visibility=ChannelVisibility.PRIVATE,
            eligibility=ChannelEligibility.LOCKED,
            reason=f"Sign in to {channel_name(normalized)} on {host}.",
            generation=gen,
            last_validated_utc=None,
            valid_until_utc=None,
        )

    def build_status_message(self, *, initial_probe_complete=True):
        """Return a sanitized ``AccessStatusMessage``, expiring stale grants."""
        now = self.clock()

        with self._lock:
            snapshot = {}

            for url, status in self.channels.items():
                if (
                    status.visibility is ChannelVisibility.PRIVATE
                    and status.eligibility
                    in (ChannelEligibility.ALLOWED, ChannelEligibility.GRACE)
                    and not self._within_grace(
                        status,
                        self.host_generations.get(channel_host(url), 0),
                        now,
                    )
                ):
                    snapshot[url] = ChannelStatus(
                        channel_url=url,
                        visibility=ChannelVisibility.PRIVATE,
                        eligibility=ChannelEligibility.LOCKED,
                        reason=f"Offline grace expired for {channel_name(url)}.",
                        generation=status.generation,
                        last_validated_utc=status.last_validated_utc,
                        valid_until_utc=status.valid_until_utc,
                    )
                else:
                    snapshot[url] = status

            return AccessStatusMessage(
                environment_id=self.environment_id,
                origin=self.origin,
                revision=self.revision,
                checked_at=_format_utc(now),
                initial_probe_complete=bool(initial_probe_complete),
                signed_out_hosts=sorted(self._signed_out_hosts),
                channels=snapshot,
            )

    def _persist_locked(self):
        if not self.environment_id:
            return

        self.store.save(
            self.environment_id,
            self.revision,
            self.host_generations,
            self.channels,
            signed_out_hosts=self._signed_out_hosts,
        )
