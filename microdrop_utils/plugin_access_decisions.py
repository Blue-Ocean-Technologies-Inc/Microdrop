# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Per-channel access decisions of the activation gate."""

# Standard library imports.
from datetime import timedelta

# Local imports.
from .plugin_access_identity import CLOCK_ROLLBACK_SKEW_SECONDS, parse_utc
from .plugin_sources import (
    DEFAULT_PUBLIC_CHANNEL_URL,
    channel_host,
    channel_name,
    normalize_channel_url,
)

#: Why a decision is locked. Only ``LOCK_SIGN_IN`` is cured by signing in;
#: ``LOCK_PENDING`` and ``LOCK_UNVERIFIED`` by checking the channel again.
LOCK_SIGN_IN = "sign_in"
LOCK_PENDING = "pending"
LOCK_UNVERIFIED = "unverified"
LOCK_NOT_FOUND = "not_found"
LOCK_DEPENDENCY = "dependency"
LOCK_UNKNOWN_SOURCE = "unknown_source"

#: Every lock kind, the sign-in kind first as the default of row traits.
LOCK_KINDS = (
    LOCK_SIGN_IN,
    LOCK_PENDING,
    LOCK_UNVERIFIED,
    LOCK_NOT_FOUND,
    LOCK_DEPENDENCY,
    LOCK_UNKNOWN_SOURCE,
)

#: Lock kinds whose lock glyph checks the channel again instead of signing in.
RETRYABLE_LOCK_KINDS = (LOCK_PENDING, LOCK_UNVERIFIED)

#: Seconds an access request may go unanswered before a channel still being
#: checked is reported as not checked.
ACCESS_CHECK_TIMEOUT_S = 30


def _decision(
    authorized,
    channel_url="",
    visibility="public",
    eligibility="allowed",
    reason="",
    kind=LOCK_SIGN_IN,
):
    return {
        "authorized": authorized,
        "channel_url": channel_url,
        "visibility": visibility,
        "eligibility": eligibility,
        "reason": reason,
        "lock_kind": "" if authorized else kind,
    }


def decision_lock_kind(decision):
    """Return the lock kind of a locked ``decision``."""
    if decision.get("lock_kind"):
        return decision["lock_kind"]

    if decision.get("eligibility") == "pending":
        return LOCK_PENDING

    return LOCK_SIGN_IN


def unknown_source_decision(reason="Source channel could not be determined."):
    """Return the locked decision of a plugin whose source is unknown."""
    return _decision(False, "", "unknown", "locked", reason, LOCK_UNKNOWN_SOURCE)


def dependency_decision(channel_url, visibility, reason):
    """Return the locked decision of a plugin held back by a dependency."""
    return _decision(False, channel_url, visibility, "locked", reason, LOCK_DEPENDENCY)


class ChannelDecisionMixin:
    """Channel decision of ``ActivationGate`` (needs its ``_channels``,
    ``_signed_out_hosts``, ``_host_generations``, ``_access_requests`` and
    ``clock``)."""

    def note_access_requested(self, channels=None):
        """Start the answer timeout of a status request for ``channels``
        (None for every channel)."""
        now = self.clock()

        for url in channels or ("",):
            self._access_requests[normalize_channel_url(url) if url else ""] = now

    def _check_overdue(self, normalized):
        """True when the newest request covering ``normalized`` has gone
        unanswered for ``ACCESS_CHECK_TIMEOUT_S``."""
        requested = [
            self._access_requests[key]
            for key in (normalized, "")
            if key in self._access_requests
        ]

        if not requested:
            return False

        timeout = timedelta(seconds=ACCESS_CHECK_TIMEOUT_S)

        return self.clock() - max(requested) >= timeout

    def _pending_decision(self, normalized, visibility, reason=""):
        """Return the decision of a channel whose status has not arrived."""
        if self._check_overdue(normalized):
            return _decision(
                False,
                normalized,
                visibility,
                "locked",
                f"Could not check access to {channel_name(normalized)}.",
                LOCK_UNVERIFIED,
            )

        return _decision(
            False,
            normalized,
            visibility,
            "pending",
            reason or "Checking access…",
            LOCK_PENDING,
        )

    def channel_decision(self, channel_url):
        """Evaluate ``channel_url`` against local observations and the clock.

        Returns a dict with ``authorized``, ``channel_url``, ``visibility``,
        ``eligibility``, and ``reason``.
        """
        normalized = normalize_channel_url(channel_url)
        host = channel_host(normalized)
        record = self._channels.get(normalized)

        if not record:
            if normalized == normalize_channel_url(DEFAULT_PUBLIC_CHANNEL_URL):
                return _decision(True, normalized, "public", "allowed", "")

            return self._pending_decision(normalized, "unknown")

        visibility = str(record.get("visibility", "unknown")).lower()
        eligibility = str(record.get("eligibility", "locked")).lower()
        reason = str(record.get("reason") or "")

        if visibility == "public":
            return _decision(True, normalized, "public", "allowed", "")

        if visibility != "private":
            if eligibility == "pending":
                return self._pending_decision(normalized, visibility, reason)

            return _decision(
                False,
                normalized,
                visibility,
                "locked",
                reason or "Channel visibility could not be verified.",
                LOCK_UNVERIFIED,
            )

        if host and host in self._signed_out_hosts:
            return _decision(
                False, normalized, "private", "locked", f"Signed out of {host}."
            )

        if eligibility not in ("allowed", "grace"):
            return _decision(
                False,
                normalized,
                "private",
                "locked",
                reason or f"Sign in to {channel_name(normalized)} on {host}.",
                record.get("lock_kind") or LOCK_SIGN_IN,
            )

        expected_gen = self._host_generations.get(host, 0)

        try:
            record_gen = int(record.get("generation", 0))

        except (TypeError, ValueError):
            record_gen = -1

        if record_gen < expected_gen:
            return _decision(
                False, normalized, "private", "locked", f"Signed out of {host}."
            )

        validated = parse_utc(record.get("last_validated_utc"))
        deadline = parse_utc(record.get("valid_until_utc"))
        now = self.clock()
        skew = timedelta(seconds=CLOCK_ROLLBACK_SKEW_SECONDS)

        if validated is not None and now < validated - skew:
            return _decision(
                False,
                normalized,
                "private",
                "locked",
                f"System clock rolled back for {channel_name(normalized)}.",
            )

        if deadline is None or now > deadline:
            return _decision(
                False,
                normalized,
                "private",
                "locked",
                f"Offline grace expired for {channel_name(normalized)}.",
            )

        return _decision(True, normalized, "private", eligibility, reason)
