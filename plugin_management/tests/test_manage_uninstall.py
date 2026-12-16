# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for uninstalling plugins with dependency plugins."""

# Standard library imports.
from types import SimpleNamespace

# Enthought library imports.
from traits.api import Any, Dict, HasTraits, Instance, Int, List, Str

# Microdrop package imports.
from plugin_management import (
    job_runner,
    manage_controller,
    package_installer,
    plugin_dependencies,
)
from plugin_management.consts import (
    UNINSTALL_KEEP_DEPS_CHOICE,
    UNINSTALL_REMOVE_ALL_CHOICE,
)
from plugin_management.env_snapshot import EnvDiff
from plugin_management.job_runner import PluginJobRunner
from plugin_management.jobs_model import PluginJobsModel
from plugin_management.manage_controller import ManagePluginsController
from plugin_management.manage_model import InstalledPackageRow, ManagePluginsModel
from plugin_management.package_installer import EnvChangeResult


class _FakeModel(HasTraits):
    """Minimal Qt-free stand-in for ManagePluginsModel."""

    manager = Any()
    application = Any()
    jobs = Instance(PluginJobsModel)
    installed_rows = List(Instance(InstalledPackageRow))
    dependencies = Dict(Str, Str)
    installed = List()
    uninstall_calls = List()
    refreshed = Int(0)
    refreshed_installed = Int(0)

    def _jobs_default(self):
        return PluginJobsModel(dispatch=lambda fn, *a, **kw: fn(*a, **kw))

    def _manager_default(self):
        return object()

    def _application_default(self):
        return object()

    def removable_plugin_dependencies(self, dist_name):
        return dict(self.dependencies)

    def installed_plugins(self):
        return list(self.installed)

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


def _capture_submit(monkeypatch):
    captured = {}

    def fake_submit(self, label, work, on_success=None, on_error=None, prepare=None):
        captured.update(
            label=label,
            work=work,
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
        )

        return True

    monkeypatch.setattr(PluginJobsModel, "submit", fake_submit)

    return captured


def _controller(model):
    cards = []
    runner = PluginJobRunner(
        jobs=model.jobs,
        application=model.application,
        manager=model.manager,
        post_notification=cards.append,
    )

    return ManagePluginsController(model=model, job_runner=runner), cards


def test_manage_model_exposes_dependencies_and_forwards_keep(monkeypatch):
    seen = {}
    installed = {"lights-and-heater": "1.0.0", "heater-microdrop-plugin": "1.10.1"}
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: installed)
    monkeypatch.setattr(
        plugin_dependencies,
        "removable_plugin_dependencies",
        lambda name, plugins: (
            seen.update(lookup=(name, plugins)) or {"heater-microdrop-plugin": "1.10.1"}
        ),
    )
    monkeypatch.setattr(
        package_installer,
        "uninstall_package",
        lambda name, keep=None: seen.update(uninstall=(name, keep)),
    )

    model = ManagePluginsModel()
    deps = model.removable_plugin_dependencies("lights-and-heater")
    model.do_uninstall("lights-and-heater", keep=deps)

    assert deps == {"heater-microdrop-plugin": "1.10.1"}
    assert seen == {
        "lookup": ("lights-and-heater", installed),
        "uninstall": ("lights-and-heater", deps),
    }


def test_uninstall_without_dependencies_uses_confirm(monkeypatch):
    model = _FakeModel()
    controller, _cards = _controller(model)
    captured = _capture_submit(monkeypatch)
    dialogs = []
    unloaded = []
    uninstalled = []
    monkeypatch.setattr(
        manage_controller,
        "confirm",
        lambda **kw: dialogs.append("confirm") or manage_controller.YES,
    )
    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: dialogs.append("choose")
    )
    monkeypatch.setattr(
        job_runner,
        "unload_for_change",
        lambda mgr, app, manifest, dist: unloaded.append((manifest, dist)),
    )
    monkeypatch.setattr(
        package_installer,
        "uninstall_package",
        lambda dist, keep=None: uninstalled.append((dist, keep)),
    )

    controller._on_uninstall(SimpleNamespace(object=_row()))
    assert unloaded == []
    captured["prepare"]()
    captured["work"]()

    assert dialogs == ["confirm"]
    assert unloaded == [("lights_and_heater", "lights-and-heater")]
    assert uninstalled == [("lights-and-heater", None)]


def test_uninstall_keep_dependencies(monkeypatch):
    deps = {"heater-microdrop-plugin": "1.10.1"}
    model = _FakeModel(
        dependencies=deps,
        installed=[("heater", "Heater", "heater-microdrop-plugin", ["heater_group"])],
    )
    controller, _cards = _controller(model)
    captured = _capture_submit(monkeypatch)
    unloaded = []
    uninstalled = []
    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: UNINSTALL_KEEP_DEPS_CHOICE
    )
    monkeypatch.setattr(
        job_runner,
        "unload_for_change",
        lambda mgr, app, manifest, dist: unloaded.append((manifest, dist)),
    )
    monkeypatch.setattr(
        package_installer,
        "uninstall_package",
        lambda dist, keep=None: uninstalled.append((dist, keep)),
    )

    controller._on_uninstall(SimpleNamespace(object=_row()))
    assert unloaded == []
    captured["prepare"]()
    captured["work"]()

    assert unloaded == [("lights_and_heater", "lights-and-heater")]
    assert uninstalled == [("lights-and-heater", deps)]


def test_uninstall_remove_all_captures_modules_before_uninstall(monkeypatch):
    deps = {"mid-plugin": "2.0.0", "leaf-plugin": "0.5.1"}
    model = _FakeModel(dependencies=deps)
    controller, _cards = _controller(model)
    captured = _capture_submit(monkeypatch)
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
    monkeypatch.setattr(job_runner, "unload_for_change", lambda *a, **kw: None)
    monkeypatch.setattr(package_installer, "uninstall_package", _do_uninstall)
    monkeypatch.setattr(
        job_runner,
        "unload_removed_dependencies",
        lambda mgr, app, diff, dist, captured_modules=None: (
            unload_calls.append(captured_modules) or None
        ),
    )

    controller._on_uninstall(
        SimpleNamespace(object=_row(label="Top", dist="top-plugin", manifest="top"))
    )
    result = captured["work"]()
    captured["on_success"](result)

    assert events == [
        ("capture", ["mid-plugin", "leaf-plugin"]),
        ("uninstall", "top-plugin", None),
    ]
    assert unload_calls == [captured_map]


def test_uninstall_with_dependencies_cancel_aborts(monkeypatch):
    deps = {"heater-microdrop-plugin": "1.10.1", "unknown-dep-plugin": "0.1.0"}
    model = _FakeModel(
        dependencies=deps,
        installed=[
            ("heater", "Heater <Pro>", "heater_microdrop_plugin", ["heater_group"])
        ],
    )
    controller, _cards = _controller(model)
    captured = _capture_submit(monkeypatch)
    choose_kwargs = {}
    unloaded = []
    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: choose_kwargs.update(kw) or None
    )
    monkeypatch.setattr(
        job_runner,
        "unload_for_change",
        lambda mgr, app, manifest, dist: unloaded.append((manifest, dist)),
    )

    controller._on_uninstall(SimpleNamespace(object=_row()))

    assert "Lights &amp; Heater" in choose_kwargs["message"]
    assert "<li>Heater &lt;Pro&gt;</li>" in choose_kwargs["message"]
    assert "<li>unknown-dep-plugin</li>" in choose_kwargs["message"]
    assert unloaded == []
    assert captured == {}


def test_uninstall_reports_unload_reason_via_card_and_relaunch(monkeypatch):
    model = _FakeModel()
    controller, cards = _controller(model)
    captured = _capture_submit(monkeypatch)
    finished = []
    reason = "could not unload removed dependencies: mid-plugin"
    monkeypatch.setattr(
        manage_controller, "confirm", lambda **kw: manage_controller.YES
    )
    monkeypatch.setattr(job_runner, "unload_for_change", lambda *a, **kw: None)
    monkeypatch.setattr(
        job_runner, "unload_removed_dependencies", lambda *a, **kw: reason
    )
    monkeypatch.setattr(
        manage_controller,
        "finish_change",
        lambda task, msg, ok, msg_reason: finished.append((msg, ok, msg_reason)),
    )

    controller._on_uninstall(
        SimpleNamespace(object=_row(label="Top", dist="top-plugin", manifest="top"))
    )
    diff = EnvDiff({}, {}, {"top-plugin": "1.0.0", "mid-plugin": "2.0.0"})
    result = EnvChangeResult(name="top-plugin", diff=diff, requires_relaunch=False)
    captured["on_success"](result)

    assert len(cards) == 2
    assert reason in cards[-1]["detail"]
    assert finished == [("Uninstalled <b>Top</b>.", False, reason)]


def test_uninstall_failure_reenables_only_selected_plugin(monkeypatch):
    model = _FakeModel(dependencies={"mid-plugin": "2.0.0"})
    controller, cards = _controller(model)
    captured = _capture_submit(monkeypatch)
    reenabled = []
    monkeypatch.setattr(
        manage_controller, "choose", lambda **kw: UNINSTALL_REMOVE_ALL_CHOICE
    )
    monkeypatch.setattr(job_runner, "unload_for_change", lambda *a, **kw: None)
    monkeypatch.setattr(manage_controller, "capture_dist_top_modules", lambda names: {})
    monkeypatch.setattr(
        job_runner,
        "hot_load_installed",
        lambda app, mgr, dist, diff: reenabled.append(dist) or None,
    )

    controller._on_uninstall(
        SimpleNamespace(object=_row(label="Top", dist="top-plugin", manifest="top"))
    )
    captured["on_error"](RuntimeError("boom"))

    assert reenabled == ["top-plugin"]
    assert cards[-1]["needs_attention"] is True
    assert "boom" in cards[-1]["detail"]


def test_uninstall_refreshes_the_access_gate_provenance(monkeypatch):
    invalidated = []
    model = _FakeModel(
        manager=SimpleNamespace(invalidate_provenance=lambda: invalidated.append(1))
    )
    controller, _cards = _controller(model)
    captured = _capture_submit(monkeypatch)
    monkeypatch.setattr(
        manage_controller, "confirm", lambda **kw: manage_controller.YES
    )
    monkeypatch.setattr(
        job_runner, "unload_removed_dependencies", lambda *a, **kw: None
    )

    controller._on_uninstall(
        SimpleNamespace(object=_row(label="Top", dist="top-plugin", manifest="top"))
    )
    diff = EnvDiff({}, {}, {"top-plugin": "1.0.0"})
    captured["on_success"](
        EnvChangeResult(name="top-plugin", diff=diff, requires_relaunch=False)
    )

    assert invalidated == [1]
