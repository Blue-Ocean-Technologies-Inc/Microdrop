# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for retrying an access check that never got an answer."""

# Standard library imports.
from datetime import datetime, timedelta, timezone

# Microdrop package imports.
from plugin_management.access_controller import PluginAccessFrontendController
from plugin_management.access_model import PluginAccessModel
from plugin_management.group_access import EnabledPreferenceStore
from plugin_management.group_manager import PluginGroup, PluginGroupManager
from plugin_management.job_runner import PluginJobRunner
from plugin_management.manage_controller import ManagePluginsController
from plugin_management.manage_model import ManagePluginsModel
from plugin_management.manage_view import GroupLockColumn

# Microdrop utils imports.
from microdrop_utils.plugin_access import ActivationGate

LAB_CHANNEL = "https://prefix.dev/org/lab"


class _FakeClock:
    def __init__(self):
        self.now = datetime(2026, 12, 15, 12, 0, 0, tzinfo=timezone.utc)

    def __call__(self):
        return self.now


class _MemoryPrefs:
    def get(self, key, default=None):
        return default

    def set(self, key, value):
        pass

    def remove(self, key):
        pass

    def flush(self):
        pass


class _ReconcileRunner:
    def __init__(self):
        self.calls = 0

    def submit_access_reconcile(self, *, defer_unload=False, on_complete=None):
        self.calls += 1

        return True


def test_unanswered_access_check_offers_a_retry(tmp_path):
    clock = _FakeClock()
    gate = ActivationGate(
        environment_id="env-local",
        state_path=tmp_path / "plugin_access.json",
        clock=clock,
        package_channels_provider=lambda _names=None: {"priv-dist": LAB_CHANNEL},
        package_dependencies_provider=lambda _names=None: {"priv-dist": set()},
        ownership_provider=lambda: ({}, {}, {"priv-dist"}),
    )
    published = []
    timeouts = []
    reconciles = _ReconcileRunner()
    access = PluginAccessFrontendController(
        model=PluginAccessModel(environment_id="env-local"),
        access_gate=gate,
        job_runner=reconciles,
        dispatch=lambda fn, *a: fn(*a),
        dispatch_after=lambda _ms, fn: timeouts.append(fn),
        publish_snapshot=published.append,
        publish_refresh=published.append,
    )
    manager = PluginGroupManager(
        groups={
            "priv_g": PluginGroup(name="priv_g", label="Lab", dist_name="priv-dist")
        },
        access_gate=gate,
        preference_store=EnabledPreferenceStore(preferences_provider=_MemoryPrefs),
        dependents_provider=lambda _d, _a: [],
    )
    model = ManagePluginsModel(manager=manager)
    controller = ManagePluginsController(
        model=model,
        auto_load_installed=False,
        job_runner=PluginJobRunner(request_access_refresh=access.request_refresh),
    )
    lock_column = GroupLockColumn(name="sign_in")

    assert controller.model is model

    access.request_snapshot()
    model.refresh_lock_states()
    row = model.rows[0]

    assert lock_column.get_tooltip(row) == "Checking access to lab… Click to retry."

    # No status arrives: the timeout re-evaluates the locks.
    clock.now += timedelta(seconds=31)
    timeouts.pop()()
    model.refresh_lock_states()

    assert reconciles.calls == 1
    assert lock_column.get_tooltip(row) == (
        "Could not check access to lab. Click to retry."
    )

    # Clicking the lock probes the channel again instead of opening Browse.
    signed_in = []
    row.on_trait_change(lambda: signed_in.append(True), "sign_in")
    lock_column.on_click(row)

    assert signed_in == []
    assert published[-1]["channels"] == [LAB_CHANNEL]
    assert published[-1]["force"] is True
    assert lock_column.get_tooltip(row) == "Checking access to lab… Click to retry."
