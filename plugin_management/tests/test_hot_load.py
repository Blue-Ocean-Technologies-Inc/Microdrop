# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the hot-load gate: when may a just-installed plugin be applied
to the LIVE app instead of relaunching?"""

# Standard library imports.
import importlib
import importlib.metadata as importlib_metadata
import sys
from pathlib import PurePath
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import group_manager, hot_load
from plugin_management.consts import GROUP_ENABLED_PREFERENCES_PATH
from plugin_management.env_snapshot import EnvDiff
from plugin_management.group_manager import PluginGroupManager
from plugin_management.manifest import manifest_from_dict
from plugin_management.tests.test_group_manager_adoption import FakeApp

PURE_ADDITION = EnvDiff(added={"my-plugin": "1.0"}, changed={}, removed={})
BUMPED_DEP = EnvDiff(
    added={"my-plugin": "1.0"}, changed={"numpy": ("2.1", "2.2")}, removed={}
)

DIST = "my-microdrop-plugin"


@pytest.fixture(autouse=True)
def isolated_preferences(monkeypatch):
    """Keep enable/disable from writing the REAL application preferences."""
    from apptools.preferences.api import Preferences

    store = Preferences()
    monkeypatch.setattr(group_manager, "get_default_preferences", lambda: store)
    return store


@pytest.fixture
def dummy_module(tmp_path, monkeypatch):
    """A real, importable, TOP-LEVEL module that is not yet in sys.modules.

    The guard keys on the top-level package name, so a dummy living inside
    `plugin_management` would always trip it — this has to be its own root."""
    (tmp_path / "hotload_dummy_pkg.py").write_text(
        "from envisage.plugin import Plugin\n"
        "\n"
        "class HotDummyPlugin(Plugin):\n"
        "    id = 'hotload_dummy_pkg.plugin'\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    yield "hotload_dummy_pkg"
    sys.modules.pop("hotload_dummy_pkg", None)


def _manifest_for(plugin_spec):
    return manifest_from_dict(
        {
            "schema_version": 1,
            "name": "my_plugin",
            "packages": [plugin_spec.partition(":")[0]],
            "groups": [
                {
                    "name": "my_group",
                    "plugins": [plugin_spec],
                    "enabled_key": "plugin_group_enabled.my_group",
                }
            ],
        }
    )


def _manifest(module):
    return _manifest_for(f"{module}:HotDummyPlugin")


def _patch_discovery(monkeypatch, manifest, dist=DIST):
    monkeypatch.setattr(
        hot_load, "discover_entry_point_manifests", lambda: [(manifest, dist)]
    )


def test_hot_loads_and_enables_a_pure_addition(monkeypatch, dummy_module):
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    app, manager = FakeApp(), PluginGroupManager()

    assert hot_load.hot_load_installed(app, manager, DIST, PURE_ADDITION) is None
    assert manager.is_loaded("my_group")
    assert [c for c in app.calls if c[0] == "add"] == [("add", "HotDummyPlugin")]


def test_refuses_when_diff_is_none(monkeypatch, dummy_module):
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    manager = PluginGroupManager()
    reason = hot_load.hot_load_installed(FakeApp(), manager, DIST, None)
    assert "could not be determined" in reason
    assert "my_group" not in manager.groups


def test_refuses_when_a_dep_was_bumped(monkeypatch, dummy_module):
    """The refusal reason names the moved packages, for the relaunch dialog."""
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    manager = PluginGroupManager()
    reason = hot_load.hot_load_installed(FakeApp(), manager, DIST, BUMPED_DEP)
    assert "numpy" in reason
    assert "my_group" not in manager.groups


def test_refuses_when_nothing_was_discovered(monkeypatch):
    monkeypatch.setattr(hot_load, "discover_entry_point_manifests", lambda: [])
    reason = hot_load.hot_load_installed(
        FakeApp(), PluginGroupManager(), DIST, PURE_ADDITION
    )
    assert "no plugin manifest" in reason


def test_refuses_when_dist_name_does_not_match(monkeypatch, dummy_module):
    _patch_discovery(monkeypatch, _manifest(dummy_module), dist="someone-else")
    reason = hot_load.hot_load_installed(
        FakeApp(), PluginGroupManager(), DIST, PURE_ADDITION
    )
    assert "no plugin manifest" in reason


def test_dist_name_match_ignores_case_and_underscores(monkeypatch, dummy_module):
    _patch_discovery(monkeypatch, _manifest(dummy_module), dist="My_Microdrop_Plugin")
    assert (
        hot_load.hot_load_installed(
            FakeApp(), PluginGroupManager(), DIST, PURE_ADDITION
        )
        is None
    )


def test_refuses_when_the_module_is_already_imported(monkeypatch, dummy_module):
    """Reinstall-after-uninstall: the lock diff says 'pure addition', but
    import_module would hand back the STALE module."""
    importlib.import_module(dummy_module)  # simulate it being live
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    manager = PluginGroupManager()

    reason = hot_load.hot_load_installed(FakeApp(), manager, DIST, PURE_ADDITION)
    assert "hotload_dummy_pkg" in reason and "already loaded" in reason
    assert "my_group" not in manager.groups


def test_refuses_when_a_colliding_group_is_loaded(monkeypatch, dummy_module):
    """A group-NAME collision across two distributions shipping DIFFERENT
    top-level packages: enable() imports test_group_manager_adoption's
    module (already in sys.modules anyway, since this test suite imports it),
    so the sys.modules guard passes and register_manifest is what refuses."""
    app, manager = FakeApp(), PluginGroupManager()
    loaded_spec = "plugin_management.tests.test_group_manager_adoption:DummyUiPlugin"
    manager.register_manifest(_manifest_for(loaded_spec), dist_name=DIST)
    manager.enable(app, "my_group")  # already live

    # The incoming manifest reuses the NAME but points at a fresh, unimported
    # module, so the guard passes and register_manifest is what refuses.
    _patch_discovery(monkeypatch, _manifest(dummy_module))

    reason = hot_load.hot_load_installed(app, manager, DIST, PURE_ADDITION)
    assert "currently enabled" in reason  # register_manifest's message
    # Prove it refused at register_manifest, not earlier: the live group's
    # spec is still the ORIGINAL one, not overwritten by the incoming one.
    assert manager.groups["my_group"].plugin_specs == [loaded_spec]


def test_refuses_when_the_plugin_cannot_be_imported(monkeypatch):
    """A manifest pointing at a module that does not exist: enable() cannot
    resolve it, the group never loads, and relaunch is a real remedy."""
    _patch_discovery(monkeypatch, _manifest("hotload_missing_pkg"))
    manager = PluginGroupManager()
    reason = hot_load.hot_load_installed(FakeApp(), manager, DIST, PURE_ADDITION)
    assert "failed to load" in reason


def test_purge_then_reinstall_hot_loads(monkeypatch, dummy_module):
    """install -> uninstall (disable + deregister + purge, what
    manage_model.pre_change does) -> reinstall must hot-load: the purge drops
    the stale module, so the guard passes and fresh code imports from disk."""
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    app, manager = FakeApp(), PluginGroupManager()
    assert hot_load.hot_load_installed(app, manager, DIST, PURE_ADDITION) is None

    manager.disable(app, "my_group")
    manager.deregister_plugin("my_plugin")
    hot_load.purge_plugin_modules([f"{dummy_module}:HotDummyPlugin"])
    assert dummy_module not in sys.modules

    assert hot_load.hot_load_installed(app, manager, DIST, PURE_ADDITION) is None
    assert manager.is_loaded("my_group")


def test_own_dist_version_change_is_allowed(monkeypatch, dummy_module):
    """An in-place version change moves ONLY the target dist in the diff; its
    modules were purged by pre_change, so hot-load instead of relaunching."""
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    app, manager = FakeApp(), PluginGroupManager()
    own_change = EnvDiff(added={}, changed={DIST: ("1.0", "2.0")}, removed={})

    assert hot_load.hot_load_installed(app, manager, DIST, own_change) is None
    assert manager.is_loaded("my_group")


def test_purge_plugin_modules_drops_module_and_submodules(dummy_module):
    importlib.import_module(dummy_module)
    assert dummy_module in sys.modules

    purged = hot_load.purge_plugin_modules([f"{dummy_module}:HotDummyPlugin"])

    assert dummy_module in purged
    assert dummy_module not in sys.modules


def test_live_modules_keys_on_the_top_level_package():
    """`plugin_management` is always imported here, so a spec nested under it
    must report the ROOT package, not the leaf module."""
    manifest = _manifest("plugin_management.tests.whatever")
    assert list(hot_load._live_modules(manifest, set(sys.modules))) == [
        "plugin_management"
    ]


def test_live_modules_reads_the_snapshot_not_sys_modules(dummy_module):
    """The guard must key on what was imported BEFORE the install.

    `discover_entry_point_manifests()` reads package data via
    `importlib.resources.files(ep.module)`, which imports the entry point's
    module. If the guard read `sys.modules` live it would see that import and
    refuse every install — so it must consult a pre-discovery snapshot."""
    manifest = _manifest(dummy_module)
    before = set(sys.modules)  # dummy_module not yet imported
    importlib.import_module(dummy_module)  # what discovery does to us
    assert dummy_module in sys.modules  # live read would refuse...
    assert list(hot_load._live_modules(manifest, before)) == []  # ...snapshot does not


def test_hot_loads_even_though_discovery_imported_the_module(monkeypatch, dummy_module):
    """End-to-end regression: real discovery imports the plugin's module, so a
    fresh install must still hot-load. Guarding on a live `sys.modules` read
    made this refuse every time."""
    manifest = _manifest(dummy_module)

    def _discovery_that_imports():
        importlib.import_module(dummy_module)  # exactly what the real one does
        return [(manifest, DIST)]

    monkeypatch.setattr(
        hot_load, "discover_entry_point_manifests", _discovery_that_imports
    )

    app, manager = FakeApp(), PluginGroupManager()
    assert hot_load.hot_load_installed(app, manager, DIST, PURE_ADDITION) is None
    assert manager.is_loaded("my_group")


DEP_DIST = "dep-microdrop-plugin"


class _App(FakeApp):
    def get_plugin(self, plugin_id):
        return next((p for p in self.plugin_manager if p.id == plugin_id), None)


@pytest.fixture
def dep_module(tmp_path, monkeypatch):
    """A second top-level module for a dependency plugin distribution."""
    (tmp_path / "hotload_dep_pkg.py").write_text(
        "from envisage.plugin import Plugin\n"
        "\n"
        "class HotDepPlugin(Plugin):\n"
        "    id = 'hotload_dep_pkg.plugin'\n",
        encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    yield "hotload_dep_pkg"

    sys.modules.pop("hotload_dep_pkg", None)


def _dep_manifest(module, default_enabled=True):
    return manifest_from_dict(
        {
            "schema_version": 1,
            "name": "dep_plugin",
            "packages": [module],
            "groups": [
                {
                    "name": "dep_group",
                    "plugins": [f"{module}:HotDepPlugin"],
                    "enabled_key": "plugin_group_enabled.dep_group",
                    "default_enabled": default_enabled,
                }
            ],
        }
    )


def _patch_with_dep(monkeypatch, dummy_module, dep_module, default_enabled=True):
    monkeypatch.setattr(
        hot_load,
        "discover_entry_point_manifests",
        lambda: [
            (_manifest(dummy_module), DIST),
            (_dep_manifest(dep_module, default_enabled=default_enabled), DEP_DIST),
        ],
    )


def _enable_dep(dep_module):
    app, manager = _App(), PluginGroupManager()
    manager.register_manifest(_dep_manifest(dep_module), dist_name=DEP_DIST)
    manager.enable(app, "dep_group")

    return app, manager


def test_hot_loads_added_dependency_plugin_before_requested(
    monkeypatch, dummy_module, dep_module
):
    _patch_with_dep(monkeypatch, dummy_module, dep_module)
    diff = EnvDiff(added={DIST: "1.0", DEP_DIST: "1.0"}, changed={}, removed={})
    app, manager = _App(), PluginGroupManager()

    assert hot_load.hot_load_installed(app, manager, DIST, diff) is None
    assert list(manager.groups).index("dep_group") < list(manager.groups).index(
        "my_group"
    )
    assert manager.is_loaded("dep_group")
    assert manager.is_loaded("my_group")
    assert [c for c in app.calls if c[0] == "add"] == [
        ("add", "HotDepPlugin"),
        ("add", "HotDummyPlugin"),
    ]


def test_registers_but_does_not_enable_opt_in_dependency_group(
    monkeypatch, dummy_module, dep_module, isolated_preferences
):
    _patch_with_dep(monkeypatch, dummy_module, dep_module, default_enabled=False)
    diff = EnvDiff(added={DIST: "1.0", DEP_DIST: "1.0"}, changed={}, removed={})
    app, manager = _App(), PluginGroupManager()
    flag_path = f"{GROUP_ENABLED_PREFERENCES_PATH}.plugin_group_enabled.dep_group"

    assert hot_load.hot_load_installed(app, manager, DIST, diff) is None
    assert "dep_group" in manager.groups
    assert not manager.is_loaded("dep_group")
    assert manager.is_loaded("my_group")
    assert [c for c in app.calls if c[0] == "add"] == [("add", "HotDummyPlugin")]
    assert isolated_preferences.get(flag_path) is None


def test_respects_persisted_off_flag_for_added_dependency_group(
    monkeypatch, dummy_module, dep_module, isolated_preferences
):
    flag_path = f"{GROUP_ENABLED_PREFERENCES_PATH}.plugin_group_enabled.dep_group"
    isolated_preferences.set(flag_path, "False")
    _patch_with_dep(monkeypatch, dummy_module, dep_module)
    diff = EnvDiff(added={DIST: "1.0", DEP_DIST: "1.0"}, changed={}, removed={})
    app, manager = _App(), PluginGroupManager()

    assert hot_load.hot_load_installed(app, manager, DIST, diff) is None
    assert "dep_group" in manager.groups
    assert not manager.is_loaded("dep_group")
    assert manager.is_loaded("my_group")
    assert isolated_preferences.get(flag_path) == "False"


def test_does_not_reregister_already_installed_plugin_not_in_added(
    monkeypatch, dummy_module, dep_module
):
    _patch_with_dep(monkeypatch, dummy_module, dep_module)
    diff = EnvDiff(added={DIST: "1.0"}, changed={}, removed={})
    app, manager = _App(), PluginGroupManager()

    assert hot_load.hot_load_installed(app, manager, DIST, diff) is None
    assert manager.is_loaded("my_group")
    assert "dep_group" not in manager.groups


def test_refuses_when_dependency_module_is_already_imported(
    monkeypatch, dummy_module, dep_module
):
    importlib.import_module(dep_module)
    _patch_with_dep(monkeypatch, dummy_module, dep_module)
    diff = EnvDiff(added={DIST: "1.0", DEP_DIST: "1.0"}, changed={}, removed={})
    manager = PluginGroupManager()

    reason = hot_load.hot_load_installed(_App(), manager, DIST, diff)

    assert "hotload_dep_pkg" in reason and "already loaded" in reason
    assert "dep_group" not in manager.groups
    assert "my_group" not in manager.groups


def test_update_with_added_dependency_hot_loads_both_dependency_first(
    monkeypatch, dummy_module, dep_module
):
    _patch_with_dep(monkeypatch, dummy_module, dep_module)
    diff = EnvDiff(added={DEP_DIST: "1.0"}, changed={DIST: ("1.0", "2.0")}, removed={})
    app, manager = _App(), PluginGroupManager()

    assert hot_load.hot_load_installed(app, manager, DIST, diff) is None
    assert manager.is_loaded("dep_group")
    assert manager.is_loaded("my_group")
    assert [c for c in app.calls if c[0] == "add"] == [
        ("add", "HotDepPlugin"),
        ("add", "HotDummyPlugin"),
    ]


def test_unload_removed_dependencies_unloads_deregisters_and_purges(dep_module):
    app, manager = _enable_dep(dep_module)
    diff = EnvDiff(added={}, changed={}, removed={DIST: "1.0", DEP_DIST: "1.0"})

    reason = hot_load.unload_removed_dependencies(manager, app, diff, DIST)

    assert reason is None
    assert "dep_group" not in manager.groups
    assert dep_module not in sys.modules
    assert ("stop", "HotDepPlugin") in app.calls
    assert ("remove", "HotDepPlugin") in app.calls


def test_unload_removed_dependencies_leaves_unrelated_plugin_alone(dep_module):
    app, manager = _enable_dep(dep_module)
    diff = EnvDiff(added={}, changed={}, removed={DIST: "1.0"})

    reason = hot_load.unload_removed_dependencies(manager, app, diff, DIST)

    assert reason is None
    assert manager.is_loaded("dep_group")
    assert dep_module in sys.modules


def test_unload_removed_dependencies_skips_explicitly_uninstalled_dist(dummy_module):
    app, manager = _App(), PluginGroupManager()
    manager.register_manifest(_manifest(dummy_module), dist_name=DIST)
    manager.enable(app, "my_group")
    diff = EnvDiff(added={}, changed={}, removed={DIST: "1.0"})

    reason = hot_load.unload_removed_dependencies(manager, app, diff, DIST)

    assert reason is None
    assert manager.is_loaded("my_group")


def test_unload_removed_dependencies_tolerates_none_diff(dep_module):
    app, manager = _enable_dep(dep_module)

    reason = hot_load.unload_removed_dependencies(manager, app, None, DIST)

    assert reason is None
    assert manager.is_loaded("dep_group")


def _fail(msg):
    def _raise(*args, **kwargs):
        raise RuntimeError(msg)

    return _raise


def test_unload_removed_dependencies_returns_reason_on_failure(monkeypatch, dep_module):
    app, manager = _enable_dep(dep_module)
    monkeypatch.setattr(hot_load, "unload_for_change", _fail("boom"))
    diff = EnvDiff(added={}, changed={}, removed={DIST: "1.0", DEP_DIST: "1.0"})

    reason = hot_load.unload_removed_dependencies(manager, app, diff, DIST)

    assert reason is not None
    assert DEP_DIST in reason


def test_unload_removed_dependencies_fails_when_plugin_remains_in_application(
    monkeypatch, dep_module
):
    app, manager = _enable_dep(dep_module)
    monkeypatch.setattr(app, "remove_plugin", _fail("remove failed"))
    diff = EnvDiff(added={}, changed={}, removed={DIST: "1.0", DEP_DIST: "1.0"})

    reason = hot_load.unload_removed_dependencies(manager, app, diff, DIST)

    assert reason is not None
    assert "could not unload removed dependencies" in reason
    assert DEP_DIST in reason
    assert app.get_plugin("hotload_dep_pkg.plugin") is not None


def test_unload_removed_dependencies_purges_captured_modules_without_record(
    monkeypatch, dep_module
):
    helper_pkg = "hotload_dep_helper"
    helper_sub = f"{helper_pkg}.sub"
    monkeypatch.setitem(sys.modules, helper_pkg, SimpleNamespace())
    monkeypatch.setitem(sys.modules, helper_sub, SimpleNamespace())
    fake_dist = SimpleNamespace(
        files=[
            PurePath(f"{dep_module}.py"),
            PurePath(f"{helper_pkg}/__init__.py"),
            PurePath(f"{DEP_DIST}.dist-info/RECORD"),
        ]
    )
    monkeypatch.setattr(
        hot_load.importlib_metadata, "distribution", lambda _: fake_dist
    )

    captured = hot_load.capture_dist_top_modules([DEP_DIST])

    def _missing(name):
        raise importlib_metadata.PackageNotFoundError(name)

    monkeypatch.setattr(hot_load.importlib_metadata, "distribution", _missing)

    app, manager = _enable_dep(dep_module)
    diff = EnvDiff(added={}, changed={}, removed={DIST: "1.0", DEP_DIST: "1.0"})
    reason = hot_load.unload_removed_dependencies(
        manager, app, diff, DIST, captured_modules=captured
    )

    assert reason is None
    assert dep_module not in sys.modules
    assert helper_pkg not in sys.modules
    assert helper_sub not in sys.modules


def test_unload_removed_dependencies_without_captured_modules_keeps_default_purge(
    monkeypatch, dep_module
):
    helper_pkg = "hotload_dep_helper"
    monkeypatch.setitem(sys.modules, helper_pkg, SimpleNamespace())

    def _missing(name):
        raise importlib_metadata.PackageNotFoundError(name)

    monkeypatch.setattr(hot_load.importlib_metadata, "distribution", _missing)
    app, manager = _enable_dep(dep_module)
    diff = EnvDiff(added={}, changed={}, removed={DIST: "1.0", DEP_DIST: "1.0"})

    reason = hot_load.unload_removed_dependencies(manager, app, diff, DIST)

    assert reason is None
    assert dep_module not in sys.modules
    assert helper_pkg in sys.modules


def test_refuses_upgrade_when_dependent_plugin_is_loaded(
    monkeypatch, dummy_module, dep_module
):
    app, manager = _enable_dep(dep_module)
    app.calls.clear()
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    monkeypatch.setattr(hot_load, "dependent_plugins", lambda name, plugins: [DEP_DIST])
    diff = EnvDiff(added={}, changed={DIST: ("1.0", "2.0")}, removed={})

    reason = hot_load.hot_load_installed(app, manager, DIST, diff)

    assert reason is not None
    assert "dep_plugin" in reason
    assert "my_group" not in manager.groups
    assert app.calls == []


def test_hot_loads_upgrade_when_dependent_plugin_is_not_loaded(
    monkeypatch, dummy_module, dep_module
):
    app, manager = _App(), PluginGroupManager()
    manager.register_manifest(_dep_manifest(dep_module), dist_name=DEP_DIST)
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    monkeypatch.setattr(hot_load, "dependent_plugins", lambda name, plugins: [DEP_DIST])
    diff = EnvDiff(added={}, changed={DIST: ("1.0", "2.0")}, removed={})

    assert hot_load.hot_load_installed(app, manager, DIST, diff) is None
    assert manager.is_loaded("my_group")


def test_hot_loads_empty_diff_even_when_dependent_plugin_is_loaded(
    monkeypatch, dummy_module, dep_module
):
    app, manager = _enable_dep(dep_module)
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    monkeypatch.setattr(hot_load, "dependent_plugins", lambda name, plugins: [DEP_DIST])
    diff = EnvDiff(added={}, changed={}, removed={})

    assert hot_load.hot_load_installed(app, manager, DIST, diff) is None
    assert manager.is_loaded("my_group")


def test_refuses_upgrade_when_dependent_plugins_are_unknown(
    monkeypatch, dummy_module, dep_module
):
    app, manager = _enable_dep(dep_module)
    app.calls.clear()
    _patch_discovery(monkeypatch, _manifest(dummy_module))
    monkeypatch.setattr(hot_load, "dependent_plugins", lambda name, plugins: None)
    diff = EnvDiff(added={}, changed={DIST: ("1.0", "2.0")}, removed={})

    reason = hot_load.hot_load_installed(app, manager, DIST, diff)

    assert reason is not None
    assert "could not check" in reason
    assert "my_group" not in manager.groups
    assert app.calls == []


class _PendingChannelGate:
    """A channel never classified until its status arrives authorised."""

    def __init__(self):
        self.authorized = False

    def distribution_status(self, _dist_name):
        return {
            "authorized": self.authorized,
            "channel_url": "https://prefix.dev/org/new-channel",
            "visibility": "private" if self.authorized else "unknown",
            "eligibility": "allowed" if self.authorized else "pending",
            "reason": "" if self.authorized else "Checking access…",
        }

    def refresh_provenance(self):
        pass


def test_install_from_a_pending_channel_loads_when_its_status_arrives(
    monkeypatch, dummy_module
):
    manifest = manifest_from_dict(
        {
            "schema_version": 1,
            "name": "my_plugin",
            "packages": [dummy_module],
            "groups": [
                {
                    "name": "my_group",
                    "plugins": [f"{dummy_module}:HotDummyPlugin"],
                    "enabled_key": "plugin_group_enabled.my_group",
                    "default_enabled": False,
                }
            ],
        }
    )
    _patch_discovery(monkeypatch, manifest)
    gate = _PendingChannelGate()
    app, manager = FakeApp(), PluginGroupManager(access_gate=gate)

    reason = hot_load.hot_load_installed(app, manager, DIST, PURE_ADDITION)

    assert reason == hot_load.PENDING_VERIFICATION_REASON
    assert not manager.is_loaded("my_group")

    gate.authorized = True
    manager.reconcile_access(app)

    assert manager.is_loaded("my_group")
