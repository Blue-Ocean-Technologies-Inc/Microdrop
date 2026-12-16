# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for ChannelAccessService and AccessStore with fake clocks."""

# Standard library imports.
from datetime import datetime, timedelta, timezone

# Microdrop package imports.
from plugin_access_controller.consts import (
    RECHECK_INTERVAL_S,
    ChannelEligibility,
    ChannelVisibility,
)
from plugin_access_controller.services.access_store import AccessStore
from plugin_access_controller.services.channel_access_service import (
    ChannelAccessService,
)
from plugin_access_controller.services.channel_probe import (
    AnonymousProbeOutcome,
    AuthCheckOutcome,
    ChannelProbeService,
)

PRIVATE_CHANNEL = "https://prefix.dev/org/lab"
PUBLIC_CHANNEL = "https://prefix.dev/microdrop-plugins"


class _FakeClock:
    def __init__(self, start=None):
        self.now = start or datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now

    def advance(self, **kwargs):
        self.now = self.now + timedelta(**kwargs)


class _FakeProbe(ChannelProbeService):
    def __init__(
        self, anon=AnonymousProbeOutcome.PRIVATE, auth=AuthCheckOutcome.AUTHORIZED
    ):
        super().__init__()
        self._anon = anon
        self._auth = auth

    def probe_anonymous(self, _channel_url):
        return self._anon

    def probe_authenticated(self, _channel_url):
        return self._auth


def _make_service(tmp_path, clock, probe, grace_days=7):
    store = AccessStore(path=tmp_path / "plugin_access.json")

    return ChannelAccessService(
        environment_id="env-test",
        origin="listener.1",
        store=store,
        probe=probe,
        clock=clock,
        grace_seconds_provider=lambda: grace_days * 86400,
    )


def test_classification_transitions_and_persistence(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(anon=AnonymousProbeOutcome.PUBLIC)
    service = _make_service(tmp_path, clock, probe)

    status = service.probe_channel(PUBLIC_CHANNEL)

    assert status.visibility is ChannelVisibility.PUBLIC
    assert status.eligibility is ChannelEligibility.ALLOWED

    # Transient failure retains public classification.
    probe._anon = AnonymousProbeOutcome.TRANSIENT_ERROR
    offline_status = service.probe_channel(PUBLIC_CHANNEL)

    assert offline_status.visibility is ChannelVisibility.PUBLIC
    assert offline_status.eligibility is ChannelEligibility.ALLOWED

    # Reload from disk into a fresh service preserves state.
    reloaded = _make_service(tmp_path, clock, probe)

    assert reloaded.revision == service.revision
    assert reloaded.channels[PUBLIC_CHANNEL].visibility is ChannelVisibility.PUBLIC


def test_private_channel_seven_day_grace_and_expiry(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(
        anon=AnonymousProbeOutcome.PRIVATE,
        auth=AuthCheckOutcome.AUTHORIZED,
    )
    service = _make_service(tmp_path, clock, probe, grace_days=7)

    allowed = service.probe_channel(PRIVATE_CHANNEL)

    assert allowed.eligibility is ChannelEligibility.ALLOWED

    # 6 days offline: still within 7-day grace, grace deadline not extended.
    clock.advance(days=6)
    probe._anon = AnonymousProbeOutcome.TRANSIENT_ERROR
    grace = service.probe_channel(PRIVATE_CHANNEL)

    assert grace.eligibility is ChannelEligibility.GRACE
    assert grace.valid_until_utc == allowed.valid_until_utc

    # 2 more days (8 total): grace expired -> locked.
    clock.advance(days=2)
    expired = service.probe_channel(PRIVATE_CHANNEL)

    assert expired.eligibility is ChannelEligibility.LOCKED


def test_zero_grace_allows_online_access_until_recheck(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe()
    service = _make_service(tmp_path, clock, probe, grace_days=0)
    service.probe_channel(PRIVATE_CHANNEL)

    # A recheck lands a full interval plus probe latency after the grant.
    clock.advance(seconds=RECHECK_INTERVAL_S + 60)

    live = service.build_status_message().channels[PRIVATE_CHANNEL]
    assert live.eligibility is ChannelEligibility.ALLOWED

    restarted = _make_service(tmp_path, clock, probe, grace_days=0)
    assert restarted.channels[PRIVATE_CHANNEL].eligibility is ChannelEligibility.LOCKED

    probe._auth = AuthCheckOutcome.TRANSIENT_ERROR
    offline = service.probe_channel(PRIVATE_CHANNEL)
    assert offline.eligibility is ChannelEligibility.LOCKED


def test_zero_grace_grant_lapses_after_two_recheck_intervals(tmp_path):
    clock = _FakeClock()
    service = _make_service(tmp_path, clock, _FakeProbe(), grace_days=0)
    service.probe_channel(PRIVATE_CHANNEL)

    clock.advance(seconds=2 * RECHECK_INTERVAL_S + 1)

    lapsed = service.build_status_message().channels[PRIVATE_CHANNEL]
    assert lapsed.eligibility is ChannelEligibility.LOCKED


def test_stale_sign_out_does_not_override_newer_sign_in(tmp_path):
    service = _make_service(tmp_path, _FakeClock(), _FakeProbe())
    service.probe_channel(PRIVATE_CHANNEL)
    service.record_credentials_changed("prefix.dev", generation=11, signed_out=False)

    for stale_generation in (10, 11):
        service.record_credentials_changed(
            "prefix.dev", generation=stale_generation, signed_out=True
        )

    snapshot = service.build_status_message()
    assert "prefix.dev" not in snapshot.signed_out_hosts
    assert snapshot.channels[PRIVATE_CHANNEL].eligibility is ChannelEligibility.ALLOWED
    assert service.host_generation("prefix.dev") == 11


def test_sign_out_and_denial_end_grace_immediately(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(
        anon=AnonymousProbeOutcome.PRIVATE,
        auth=AuthCheckOutcome.AUTHORIZED,
    )
    service = _make_service(tmp_path, clock, probe, grace_days=7)
    service.probe_channel(PRIVATE_CHANNEL)

    # Explicit sign-out locks immediately and clears grace.
    msg = service.record_credentials_changed(
        "prefix.dev", generation=1, signed_out=True
    )

    assert msg.channels[PRIVATE_CHANNEL].eligibility is ChannelEligibility.LOCKED
    assert msg.channels[PRIVATE_CHANNEL].valid_until_utc is None

    # Going offline after sign-out does not restore grace.
    probe._anon = AnonymousProbeOutcome.TRANSIENT_ERROR
    still_locked = service.probe_channel(PRIVATE_CHANNEL)

    assert still_locked.eligibility is ChannelEligibility.LOCKED

    # Re-authorize after explicit sign-in, then receive 401/403 denial -> locks.
    service.record_credentials_changed("prefix.dev", generation=2, signed_out=False)
    probe._anon = AnonymousProbeOutcome.PRIVATE
    probe._auth = AuthCheckOutcome.AUTHORIZED
    assert (
        service.probe_channel(PRIVATE_CHANNEL).eligibility is ChannelEligibility.ALLOWED
    )

    probe._auth = AuthCheckOutcome.DENIED
    denied = service.probe_channel(PRIVATE_CHANNEL)

    assert denied.eligibility is ChannelEligibility.LOCKED
    assert denied.valid_until_utc is None


def test_stale_generation_probe_is_discarded(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(
        anon=AnonymousProbeOutcome.PRIVATE,
        auth=AuthCheckOutcome.AUTHORIZED,
    )
    service = _make_service(tmp_path, clock, probe)
    service.probe_channel(PRIVATE_CHANNEL)
    service.record_credentials_changed("prefix.dev", generation=3, signed_out=True)

    # Probe requested for an older generation is ignored.
    assert service.probe_channel(PRIVATE_CHANNEL, expected_generation=1) is None
    assert service.channels[PRIVATE_CHANNEL].eligibility is ChannelEligibility.LOCKED


def test_unknown_channel_fails_closed(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(anon=AnonymousProbeOutcome.TRANSIENT_ERROR)
    service = _make_service(tmp_path, clock, probe)

    status = service.probe_channel(PRIVATE_CHANNEL)

    assert status.visibility is ChannelVisibility.UNKNOWN
    assert status.eligibility is ChannelEligibility.LOCKED


def test_first_run_seeds_builtin_public_channel_and_reclassifies_on_401(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(anon=AnonymousProbeOutcome.TRANSIENT_ERROR)
    service = _make_service(tmp_path, clock, probe)

    # Seeded public on first run and stays allowed offline.
    assert service.channels[PUBLIC_CHANNEL].visibility is ChannelVisibility.PUBLIC
    offline = service.probe_channel(PUBLIC_CHANNEL)
    assert offline.visibility is ChannelVisibility.PUBLIC
    assert offline.eligibility is ChannelEligibility.ALLOWED

    # A later 401/403 reclassifies it as private.
    probe._anon = AnonymousProbeOutcome.PRIVATE
    probe._auth = AuthCheckOutcome.MISSING_CREDENTIAL
    reclassified = service.probe_channel(PUBLIC_CHANNEL)
    assert reclassified.visibility is ChannelVisibility.PRIVATE
    assert reclassified.eligibility is ChannelEligibility.LOCKED


def test_anonymous_404_on_private_channel_preserves_grace_grant(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(
        anon=AnonymousProbeOutcome.PRIVATE,
        auth=AuthCheckOutcome.AUTHORIZED,
    )
    service = _make_service(tmp_path, clock, probe, grace_days=7)

    allowed = service.probe_channel(PRIVATE_CHANNEL)
    assert allowed.eligibility is ChannelEligibility.ALLOWED

    clock.advance(days=2)
    probe._anon = AnonymousProbeOutcome.NOT_FOUND
    not_found = service.probe_channel(PRIVATE_CHANNEL)

    assert not_found.visibility is ChannelVisibility.PRIVATE
    assert not_found.eligibility is ChannelEligibility.GRACE
    assert not_found.valid_until_utc == allowed.valid_until_utc


def test_sign_out_survives_failed_logout_and_restart(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(
        anon=AnonymousProbeOutcome.PRIVATE,
        auth=AuthCheckOutcome.AUTHORIZED,
    )
    service = _make_service(tmp_path, clock, probe, grace_days=7)
    assert (
        service.probe_channel(PRIVATE_CHANNEL).eligibility is ChannelEligibility.ALLOWED
    )

    service.record_credentials_changed("prefix.dev", generation=1, signed_out=True)

    # Even if pixi auth logout failed and the credential still works, stay locked.
    rechecked = service.probe_channel(PRIVATE_CHANNEL)
    assert rechecked.eligibility is ChannelEligibility.LOCKED

    # Marker survives restart from disk.
    reloaded = _make_service(tmp_path, clock, probe, grace_days=7)
    assert (
        reloaded.probe_channel(PRIVATE_CHANNEL).eligibility is ChannelEligibility.LOCKED
    )

    # Only an explicit sign-in clears the marker.
    reloaded.record_credentials_changed("prefix.dev", generation=2, signed_out=False)
    assert (
        reloaded.probe_channel(PRIVATE_CHANNEL).eligibility
        is ChannelEligibility.ALLOWED
    )


def test_clock_rollback_invalidates_offline_grace(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe(
        anon=AnonymousProbeOutcome.PRIVATE,
        auth=AuthCheckOutcome.AUTHORIZED,
    )
    service = _make_service(tmp_path, clock, probe, grace_days=7)
    assert (
        service.probe_channel(PRIVATE_CHANNEL).eligibility is ChannelEligibility.ALLOWED
    )

    probe._anon = AnonymousProbeOutcome.TRANSIENT_ERROR

    # 4 minutes backward skew stays within grace.
    clock.advance(minutes=-4)
    assert (
        service.probe_channel(PRIVATE_CHANNEL).eligibility is ChannelEligibility.GRACE
    )

    # 6 minutes backward total exceeds the 5-minute skew allowance -> locked.
    clock.advance(minutes=-2)
    assert (
        service.probe_channel(PRIVATE_CHANNEL).eligibility is ChannelEligibility.LOCKED
    )


def test_unchanged_probe_keeps_revision(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe()
    service = _make_service(tmp_path, clock, probe)

    service.probe_channel(PRIVATE_CHANNEL)
    clock.advance(hours=2)
    service.probe_channel(PRIVATE_CHANNEL)

    assert service.revision == 1


def test_renewed_grant_survives_restart(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe()
    service = _make_service(tmp_path, clock, probe)
    first = service.probe_channel(PRIVATE_CHANNEL)

    # Within the throttle interval the renewal stays in memory until flushed.
    clock.advance(minutes=15)
    renewed = service.probe_channel(PRIVATE_CHANNEL)
    restarted = _make_service(tmp_path, clock, probe)

    assert restarted.channels[PRIVATE_CHANNEL].valid_until_utc == first.valid_until_utc

    service.flush()
    restarted = _make_service(tmp_path, clock, probe)

    assert restarted.channels[PRIVATE_CHANNEL].valid_until_utc == (
        renewed.valid_until_utc
    )

    # Past the interval the renewal is written straight away.
    clock.advance(hours=2)
    later = service.probe_channel(PRIVATE_CHANNEL)
    restarted = _make_service(tmp_path, clock, probe)

    assert restarted.revision == 1
    assert restarted.channels[PRIVATE_CHANNEL].valid_until_utc == later.valid_until_utc


def test_offline_grace_after_sign_in_still_needs_confirmation(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe()
    service = _make_service(tmp_path, clock, probe)
    allowed = service.probe_channel(PRIVATE_CHANNEL)

    clock.advance(days=3)
    service.record_credentials_changed("prefix.dev", generation=1, signed_out=False)

    # Offline before the authorised probe: grace keeps the first deadline and
    # the unconfirmed sign-in, so a restart grants nothing.
    probe._anon = AnonymousProbeOutcome.TRANSIENT_ERROR
    grace = service.probe_channel(PRIVATE_CHANNEL, force=True)
    restarted = _make_service(tmp_path, clock, probe)

    assert grace.eligibility is ChannelEligibility.GRACE
    assert grace.valid_until_utc == allowed.valid_until_utc
    assert grace.revalidation_pending is True
    assert restarted.channels[PRIVATE_CHANNEL].eligibility is (
        ChannelEligibility.LOCKED
    )


def test_confirmed_sign_in_is_saved_at_once(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe()
    service = _make_service(tmp_path, clock, probe)
    service.probe_channel(PRIVATE_CHANNEL)
    service.record_credentials_changed("prefix.dev", generation=1, signed_out=False)

    # The authorised probe seconds later; power is lost before any flush.
    clock.advance(seconds=5)
    service.probe_channel(PRIVATE_CHANNEL, force=True)
    restarted = _make_service(tmp_path, clock, probe)
    status = restarted.channels[PRIVATE_CHANNEL]

    assert status.eligibility is ChannelEligibility.ALLOWED
    assert status.revalidation_pending is False


class _FailingOnceStore(AccessStore):
    def __init__(self, **traits):
        super().__init__(**traits)
        self.failures = 1

    def save(self, *args, **kwargs):
        if self.failures:
            self.failures -= 1

            return False

        return super().save(*args, **kwargs)


def test_failed_save_is_retried_at_the_next_probe(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe()
    service = ChannelAccessService(
        environment_id="env-test",
        origin="listener.1",
        store=_FailingOnceStore(path=tmp_path / "plugin_access.json"),
        probe=probe,
        clock=clock,
        grace_seconds_provider=lambda: 7 * 86400,
    )
    service.probe_channel(PRIVATE_CHANNEL)

    clock.advance(minutes=15)
    renewed = service.probe_channel(PRIVATE_CHANNEL)
    restarted = _make_service(tmp_path, clock, probe)

    assert restarted.channels[PRIVATE_CHANNEL].valid_until_utc == (
        renewed.valid_until_utc
    )


def test_restart_requires_an_authorised_probe_after_sign_in(tmp_path):
    clock = _FakeClock()
    probe = _FakeProbe()
    service = _make_service(tmp_path, clock, probe)
    service.probe_channel(PRIVATE_CHANNEL)
    service.record_credentials_changed("prefix.dev", generation=1, signed_out=False)
    probe._auth = AuthCheckOutcome.TRANSIENT_ERROR
    service.probe_channel(PRIVATE_CHANNEL, force=True)

    restarted = _make_service(tmp_path, clock, probe)

    assert restarted.channels[PRIVATE_CHANNEL].eligibility is (
        ChannelEligibility.LOCKED
    )
    assert (
        restarted.probe_channel(PRIVATE_CHANNEL).eligibility
        is ChannelEligibility.LOCKED
    )

    probe._auth = AuthCheckOutcome.AUTHORIZED
    confirmed = restarted.probe_channel(PRIVATE_CHANNEL)

    assert confirmed.eligibility is ChannelEligibility.ALLOWED
    assert confirmed.revalidation_pending is False


def test_missing_private_channel_is_marked_not_found(tmp_path):
    probe = _FakeProbe(auth=AuthCheckOutcome.NOT_FOUND)
    service = _make_service(tmp_path, _FakeClock(), probe)

    assert service.probe_channel(PRIVATE_CHANNEL).lock_kind == "not_found"
    revision = service.revision

    probe._auth = AuthCheckOutcome.DENIED

    assert service.probe_channel(PRIVATE_CHANNEL).lock_kind == ""
    assert service.revision == revision + 1

    _, _, channels, _ = service.store.load(service.environment_id)
    assert channels[PRIVATE_CHANNEL].lock_kind == ""
