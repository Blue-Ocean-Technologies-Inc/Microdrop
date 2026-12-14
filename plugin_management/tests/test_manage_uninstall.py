# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for uninstalling plugins with dependency plugins (model + controller)."""

# Standard library imports.
from types import SimpleNamespace

# Enthought library imports.
from traits.api import Any, Dict, HasTraits, Instance, Int, List, Str

# Microdrop package imports.
from plugin_management import manage_controller, package_installer, plugin_dependencies
from plugin_management.consts import (
    UNINSTALL_KEEP_DEPS_CHOICE,
    UNINSTALL_REMOVE_ALL_CHOICE,
)
from plugin_management.manage_controller import ManagePluginsController
from plugin_management.manage_model import InstalledPackageRow, ManagePluginsModel
from plugin_management.package_installer import EnvChangeResult, EnvDiff


class _FakeModel(HasTraits):
    """Minimal Qt-free stand-in for ManagePluginsModel in controller tests."""

    #: Stand-in PluginGroupManager and Envisage application.
    manager = Any()
    application = Any()

    #: Observed by ManagePluginsController's per-row @observe handlers.
    installed_rows = List(Instance(InstalledPackageRow))

    #: Canned dependency map and installed-plugin tuples for tests.
    _dependencies = Dict(Str, Str)
    _installed_plugins = List()

    #: Recorded uninstall invocations and refresh counts.
    uninstall_calls = List()
    refreshed = Int(0)
    refreshed_installed = Int(0)

    def __init__(self, *, dependencies=None, installed_plugins=(), **traits):
        super().__init__(
            _dependencies=dict(dependencies or {}),
            _installed_plugins=list(installed_plugins),
            **traits,
        )

    def _manager_default(self):
        return object()

    def _application_default(self):
        return object()

    def removable_plugin_dependencies(self, dist_name):
        return dict(self._dependencies)

    def installed_plugins(self):
        return list(self._installed_plugins)

    def do_uninstall(self, dist_name, keep=None):
        self.uninstall_calls.append((dist_name, keep))

        return SimpleNamespace(diff=None, requires_relaunch=False)

    def refresh(self):
        self.refreshed += 1

    def refresh_installed(self):
        self.refreshed_installed += 1


def _row(
    label="Lights & Heater",
    dist="lights-and-heater",
    manifest="lights_and_heater",
):
    return InstalledPackageRow(
        name=dist, dist_name=dist, label=label, manifest_name=manifest
    )


def _capture_run(monkeypatch):
    """Stub ManagePluginsController._run so tests can invoke work/error directly."""
    captured = {}

    def fake_run(self, work, *, title, message, done, error=None):
        captured["work"] = work
        captured["title"] = title
        captured["message"] = message
        captured["done"] = done
        captured["error"] = error

    monkeypatch.setattr(ManagePluginsController, "_run", fake_run)

    return captured


def test_manage_model_exposes_dependencies_and_forwards_keep(monkeypatch):
    seen = {}
    monkeypatch.setattr(
        plugin_dependencies,
        "removable_plugin_dependencies",
        lambda name: {"heater-microdrop-plugin": "1.10.1"},
    )
    monkeypatch.setattr(
        package_installer,
        "uninstall_package",
        lambda name, keep=None: seen.update(name=name, keep=keep),
    )

    model = ManagePluginsModel()

    assert model.removable_plugin_dependencies("lights-and-heater") == {
        "heater-microdrop-plugin": "1.10.1"
    }
    model.do_uninstall("lights-and-heater", keep={"heater-microdrop-plugin": "1.10.1"})

    assert seen == {
        "name": "lights-and-heater",
        "keep": {"heater-microdrop-plugin": "1.10.1"},
    }


def test_uninstall_without_dependencies_uses_confirm(monkeypatch):
    model = _FakeModel(dependencies={}, installed_plugins=[])
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    dialogs = []
    unloaded = []

    monkeypatch.setattr(
        manage_controller,
        "confirm",
        lambda **kw: dialogs.append(("confirm", kw)) or manage_controller.YES,
    )
    monkeypatch.setattr(
        manage_controller,
        "choose",
        lambda **kw: dialogs.append(("choose", kw)),
    )
    monkeypatch.setattr(
        manage_controller,
        "unload_for_change",
        lambda mgr, app, manifest, dist: unloaded.append((manifest, dist)),
    )

    controller._on_uninstall(SimpleNamespace(object=_row()))
    captured["work"]()

    assert [kind for kind, _ in dialogs] == ["confirm"]
    assert unloaded == [("lights_and_heater", "lights-and-heater")]
    assert model.uninstall_calls == [("lights-and-heater", None)]


def test_uninstall_with_dependencies_cancel_aborts(monkeypatch):
    deps = {
        "heater-microdrop-plugin": "1.10.1",
        "unknown-dep-plugin": "0.1.0",
    }
    model = _FakeModel(
        dependencies=deps,
        installed_plugins=[
            ("heater", "Heater <Pro>", "heater_microdrop_plugin", ["heater_group"]),
        ],
    )
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    choose_kwargs = {}
    unloaded = []

    monkeypatch.setattr(
        manage_controller,
        "choose",
        lambda **kw: choose_kwargs.update(kw) or None,
    )
    monkeypatch.setattr(
        manage_controller,
        "unload_for_change",
        lambda mgr, app, manifest, dist: unloaded.append((manifest, dist)),
    )

    controller._on_uninstall(SimpleNamespace(object=_row()))

    assert choose_kwargs["choices"] == (
        UNINSTALL_KEEP_DEPS_CHOICE,
        UNINSTALL_REMOVE_ALL_CHOICE,
    )
    assert "Lights &amp; Heater" in choose_kwargs["message"]
    assert "<li>Heater &lt;Pro&gt;</li>" in choose_kwargs["message"]
    assert "<li>unknown-dep-plugin</li>" in choose_kwargs["message"]
    assert unloaded == []
    assert captured == {}


def test_uninstall_keep_others_passes_keep_and_unloads_only_selected(monkeypatch):
    deps = {
        "heater-microdrop-plugin": "1.10.1",
        "fluorescence-microdrop-plugin": "3.0.2",
    }
    model = _FakeModel(
        dependencies=deps,
        installed_plugins=[
            ("heater", "Heater", "heater-microdrop-plugin", ["heater_group"]),
            (
                "fluorescence",
                "Fluorescence",
                "fluorescence-microdrop-plugin",
                ["fluor_group"],
            ),
        ],
    )
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    unloaded = []
    reenabled = []

    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: UNINSTALL_KEEP_DEPS_CHOICE
    )
    monkeypatch.setattr(
        manage_controller,
        "unload_for_change",
        lambda mgr, app, manifest, dist: unloaded.append((manifest, dist)),
    )
    monkeypatch.setattr(
        manage_controller,
        "hot_load_installed",
        lambda app, mgr, dist, diff: reenabled.append(dist) or None,
    )

    controller._on_uninstall(SimpleNamespace(object=_row()))
    captured["work"]()
    captured["error"](RuntimeError("boom"))

    assert unloaded == [("lights_and_heater", "lights-and-heater")]
    assert model.uninstall_calls == [("lights-and-heater", deps)]
    assert reenabled == ["lights-and-heater"]


def test_uninstall_remove_all_unloads_deps_and_reenables_deps_first_on_error(
    monkeypatch,
):
    deps = {
        "mid-plugin": "2.0.0",
        "leaf-plugin": "0.5.1",
    }
    model = _FakeModel(
        dependencies=deps,
        installed_plugins=[
            ("leaf", "Leaf", "leaf-plugin", ["leaf_group"]),
            ("mid", "Mid", "mid-plugin", ["mid_group"]),
        ],
    )
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    unloaded = []
    reenabled = []

    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: UNINSTALL_REMOVE_ALL_CHOICE
    )
    monkeypatch.setattr(
        manage_controller,
        "unload_for_change",
        lambda mgr, app, manifest, dist: unloaded.append((manifest, dist)),
    )
    monkeypatch.setattr(
        manage_controller,
        "hot_load_installed",
        lambda app, mgr, dist, diff: reenabled.append(dist) or None,
    )

    controller._on_uninstall(
        SimpleNamespace(object=_row(label="Top", dist="top-plugin", manifest="top"))
    )
    captured["work"]()
    captured["error"](RuntimeError("boom"))

    assert unloaded == [
        ("top", "top-plugin"),
        ("mid", "mid-plugin"),
        ("leaf", "leaf-plugin"),
    ]
    assert model.uninstall_calls == [("top-plugin", None)]
    assert reenabled == ["leaf-plugin", "mid-plugin", "top-plugin"]


def test_uninstall_unload_failure_on_dep_reenables_unloaded_and_aborts(monkeypatch):
    deps = {
        "mid-plugin": "2.0.0",
        "leaf-plugin": "0.5.1",
    }
    model = _FakeModel(
        dependencies=deps,
        installed_plugins=[
            ("leaf", "Leaf", "leaf-plugin", ["leaf_group"]),
            ("mid", "Mid", "mid-plugin", ["mid_group"]),
        ],
    )
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    reenabled = []
    errors = []

    def fake_unload(mgr, app, manifest, dist):
        if dist == "leaf-plugin":
            raise RuntimeError("unload boom")

    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: UNINSTALL_REMOVE_ALL_CHOICE
    )
    monkeypatch.setattr(manage_controller, "unload_for_change", fake_unload)
    monkeypatch.setattr(
        manage_controller,
        "hot_load_installed",
        lambda app, mgr, dist, diff: reenabled.append(dist) or None,
    )
    monkeypatch.setattr(
        manage_controller,
        "error_dialog",
        lambda **kw: errors.append(kw),
    )

    controller._on_uninstall(
        SimpleNamespace(object=_row(label="Top", dist="top-plugin", manifest="top"))
    )

    assert reenabled == ["mid-plugin", "top-plugin"]
    assert [e["message"] for e in errors] == ["unload boom"]
    assert captured == {}


def test_uninstall_unload_failure_on_selected_shows_error_and_aborts(monkeypatch):
    model = _FakeModel(dependencies={}, installed_plugins=[])
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    reenabled = []
    errors = []

    def fake_unload(mgr, app, manifest, dist):
        raise RuntimeError("selected boom")

    monkeypatch.setattr(
        manage_controller, "confirm", lambda **kw: manage_controller.YES
    )
    monkeypatch.setattr(manage_controller, "unload_for_change", fake_unload)
    monkeypatch.setattr(
        manage_controller,
        "hot_load_installed",
        lambda app, mgr, dist, diff: reenabled.append(dist) or None,
    )
    monkeypatch.setattr(
        manage_controller,
        "error_dialog",
        lambda **kw: errors.append(kw),
    )

    controller._on_uninstall(SimpleNamespace(object=_row()))

    assert reenabled == []
    assert [e["message"] for e in errors] == ["selected boom"]
    assert captured == {}


def test_finish_uninstall_change_skips_reenable_for_removed_dependency(monkeypatch):
    model = _FakeModel(dependencies={}, installed_plugins=[])
    controller = ManagePluginsController(model=model)
    reenabled = []
    finished = []

    monkeypatch.setattr(
        manage_controller, "unload_removed_dependencies", lambda *a: None
    )
    monkeypatch.setattr(
        manage_controller,
        "hot_load_installed",
        lambda app, mgr, dist, diff: reenabled.append((dist, diff)) or None,
    )
    monkeypatch.setattr(
        manage_controller,
        "finish_change",
        lambda task, msg, ok, reason: finished.append((msg, ok, reason)),
    )

    result = EnvChangeResult(
        name="top-plugin",
        diff=EnvDiff(
            {},
            {},
            {"top-plugin": "1.0.0", "heater-microdrop-plugin": "1.10.1"},
        ),
        requires_relaunch=False,
    )
    controller._finish_uninstall_change(
        "Uninstalled.",
        "top-plugin",
        result,
        unloaded_deps=["heater_microdrop_plugin"],
    )

    assert reenabled == []
    assert model.refreshed == 1
    assert model.refreshed_installed == 1
    assert finished == [("Uninstalled.", True, "")]


def test_finish_uninstall_change_reenables_unremoved_dependency(monkeypatch):
    model = _FakeModel(dependencies={}, installed_plugins=[])
    controller = ManagePluginsController(model=model)
    reenabled = []
    finished = []

    def fake_hot_load(app, mgr, dist, diff):
        assert model.refreshed == 0
        assert model.refreshed_installed == 0
        reenabled.append((dist, diff))

        return None

    monkeypatch.setattr(
        manage_controller, "unload_removed_dependencies", lambda *a: None
    )
    monkeypatch.setattr(manage_controller, "hot_load_installed", fake_hot_load)
    monkeypatch.setattr(
        manage_controller,
        "finish_change",
        lambda task, msg, ok, reason: finished.append((msg, ok, reason)),
    )

    result = EnvChangeResult(
        name="top-plugin",
        diff=EnvDiff({}, {}, {"top-plugin": "1.0.0", "mid-plugin": "2.0.0"}),
        requires_relaunch=False,
    )
    controller._finish_uninstall_change(
        "Uninstalled.",
        "top-plugin",
        result,
        unloaded_deps=["mid-plugin", "leaf-plugin"],
    )

    assert reenabled == [("leaf-plugin", EnvDiff({}, {}, {}))]
    assert model.refreshed == 1
    assert model.refreshed_installed == 1
    assert finished == [("Uninstalled.", True, "")]


def test_finish_uninstall_change_none_diff_reenables_nothing(monkeypatch):
    model = _FakeModel(dependencies={}, installed_plugins=[])
    controller = ManagePluginsController(model=model)
    reenabled = []
    finished = []

    monkeypatch.setattr(
        manage_controller, "unload_removed_dependencies", lambda *a: None
    )
    monkeypatch.setattr(
        manage_controller,
        "hot_load_installed",
        lambda app, mgr, dist, diff: reenabled.append((dist, diff)) or None,
    )
    monkeypatch.setattr(
        manage_controller,
        "finish_change",
        lambda task, msg, ok, reason: finished.append((msg, ok, reason)),
    )

    result = EnvChangeResult(name="top-plugin", diff=None, requires_relaunch=True)
    controller._finish_uninstall_change(
        "Uninstalled.",
        "top-plugin",
        result,
        unloaded_deps=["heater-microdrop-plugin"],
    )

    assert reenabled == []
    assert model.refreshed == 1
    assert model.refreshed_installed == 1
    assert finished == [("Uninstalled.", False, "")]
