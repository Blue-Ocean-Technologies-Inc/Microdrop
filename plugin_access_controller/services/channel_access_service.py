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
from datetime import timedelta

# Enthought library imports.
from traits.api import Callable, Dict, HasTraits, Instance, Int, Str

# Microdrop utils imports.
from microdrop_utils.plugin_access_identity import (
    CLOCK_ROLLBACK_SKEW_SECONDS,
    parse_utc,
    utc_now,
)
from microdrop_utils.plugin_sources import (
    DEFAULT_PUBLIC_CHANNEL_URL,
    channel_host,
    channel_name,
    channel_url_carries_credentials,
    normalize_channel_url,
)

# Local imports.
from ..consts import (
    VALIDATION_PERSIST_INTERVAL_S,
    ZERO_GRACE_GRANT_S,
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
from .channel_status_builders import (
    GRANTED,
    format_utc,
    grace_status,
    locked_status,
    not_found_status,
    unverified_sign_in,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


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
    clock = Callable(utc_now)

    #: Injectable grace-window provider returning seconds.
    grace_seconds_provider = Callable(read_offline_grace_seconds)

    #: Monotonic revision number persisted with the environment's state.
    revision = Int(0)

    #: Count of renewed grants written to disk without a revision bump; the
    #: controller republishes when it advances so consumers renew deadlines.
    renewals_saved = Int(0)

    #: Per-host credential generation counter (kept inside this service).
    host_generations = Dict(Str, Int)

    #: Normalized channel URL -> ChannelStatus.
    channels = Dict(Str, Instance(ChannelStatus))

    def __init__(self, **traits):
        super().__init__(**traits)
        self._lock = threading.RLock()
        self._in_flight = set()
        self._signed_out_hosts = set()
        self._persisted_at = None
        self._validation_unsaved = False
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
                self.channels = {
                    url: unverified_sign_in(status) for url, status in channels.items()
                }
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

    def _within_grace(self, previous, expected_gen, now, *, allow_online=False):
        """True when ``previous`` has an unexpired grant for ``expected_gen``."""
        if previous is None or previous.generation != expected_gen:
            return False

        validated = parse_utc(previous.last_validated_utc)

        if validated is None:
            return False

        grace_s = max(0, int(self.grace_seconds_provider()))

        if grace_s == 0:
            if (
                not allow_online
                or previous.eligibility is not ChannelEligibility.ALLOWED
            ):
                return False

            grace_s = ZERO_GRACE_GRANT_S

        hard_deadline = validated + timedelta(seconds=grace_s)
        stored_deadline = parse_utc(previous.valid_until_utc)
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
        cannot survive. On sign-in, grants keep their original deadline until
        the follow-up probe so running plugins stay loaded, but are marked
        ``revalidation_pending``: a restart before an authorised probe locks.
        """
        clean_host = (host or "").strip().lower()

        if not clean_host:
            return None

        with self._lock:
            next_gen = int(generation)

            if next_gen <= self.host_generations.get(clean_host, -1):
                return None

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
                    self.channels[url] = locked_status(
                        url,
                        ChannelVisibility.PRIVATE,
                        next_gen,
                        f"Signed out of {clean_host}.",
                    )
                elif status.eligibility in GRANTED:
                    self.channels[url] = status.model_copy(
                        update={"generation": next_gen, "revalidation_pending": True}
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
                or current.lock_kind != new_status.lock_kind
                or self._revives_lapsed_grant(current, new_status, gen)
            )
            self.channels[normalized] = new_status

            if status_changed:
                self.revision += 1
                self._persist_locked()
            elif self._renews_private_grant(current, new_status) or (
                self._validation_unsaved
            ):
                # A confirmed sign-in is saved at once: a restart before the
                # throttled save would otherwise lock the channel.
                confirmed = current.revalidation_pending and not (
                    new_status.revalidation_pending
                )
                self._persist_renewal_locked(immediately=confirmed)

            return new_status

    def _revives_lapsed_grant(self, current, new_status, gen):
        """True when an authorised probe renews a grant whose grace had lapsed,
        which published snapshots already reported as locked."""
        return self._renews_private_grant(current, new_status) and not (
            self._within_grace(current, gen, self.clock(), allow_online=True)
        )

    @staticmethod
    def _renews_private_grant(current, new_status):
        """True when an authorised probe advanced a private grant's validation."""
        return (
            new_status.visibility is ChannelVisibility.PRIVATE
            and new_status.eligibility is ChannelEligibility.ALLOWED
            and new_status.last_validated_utc != current.last_validated_utc
        )

    def _persist_renewal_locked(self, *, immediately=False):
        """Save a renewed grant without a revision bump, at most once per
        ``VALIDATION_PERSIST_INTERVAL_S`` unless ``immediately`` or the last
        write failed; ``flush`` saves the rest."""
        self._validation_unsaved = True
        last = self._persisted_at
        interval = timedelta(seconds=VALIDATION_PERSIST_INTERVAL_S)
        due = last is None or self.clock() - last >= interval

        if (immediately or due) and self._persist_locked():
            self.renewals_saved += 1

    def flush(self):
        """Save a renewed grant the throttle has not written yet."""
        with self._lock:
            if self._validation_unsaved:
                self._persist_locked()

    def _evaluate_channel(self, normalized, host, gen, previous):
        """Run anonymous (and, if private, authenticated) probes for one channel."""
        now = self.clock()
        anon = self.probe.probe_anonymous(normalized)

        if anon is AnonymousProbeOutcome.PUBLIC:
            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PUBLIC,
                eligibility=ChannelEligibility.ALLOWED,
                reason="",
                generation=gen,
                last_validated_utc=format_utc(now),
                valid_until_utc=None,
            )

        if anon is AnonymousProbeOutcome.PRIVATE:
            return self._evaluate_private(normalized, host, gen, previous, now)

        # 404 or transient error on anonymous probe: retain previous classification.
        prev_visibility = (
            previous.visibility if previous is not None else ChannelVisibility.UNKNOWN
        )

        if prev_visibility is ChannelVisibility.PUBLIC:
            return previous.model_copy(
                update={
                    "channel_url": normalized,
                    "eligibility": ChannelEligibility.ALLOWED,
                    "reason": "",
                    "valid_until_utc": None,
                }
            )

        if prev_visibility is ChannelVisibility.PRIVATE:
            if self._within_grace(previous, gen, now):
                return grace_status(normalized, previous)

            if anon is AnonymousProbeOutcome.NOT_FOUND:
                return not_found_status(normalized, gen)

            reason = f"Sign in to {channel_name(normalized)} on {host}."

            return locked_status(normalized, ChannelVisibility.PRIVATE, gen, reason)

        reason = "Channel visibility could not be verified."

        return locked_status(normalized, ChannelVisibility.UNKNOWN, gen, reason)

    def _evaluate_private(self, normalized, host, gen, previous, now):
        """Evaluate authenticated access for a channel classified as private."""
        with self._lock:
            is_signed_out = host in self._signed_out_hosts

        if is_signed_out:
            return locked_status(
                normalized, ChannelVisibility.PRIVATE, gen, f"Signed out of {host}."
            )

        auth = self.probe.probe_authenticated(normalized)

        if auth is AuthCheckOutcome.AUTHORIZED:
            grace_s = max(0, int(self.grace_seconds_provider()))
            validated = self.clock()
            valid_until = format_utc(
                validated + timedelta(seconds=grace_s or ZERO_GRACE_GRANT_S)
            )

            return ChannelStatus(
                channel_url=normalized,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=ChannelEligibility.ALLOWED,
                reason="",
                generation=gen,
                last_validated_utc=format_utc(validated),
                valid_until_utc=valid_until,
            )

        if auth is AuthCheckOutcome.NOT_FOUND:
            return not_found_status(normalized, gen)

        # Only a transient failure of the authenticated check allows grace.
        denied = auth in (AuthCheckOutcome.DENIED, AuthCheckOutcome.MISSING_CREDENTIAL)

        if not denied and self._within_grace(previous, gen, now):
            return grace_status(normalized, previous)

        reason = f"Sign in to {channel_name(normalized)} on {host}."

        return locked_status(normalized, ChannelVisibility.PRIVATE, gen, reason)

    def build_status_message(self, *, initial_probe_complete=True):
        """Return a sanitized ``AccessStatusMessage``, expiring stale grants."""
        now = self.clock()

        with self._lock:
            snapshot = {}

            for url, status in self.channels.items():
                if (
                    status.visibility is ChannelVisibility.PRIVATE
                    and status.eligibility in GRANTED
                    and not self._within_grace(
                        status,
                        self.host_generations.get(channel_host(url), 0),
                        now,
                        allow_online=True,
                    )
                ):
                    snapshot[url] = status.model_copy(
                        update={
                            "eligibility": ChannelEligibility.LOCKED,
                            "reason": f"Offline grace expired for {channel_name(url)}.",
                        }
                    )
                else:
                    snapshot[url] = status

            return AccessStatusMessage(
                environment_id=self.environment_id,
                origin=self.origin,
                revision=self.revision,
                checked_at=format_utc(now),
                initial_probe_complete=bool(initial_probe_complete),
                signed_out_hosts=sorted(self._signed_out_hosts),
                channels=snapshot,
            )

    def _persist_locked(self):
        """Save the state, leaving a failed write to retry; return success."""
        if not self.environment_id:
            return False

        channels = self.channels

        if self.grace_seconds_provider() <= 0:
            # An online-only grant must be verified again after a restart.
            channels = {
                url: locked_status(
                    url,
                    status.visibility,
                    status.generation,
                    "Online access check required.",
                )
                if status.visibility is ChannelVisibility.PRIVATE
                and status.eligibility in GRANTED
                else status
                for url, status in channels.items()
            }

        saved = self.store.save(
            self.environment_id,
            self.revision,
            self.host_generations,
            channels,
            signed_out_hosts=self._signed_out_hosts,
        )

        self._persisted_at = self.clock() if saved else None
        self._validation_unsaved = not saved

        return saved
