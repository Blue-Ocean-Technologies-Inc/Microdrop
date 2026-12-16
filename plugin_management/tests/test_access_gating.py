# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for group_manager, deferred_loader, hot_load, and job_runner
access gating, preference preservation, dependency blocking, and deferral."""

# Standard library imports.
import threading
import types

# Enthought library imports.
from envisage.api import Application, Plugin

# Microdrop package imports.
from plugin_management.deferred_loader import DeferredPluginLoader
from plugin_management.env_snapshot import EnvDiff
from plugin_management.group_access import (
    EnabledPreferenceStore,
    blocked_distributions,
)
from plugin_management.group_manager import PluginGroup, PluginGroupManager
from plugin_management.hot_load import PENDING_VERIFICATION_REASON
from plugin_management.job_runner import PluginJobRunner
from plugin_management.jobs_model import PluginJobsModel
from plugin_management.manage_model import ManagePluginsModel

# Microdrop utils imports.
from microdrop_utils.deferred_plugins import DeferredPlugin
from microdrop_utils.plugin_load_status import PluginLoadStatus


class _MemoryPrefs:
    def __init__(self):
        self.data = {}
        self.set_calls = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = str(value)
        self.set_calls.append((key, value))

    def remove(self, key):
        self.data.pop(key, None)

    def flush(self):
        pass


class _DummyPlugin(Plugin):
    id = "dummy.access.plugin"
    name = "Dummy Access Plugin"


class _FakeGate:
    def __init__(self, allowed=None, allowed_specs=None):
        self.allowed = set(allowed or ())
        self.allowed_specs = set(allowed_specs or ())
        self.refreshed = 0

    def distribution_status(self, dist_name):
        if dist_name in self.allowed:
            return {
                "authorized": True,
                "channel_url": "https://prefix.dev/org/lab",
                "visibility": "private",
                "eligibility": "allowed",
                "reason": "",
            }

        return {
            "authorized": False,
            "channel_url": "https://prefix.dev/org/lab",
            "visibility": "private",
            "eligibility": "locked",
            "reason": "Sign in to lab on prefix.dev to use this plugin.",
        }

    def is_distribution_authorized(self, dist_name):
        return dist_name in self.allowed

    def is_spec_authorized(self, spec):
        return spec in self.allowed_specs

    def refresh_provenance(self):
        self.refreshed += 1


def _dummy_spec():
    return f"{_DummyPlugin.__module__}:{_DummyPlugin.__name__}"


def _make_manager(gate, prefs, *, dependents_fn=None):
    store = EnabledPreferenceStore(preferences_provider=lambda: prefs)
    groups = {
        "builtin_g": PluginGroup(
            name="builtin_g",
            label="Built-in",
            plugin_specs=[_dummy_spec()],
            enabled_key="plugin_group_enabled.builtin_g",
            default_enabled=True,
            dist_name="",
        ),
        "priv_g": PluginGroup(
            name="priv_g",
            label="Private Plugin",
            plugin_specs=[_dummy_spec()],
            enabled_key="plugin_group_enabled.priv_g",
            default_enabled=True,
            dist_name="priv-dist",
            manifest_name="priv",
        ),
        "dep_g": PluginGroup(
            name="dep_g",
            label="Dependent Plugin",
            plugin_specs=[_dummy_spec()],
            enabled_key="plugin_group_enabled.dep_g",
            default_enabled=True,
            dist_name="dep-dist",
            manifest_name="dep",
        ),
    }

    return PluginGroupManager(
        groups=groups,
        access_gate=gate,
        preference_store=store,
        dependents_provider=dependents_fn or (lambda _dist, _all: []),
    )


def test_preference_preserved_through_lock_and_unlock():
    prefs = _MemoryPrefs()
    gate = _FakeGate(allowed={"priv-dist"})
    manager = _make_manager(gate, prefs)
    app = Application(plugins=[])

    # User enables private group -> preference written and group loads.
    manager.apply(app, {"priv_g": True})

    assert manager.persisted_enabled("priv_g") is True
    assert manager.is_loaded("priv_g") is True
    writes_before = len(prefs.set_calls)

    # Lock private distribution -> reconcile unloads WITHOUT touching preferences.
    gate.allowed.clear()
    summary = manager.reconcile_access(app)

    assert "priv_g" in summary["unloaded"]
    assert manager.is_loaded("priv_g") is False
    assert manager.persisted_enabled("priv_g") is True
    assert len(prefs.set_calls) == writes_before

    # Unlock -> reconcile restores automatically, still without writing prefs.
    gate.allowed.add("priv-dist")
    summary = manager.reconcile_access(app)

    assert "priv_g" in summary["loaded"]
    assert manager.is_loaded("priv_g") is True
    assert len(prefs.set_calls) == writes_before


def test_disabling_a_group_after_load_failure_saves_the_choice(monkeypatch):
    prefs = _MemoryPrefs()
    gate = _FakeGate(allowed={"priv-dist"})
    manager = _make_manager(gate, prefs)
    group = manager.groups["priv_g"]
    group.plugin_specs = ["missing_plugin:Plugin"]
    app = Application(plugins=[])
    manager.preference_store.set(group, True)
    manager.reconcile_access(app)

    assert group.load_error
    assert not manager.is_loaded("priv_g")
    assert manager.persisted_enabled("priv_g")

    prefs.set_calls.clear()
    manager.apply(app, {"priv_g": False})

    assert manager.persisted_enabled("priv_g") is False
    assert len(prefs.set_calls) == 1

    attempts = []
    monkeypatch.setattr(
        manager, "enable", lambda _app, name, **kwargs: attempts.append(name)
    )
    manager.reconcile_access(app)

    assert "priv_g" not in attempts


def test_applying_a_toggle_never_unloads_a_group_whose_grace_expired():
    prefs = _MemoryPrefs()
    gate = _FakeGate(allowed={"priv-dist"})
    app = Application(plugins=[])
    model = ManagePluginsModel(manager=_make_manager(gate, prefs), application=app)
    model.apply()

    assert model.manager.is_loaded("priv_g") is True

    # The gate's grace deadline passes with the dialog open: only the access
    # reconcile, which defers while a protocol runs, may unload the group,
    # whether or not the rows have seen the lock yet.
    gate.allowed.clear()

    for refresh_rows in (False, True):
        if refresh_rows:
            model.refresh_lock_states()

        builtin_row = next(row for row in model.rows if row.name == "builtin_g")
        builtin_row.enabled = not builtin_row.enabled
        model.apply()

        assert model.manager.is_loaded("priv_g") is True
        assert model.manager.is_loaded("builtin_g") is builtin_row.enabled


def test_builtin_exempt_and_dependents_blocked():
    prefs = _MemoryPrefs()
    # dep-dist is authorized itself, but depends on locked priv-dist.
    gate = _FakeGate(allowed={"dep-dist"})

    def fake_dependents(dist, _all):
        return ["dep-dist"] if dist == "priv-dist" else []

    manager = _make_manager(gate, prefs, dependents_fn=fake_dependents)

    assert manager.is_group_authorized("builtin_g") is True
    assert manager.is_group_authorized("priv_g") is False
    assert manager.is_group_authorized("dep_g") is False
    assert "priv-dist" in manager.group_lock_reason("dep_g")


def test_adopt_running_skips_locked_group_before_import(monkeypatch):
    prefs = _MemoryPrefs()
    gate = _FakeGate(allowed=set())
    manager = _make_manager(gate, prefs)
    app = Application(plugins=[])

    def fail_resolve(spec):
        raise AssertionError(f"must not resolve locked spec {spec}")

    import plugin_management.group_manager as gm

    monkeypatch.setattr(gm, "_resolve_plugin_class", fail_resolve)
    # Remove builtin_g so only locked groups remain.
    manager.groups.pop("builtin_g")

    manager.adopt_running(app)

    assert manager.is_loaded("priv_g") is False


def test_protocol_deferral_keeps_locked_group_running_until_idle():
    prefs = _MemoryPrefs()
    gate = _FakeGate(allowed={"priv-dist"})
    manager = _make_manager(gate, prefs)
    app = Application(plugins=[])

    manager.apply(app, {"priv_g": True})
    assert manager.is_loaded("priv_g") is True

    # Lock arrives while protocol is running -> defer unload.
    gate.allowed.clear()
    jobs = PluginJobsModel(dispatch=lambda fn, *a: fn(*a))
    runner = PluginJobRunner(jobs=jobs, application=app, manager=manager)
    done = threading.Event()
    results = []

    def record(summary):
        results.append(summary)
        done.set()

    runner.submit_access_reconcile(defer_unload=True, on_complete=record)
    assert done.wait(timeout=5.0)

    assert len(results) == 1
    assert "priv_g" in results[0]["deferred_unload"]
    assert manager.is_loaded("priv_g") is True

    # Protocol ends -> unload now.
    done.clear()
    runner.submit_access_reconcile(defer_unload=False, on_complete=record)
    assert done.wait(timeout=5.0)

    assert "priv_g" in results[1]["unloaded"]
    assert manager.is_loaded("priv_g") is False


def test_deferred_loader_skips_locked_spec_without_importing():
    gate = _FakeGate(allowed_specs=set())
    status = PluginLoadStatus()
    deferred = DeferredPlugin(spec="nonexistent_locked_pkg.plugin:LockedPlugin")
    loader = DeferredPluginLoader(
        application=Application(plugins=[]),
        deferred_plugins=[deferred],
        load_status=status,
        access_gate=gate,
    )

    assert loader._prepare(deferred) is None
    assert loader._load(deferred) is None
    assert status.get_record(deferred.spec) is None


def test_blocked_distributions_fails_closed_when_dependencies_unreadable():
    gate = _FakeGate(allowed={"pub-dist"})

    blocked = blocked_distributions(
        ["priv-dist", "pub-dist"],
        gate,
        dependents_fn=lambda _dist, _all: None,
    )

    assert "priv-dist" in blocked
    assert "pub-dist" in blocked
    assert "dependency" in blocked["pub-dist"].lower()


def test_locked_group_choice_is_frozen_in_both_directions():
    prefs = _MemoryPrefs()
    prefs.data["microdrop.plugin_groups.plugin_group_enabled.priv_g"] = "True"
    gate = _FakeGate(allowed=set())
    manager = _make_manager(gate, prefs)
    app = Application(plugins=[])

    # apply() never writes a locked group's choice.
    assert manager.apply(app, {"priv_g": False}) == ["priv_g"]
    assert manager.persisted_enabled("priv_g") is True

    prefs.data["microdrop.plugin_groups.plugin_group_enabled.priv_g"] = "False"

    assert manager.apply(app, {"priv_g": True}) == ["priv_g"]
    assert manager.persisted_enabled("priv_g") is False
    assert prefs.set_calls == []
    assert manager.is_loaded("priv_g") is False

    # Signing back in restores the saved choice; reconcile never writes it.
    prefs.data["microdrop.plugin_groups.plugin_group_enabled.priv_g"] = "True"
    gate.allowed.add("priv-dist")
    summary = manager.reconcile_access(app)

    assert "priv_g" in summary["loaded"]
    assert manager.is_loaded("priv_g") is True
    assert prefs.set_calls == []


def test_manage_model_leaves_locked_rows_out_of_desired():
    prefs = _MemoryPrefs()
    prefs.data["microdrop.plugin_groups.plugin_group_enabled.priv_g"] = "True"
    gate = _FakeGate(allowed=set())
    model = ManagePluginsModel(manager=_make_manager(gate, prefs))
    priv_row = next(row for row in model.rows if row.name == "priv_g")

    priv_row.enabled = False

    assert priv_row.locked is True
    assert "priv_g" not in model.desired()
    assert model.desired()["builtin_g"] is True


def test_install_from_new_channel_probes_reports_pending_and_loads_on_status():
    prefs = _MemoryPrefs()
    gate = _FakeGate(allowed=set())
    manager = _make_manager(gate, prefs)
    app = Application(plugins=[])
    posted = []
    probes = []
    relaunches = []
    done = threading.Event()

    jobs = PluginJobsModel(dispatch=lambda fn, *a: fn(*a))
    jobs.on_trait_change(lambda: done.set(), "completed")
    runner = PluginJobRunner(
        jobs=jobs,
        application=app,
        manager=manager,
        post_notification=posted.append,
        request_access_refresh=lambda *, channels=None, force=False: probes.append(
            (channels, force)
        ),
    )

    new_channel = "https://prefix.dev/org/newly-added"
    runner._hot_load = lambda _name, _diff: PENDING_VERIFICATION_REASON

    runner.submit_install(
        "priv-dist",
        "1.0.0",
        new_channel,
        work=lambda: types.SimpleNamespace(diff=EnvDiff({}, {}, {})),
        on_relaunch_needed=lambda msg, reason: relaunches.append((msg, reason)),
    )
    assert done.wait(timeout=5.0)

    assert probes == [([new_channel], True)]
    assert relaunches == []
    assert any("pending verification" in card["title"].lower() for card in posted)

    # Once the backend verifies the new channel, reconcile loads the plugin.
    gate.allowed.add("priv-dist")
    summary = manager.reconcile_access(app)
    assert "priv_g" in summary["loaded"]
    assert manager.is_loaded("priv_g") is True
