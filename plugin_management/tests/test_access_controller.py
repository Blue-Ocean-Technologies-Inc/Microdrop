# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for PluginAccessFrontendController, PluginAccessModel, and
Browse auth credential announcements."""

# Standard library imports.
import types

# Microdrop package imports.
from device_viewer.consts import PROTOCOL_RUNNING
from plugin_access_controller.consts import (
    PLUGIN_ACCESS_STATUS,
    AccessStatusMessage,
    ChannelEligibility,
    ChannelStatus,
    ChannelVisibility,
)
from plugin_management import access_model
from plugin_management.access_controller import (
    PluginAccessFrontendController,
    parse_protocol_running_flag,
)
from plugin_management.access_model import (
    PluginAccessModel,
    lock_tooltip_for_channel,
)
from plugin_management.browse_auth_mixin import BrowseAuthMixin

# Microdrop utils imports.
from microdrop_utils.datetime_helpers import TimestampedMessage

PRIVATE_CHANNEL = "https://prefix.dev/org/lab"


class _FakeRunner:
    def __init__(self, summaries):
        self.calls = []
        self._summaries = list(summaries)

    def submit_access_reconcile(self, *, defer_unload=False, on_complete=None):
        resolved = (
            bool(defer_unload()) if callable(defer_unload) else bool(defer_unload)
        )
        self.calls.append(resolved)
        summary = (
            self._summaries.pop(0)
            if self._summaries
            else {"loaded": [], "unloaded": [], "deferred_unload": [], "locked": []}
        )

        if on_complete is not None:
            on_complete(summary)

        return True


def _status_msg(env_id, revision, eligibility):
    return AccessStatusMessage(
        environment_id=env_id,
        origin="listener.1",
        revision=revision,
        checked_at="2026-12-15T12:00:00Z",
        channels={
            PRIVATE_CHANNEL: ChannelStatus(
                channel_url=PRIVATE_CHANNEL,
                visibility=ChannelVisibility.PRIVATE,
                eligibility=eligibility,
                generation=revision,
            )
        },
    )


def test_parse_protocol_running_string_booleans():
    assert parse_protocol_running_flag("False") is False
    assert parse_protocol_running_flag("false") is False
    assert parse_protocol_running_flag("") is False
    assert parse_protocol_running_flag("True") is True
    assert parse_protocol_running_flag("true") is True
    assert parse_protocol_running_flag(False) is False
    assert parse_protocol_running_flag(True) is True


def test_foreign_status_ignored_and_protocol_deferral_reconciles():
    model = PluginAccessModel(environment_id="env-local")
    notices = []
    runner = _FakeRunner(
        [
            {"loaded": [], "unloaded": [], "deferred_unload": [], "locked": []},
            {
                "loaded": [],
                "unloaded": [],
                "deferred_unload": ["priv_g"],
                "locked": ["priv_g"],
            },
            {
                "loaded": [],
                "unloaded": ["priv_g"],
                "deferred_unload": [],
                "locked": ["priv_g"],
            },
        ]
    )
    controller = PluginAccessFrontendController(
        model=model,
        job_runner=runner,
        dispatch=lambda fn, *a: fn(*a),
        on_access_notice=lambda kind, payload: notices.append((kind, payload)),
    )

    # Foreign environment snapshot is ignored completely.
    foreign = _status_msg("env-other", 10, ChannelEligibility.LOCKED)
    controller.handle_message(
        TimestampedMessage(content=foreign.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    assert runner.calls == []

    # Startup snapshot (allowed).
    startup = _status_msg("env-local", 1, ChannelEligibility.ALLOWED)
    controller.handle_message(
        TimestampedMessage(content=startup.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    assert runner.calls == [False]

    # Protocol starts ("True").
    controller.handle_message(
        TimestampedMessage(content="True", timestamp=None),
        PROTOCOL_RUNNING,
    )
    assert model.protocol_running is True

    # Lock arrives while protocol runs -> defer_unload=True, deferred notice posted.
    locked = _status_msg("env-local", 2, ChannelEligibility.LOCKED)
    controller.handle_message(
        TimestampedMessage(content=locked.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    assert runner.calls == [False, True]
    assert model.deferred_unload_groups == ["priv_g"]
    assert notices[-1][0] == "deferred"

    # Protocol ends ("False") -> immediately reconciles with defer_unload=False.
    controller.handle_message(
        TimestampedMessage(content="False", timestamp=None),
        PROTOCOL_RUNNING,
    )
    assert model.protocol_running is False
    assert runner.calls == [False, True, False]
    assert model.deferred_unload_groups == []
    assert notices[-1][0] == "locked"


def test_announce_credentials_changed_contains_no_secrets(monkeypatch):
    monkeypatch.setattr(access_model, "time_ns", lambda: 100, raising=False)
    published = []
    model = PluginAccessModel(environment_id="env-local")
    controller = PluginAccessFrontendController(
        model=model,
        publish_credentials_changed=published.append,
    )

    controller.announce_credentials_changed("prefix.dev", signed_out=True)
    controller.announce_credentials_changed("prefix.dev", signed_out=False)

    assert len(published) == 2
    assert published[0]["host"] == "prefix.dev"
    assert published[0]["signed_out"] is True
    assert published[0]["generation"] == 100
    assert published[1]["signed_out"] is False
    assert published[1]["generation"] == 101
    assert set(published[0].keys()) == {
        "environment_id",
        "origin",
        "host",
        "generation",
        "signed_out",
    }


def test_frontend_restart_produces_a_newer_credential_generation(monkeypatch):
    original = PluginAccessModel(environment_id="env-local")
    monkeypatch.setattr(access_model, "time_ns", lambda: 100, raising=False)
    before_restart = original.next_host_generation("prefix.dev")

    restarted = PluginAccessModel(environment_id="env-local")
    monkeypatch.setattr(access_model, "time_ns", lambda: 200, raising=False)

    assert restarted.next_host_generation("prefix.dev") > before_restart


def test_late_browser_sign_in_announces_even_after_dialog_closed():
    announced = []

    class _DummyBrowse(BrowseAuthMixin):
        def __init__(self):
            self._browser_cancels = {}
            self._closed = True
            self.model = types.SimpleNamespace(tabs=[])
            self.on_credentials_changed = lambda host, *, signed_out: announced.append(
                (host, signed_out)
            )

    tab = types.SimpleNamespace(host="prefix.dev", browser_sign_in_pending=True)
    cancel = types.SimpleNamespace(cancelled=True)
    browse = _DummyBrowse()

    browse._finish_browser_sign_in(tab, cancel, ([{"name": "pkg"}], False), None)

    assert announced == [("prefix.dev", False)]


def test_startup_locked_card_waits_for_initial_probe_complete():
    model = PluginAccessModel(environment_id="env-local")
    notices = []
    runner = _FakeRunner(
        [
            {"loaded": [], "unloaded": [], "deferred_unload": [], "locked": ["priv_g"]},
            {"loaded": [], "unloaded": [], "deferred_unload": [], "locked": ["priv_g"]},
        ]
    )
    controller = PluginAccessFrontendController(
        model=model,
        job_runner=runner,
        dispatch=lambda fn, *a: fn(*a),
        on_access_notice=lambda kind, payload: notices.append((kind, payload)),
    )

    pending_msg = AccessStatusMessage(
        environment_id="env-local",
        origin="listener.1",
        revision=0,
        checked_at="2026-12-15T12:00:00Z",
        initial_probe_complete=False,
        channels={},
    )
    controller.handle_message(
        TimestampedMessage(content=pending_msg.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    assert notices == []

    done_msg = _status_msg("env-local", 1, ChannelEligibility.LOCKED)
    controller.handle_message(
        TimestampedMessage(content=done_msg.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    assert [kind for kind, _ in notices] == ["startup_locked"]
    assert (
        lock_tooltip_for_channel(PRIVATE_CHANNEL, "Checking access…", "pending")
        == "Checking access to lab… Click to retry."
    )


def test_normal_browser_sign_in_announces_once():
    announced = []
    fetched = []

    class _DummyBrowse(BrowseAuthMixin):
        def __init__(self, tab):
            self._browser_cancels = {}
            self._closed = False
            self.model = types.SimpleNamespace(tabs=[tab])
            self.on_credentials_changed = lambda host, *, signed_out: announced.append(
                (host, signed_out)
            )

        def _after_fetch(self, tab, result):
            fetched.append((tab, result))

    tab = types.SimpleNamespace(
        host="prefix.dev",
        authenticated=False,
        browser_sign_in_pending=True,
    )
    cancel = types.SimpleNamespace(cancelled=False)
    browse = _DummyBrowse(tab)

    browse._finish_browser_sign_in(tab, cancel, ([{"name": "pkg"}], False), None)

    assert announced == [("prefix.dev", False)]
    assert tab.authenticated is True
    assert len(fetched) == 1


def test_deferral_is_decided_when_queued_reconcile_executes():
    model = PluginAccessModel(environment_id="env-local")
    queued = []
    executed_defer = []

    class _QueuedRunner:
        def submit_access_reconcile(self, *, defer_unload=False, on_complete=None):
            queued.append((defer_unload, on_complete))

            return True

        def run_next(self, summary):
            defer_fn, on_complete = queued.pop(0)
            resolved = bool(defer_fn()) if callable(defer_fn) else bool(defer_fn)
            executed_defer.append(resolved)

            if on_complete is not None:
                on_complete(summary)

    runner = _QueuedRunner()
    controller = PluginAccessFrontendController(
        model=model,
        job_runner=runner,
        dispatch=lambda fn, *a: fn(*a),
    )

    # Order 1: lock arrives before protocol starts; protocol starts before job runs.
    locked = _status_msg("env-local", 1, ChannelEligibility.LOCKED)
    controller.handle_message(
        TimestampedMessage(content=locked.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    controller.handle_message(
        TimestampedMessage(content="True", timestamp=None),
        PROTOCOL_RUNNING,
    )
    runner.run_next(
        {
            "loaded": [],
            "unloaded": [],
            "deferred_unload": ["priv_g"],
            "locked": ["priv_g"],
        }
    )

    assert executed_defer == [True]
    assert model.deferred_unload_groups == ["priv_g"]

    # Stopping the protocol queues a reconcile that executes with defer=False.
    controller.handle_message(
        TimestampedMessage(content="False", timestamp=None),
        PROTOCOL_RUNNING,
    )
    runner.run_next(
        {
            "loaded": [],
            "unloaded": ["priv_g"],
            "deferred_unload": [],
            "locked": ["priv_g"],
        }
    )

    assert executed_defer == [True, False]
    assert model.deferred_unload_groups == []

    # Order 2: unlock, then lock arrives while protocol runs, protocol stops before job.
    unlocked = _status_msg("env-local", 2, ChannelEligibility.ALLOWED)
    controller.handle_message(
        TimestampedMessage(content=unlocked.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    runner.run_next(
        {"loaded": ["priv_g"], "unloaded": [], "deferred_unload": [], "locked": []}
    )
    controller.handle_message(
        TimestampedMessage(content="True", timestamp=None),
        PROTOCOL_RUNNING,
    )
    locked2 = _status_msg("env-local", 3, ChannelEligibility.LOCKED)
    controller.handle_message(
        TimestampedMessage(content=locked2.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    controller.handle_message(
        TimestampedMessage(content="False", timestamp=None),
        PROTOCOL_RUNNING,
    )
    runner.run_next(
        {
            "loaded": [],
            "unloaded": ["priv_g"],
            "deferred_unload": [],
            "locked": ["priv_g"],
        }
    )

    assert executed_defer == [True, False, False, False]


def test_unchanged_status_snapshot_queues_no_reconcile_job():
    model = PluginAccessModel(environment_id="env-local")
    runner = _FakeRunner([])
    controller = PluginAccessFrontendController(
        model=model,
        job_runner=runner,
        dispatch=lambda fn, *a: fn(*a),
    )

    first = _status_msg("env-local", 1, ChannelEligibility.ALLOWED)
    controller.handle_message(
        TimestampedMessage(content=first.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    assert len(runner.calls) == 1

    # Same visibility & eligibility on a higher revision -> no job queued.
    same = _status_msg("env-local", 2, ChannelEligibility.ALLOWED)
    controller.handle_message(
        TimestampedMessage(content=same.model_dump_json(), timestamp=None),
        PLUGIN_ACCESS_STATUS,
    )
    assert len(runner.calls) == 1


def test_lock_kind_change_queues_a_reconcile_job():
    model = PluginAccessModel(environment_id="env-local")
    runner = _FakeRunner([])
    controller = PluginAccessFrontendController(model=model, job_runner=runner)
    first = _status_msg("env-local", 1, ChannelEligibility.LOCKED)
    changed = _status_msg("env-local", 2, ChannelEligibility.LOCKED)
    changed.channels[PRIVATE_CHANNEL].lock_kind = "not_found"

    controller._apply_status_on_gui(first)
    controller._apply_status_on_gui(changed)

    assert len(runner.calls) == 2


def test_older_snapshot_of_the_same_revision_is_ignored():
    model = PluginAccessModel(environment_id="env-local")
    newer = _status_msg("env-local", 3, ChannelEligibility.ALLOWED)
    newer.checked_at = "2026-12-15T13:00:00Z"
    older = _status_msg("env-local", 3, ChannelEligibility.LOCKED)

    assert model.apply_snapshot(newer) is True
    assert model.apply_snapshot(older) is False
    assert model.channel_status(PRIVATE_CHANNEL).eligibility is (
        ChannelEligibility.ALLOWED
    )
