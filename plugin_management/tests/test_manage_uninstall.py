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


def test_uninstall_remove_all_unloads_only_selected_and_reenables_on_error(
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

    assert unloaded == [("top", "top-plugin")]
    assert model.uninstall_calls == [("top-plugin", None)]
    assert reenabled == ["top-plugin"]


def test_finish_uninstall_change_unloads_removed_dependencies(monkeypatch):
    model = _FakeModel(dependencies={}, installed_plugins=[])
    controller = ManagePluginsController(model=model)
    unload_calls = []
    finished = []

    monkeypatch.setattr(
        manage_controller,
        "unload_removed_dependencies",
        lambda mgr, app, diff, dist, captured_modules=None: (
            unload_calls.append((mgr, app, diff, dist, captured_modules)) or None
        ),
    )
    monkeypatch.setattr(
        manage_controller,
        "finish_change",
        lambda task, msg, ok, reason: finished.append((msg, ok, reason)),
    )

    diff = EnvDiff({}, {}, {"top-plugin": "1.0.0", "mid-plugin": "2.0.0"})
    result = EnvChangeResult(name="top-plugin", diff=diff, requires_relaunch=False)
    controller._finish_uninstall_change("Uninstalled.", "top-plugin", result)

    assert unload_calls == [
        (model.manager, model.application, diff, "top-plugin", None)
    ]
    assert model.refreshed == 1
    assert model.refreshed_installed == 1
    assert finished == [("Uninstalled.", True, "")]


def test_finish_uninstall_change_refusal_reason_requires_relaunch(monkeypatch):
    model = _FakeModel(dependencies={}, installed_plugins=[])
    controller = ManagePluginsController(model=model)
    unload_calls = []
    finished = []
    reason = "could not unload removed dependencies: mid-plugin"

    monkeypatch.setattr(
        manage_controller,
        "unload_removed_dependencies",
        lambda mgr, app, diff, dist, captured_modules=None: (
            unload_calls.append((mgr, app, diff, dist, captured_modules)) or reason
        ),
    )
    monkeypatch.setattr(
        manage_controller,
        "finish_change",
        lambda task, msg, ok, msg_reason: finished.append((msg, ok, msg_reason)),
    )

    diff = EnvDiff({}, {}, {"top-plugin": "1.0.0", "mid-plugin": "2.0.0"})
    result = EnvChangeResult(name="top-plugin", diff=diff, requires_relaunch=False)
    controller._finish_uninstall_change("Uninstalled.", "top-plugin", result)

    assert unload_calls == [
        (model.manager, model.application, diff, "top-plugin", None)
    ]
    assert model.refreshed == 1
    assert model.refreshed_installed == 1
    assert finished == [("Uninstalled.", False, reason)]


def test_uninstall_remove_all_captures_dep_modules_before_uninstall(monkeypatch):
    deps = {"mid-plugin": "2.0.0", "leaf-plugin": "0.5.1"}
    model = _FakeModel(
        dependencies=deps,
        installed_plugins=[
            ("leaf", "Leaf", "leaf-plugin", ["leaf_group"]),
            ("mid", "Mid", "mid-plugin", ["mid_group"]),
        ],
    )
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    events = []
    captured_map = {"mid-plugin": {"mid_helper"}}
    unload_calls = []

    def _capture_modules(names):
        events.append(("capture", list(names)))

        return captured_map

    def _do_uninstall(dist_name, keep=None):
        events.append(("uninstall", dist_name, keep))

        return EnvChangeResult(
            name=dist_name,
            diff=EnvDiff({}, {}, {dist_name: "1.0.0", "mid-plugin": "2.0.0"}),
            requires_relaunch=False,
        )

    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: UNINSTALL_REMOVE_ALL_CHOICE
    )
    monkeypatch.setattr(manage_controller, "capture_dist_top_modules", _capture_modules)
    monkeypatch.setattr(manage_controller, "unload_for_change", lambda *a, **kw: None)
    monkeypatch.setattr(model, "do_uninstall", _do_uninstall)
    monkeypatch.setattr(
        manage_controller,
        "unload_removed_dependencies",
        lambda mgr, app, diff, dist, captured_modules=None: (
            unload_calls.append(captured_modules) or None
        ),
    )
    monkeypatch.setattr(manage_controller, "finish_change", lambda *a, **kw: None)

    controller._on_uninstall(
        SimpleNamespace(object=_row(label="Top", dist="top-plugin", manifest="top"))
    )
    result = captured["work"]()
    captured["done"](result)

    assert events == [
        ("capture", ["mid-plugin", "leaf-plugin"]),
        ("uninstall", "top-plugin", None),
    ]
    assert unload_calls == [captured_map]


def test_uninstall_keep_others_does_not_capture_dep_modules(monkeypatch):
    deps = {"heater-microdrop-plugin": "1.10.1"}
    model = _FakeModel(
        dependencies=deps,
        installed_plugins=[
            ("heater", "Heater", "heater-microdrop-plugin", ["heater_group"]),
        ],
    )
    controller = ManagePluginsController(model=model)
    captured = _capture_run(monkeypatch)
    capture_calls = []
    unload_calls = []

    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: UNINSTALL_KEEP_DEPS_CHOICE
    )
    monkeypatch.setattr(
        manage_controller,
        "capture_dist_top_modules",
        lambda names: capture_calls.append(list(names)) or {},
    )
    monkeypatch.setattr(manage_controller, "unload_for_change", lambda *a, **kw: None)
    monkeypatch.setattr(
        manage_controller,
        "unload_removed_dependencies",
        lambda mgr, app, diff, dist, captured_modules=None: (
            unload_calls.append(captured_modules) or None
        ),
    )
    monkeypatch.setattr(manage_controller, "finish_change", lambda *a, **kw: None)

    controller._on_uninstall(SimpleNamespace(object=_row()))
    result = captured["work"]()
    captured["done"](result)

    assert capture_calls == []
    assert unload_calls == [None]
