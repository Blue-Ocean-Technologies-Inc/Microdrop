# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The update report is pure logic — these run Qt-free."""

# Microdrop package imports.
from plugin_management import package_installer
from plugin_management.env_snapshot import EnvDiff
from plugin_management.errors import ChannelAccessError, InstallError
from plugin_management.package_installer import EnvChangeResult
from plugin_management.update_model import (
    UpdateDialogModel,
    UpdateReport,
    compute_channels_update_report,
    compute_update_report,
    fetch_added_channel_lists,
)


def _pkg(name, version):
    return {"name": name, "version": version}


OLD = [
    _pkg("heater-microdrop-plugin", "1.0.0"),
    _pkg("magnet-microdrop-plugin", "1.0.0"),
]
NEW = [
    _pkg("heater-microdrop-plugin", "1.0.0"),
    _pkg("heater-microdrop-plugin", "1.0.2"),
    _pkg("magnet-microdrop-plugin", "1.0.0"),
    _pkg("shiny-new-plugin", "0.1.0"),
]


def test_update_detected_for_installed_older_version():
    report = compute_update_report(OLD, NEW, {"heater-microdrop-plugin": "1.0.0"})
    assert report.updates == [("heater-microdrop-plugin", "1.0.0", "1.0.2")]


def test_no_update_when_installed_is_current_or_newer():
    report = compute_update_report(
        OLD,
        NEW,
        {"heater-microdrop-plugin": "1.0.2", "magnet-microdrop-plugin": "2.0.0"},
    )
    assert report.updates == []


def test_new_plugin_is_absent_from_old_cache_and_not_installed():
    report = compute_update_report(OLD, NEW, {})
    assert report.new_plugins == [("shiny-new-plugin", "0.1.0")]


def test_first_launch_baseline_reports_no_new_plugins():
    report = compute_update_report([], NEW, {"heater-microdrop-plugin": "1.0.0"})
    assert report.new_plugins == []
    assert report.updates == [("heater-microdrop-plugin", "1.0.0", "1.0.2")]


def test_installed_but_gone_from_channel_is_ignored():
    report = compute_update_report(OLD, NEW, {"retired-plugin": "3.0.0"})
    assert all(name != "retired-plugin" for name, *_ in report.updates)


def test_has_content():
    assert not compute_update_report(OLD, OLD, {}).has_content
    assert compute_update_report(OLD, NEW, {}).has_content


def test_do_update_all_skips_already_latest_and_upgrades_older(monkeypatch):
    upgraded = []
    app_result = EnvChangeResult(
        name="app-plugin",
        diff=EnvDiff({}, {"app-plugin": ("1.0.0", "1.1.0")}, {}),
        requires_relaunch=False,
    )

    def _fake_upgrade(name, channel_url=None):
        upgraded.append(name)
        return app_result

    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {"dep_plugin": "2.0.0", "app-plugin": "1.0.0"},
    )
    monkeypatch.setattr(package_installer, "upgrade_package", _fake_upgrade)

    model = UpdateDialogModel(
        report=UpdateReport(
            updates=[
                ("dep-plugin", "1.0.0", "2.0.0"),
                ("app-plugin", "1.0.0", "1.1.0"),
            ]
        )
    )
    succeeded, failed = model.do_update_all()

    assert upgraded == ["app-plugin"]
    assert failed == []
    assert succeeded == [
        (
            "dep-plugin",
            EnvChangeResult(
                name="dep-plugin",
                diff=EnvDiff({}, {}, {}),
                requires_relaunch=False,
            ),
        ),
        ("app-plugin", app_result),
    ]


def test_do_update_all_falls_back_when_installed_dists_raises(monkeypatch):
    upgraded = []
    result = EnvChangeResult(
        name="app-plugin",
        diff=EnvDiff({}, {"app-plugin": ("1.0.0", "1.1.0")}, {}),
        requires_relaunch=False,
    )

    def _fail_dists():
        raise InstallError("boom")

    def _fake_upgrade(name, channel_url=None):
        upgraded.append(name)
        return result

    monkeypatch.setattr(package_installer, "installed_plugin_dists", _fail_dists)
    monkeypatch.setattr(package_installer, "upgrade_package", _fake_upgrade)

    model = UpdateDialogModel(
        report=UpdateReport(updates=[("app-plugin", "1.0.0", "1.1.0")])
    )
    succeeded, failed = model.do_update_all()

    assert upgraded == ["app-plugin"]
    assert failed == []
    assert succeeded == [("app-plugin", result)]


# --- every channel, each plugin against its own ---

PUBLIC = "https://prefix.dev/microdrop-plugins"
LAB = "https://prefix.dev/lab"


def test_each_plugin_is_checked_against_its_own_channel():
    lab_old = [_pkg("lab-plugin", "1.0.0")]
    lab_new = [
        _pkg("lab-plugin", "1.1.0"),
        _pkg("heater-microdrop-plugin", "9.0.0"),
        _pkg("lab-only-new", "0.1.0"),
    ]
    installed = {"heater-microdrop-plugin": "1.0.0", "lab-plugin": "1.0.0"}

    report = compute_channels_update_report(
        [(PUBLIC, OLD, NEW), (LAB, lab_old, lab_new)],
        installed,
        {"lab-plugin": LAB},
    )

    assert report.updates == [
        ("heater-microdrop-plugin", "1.0.0", "1.0.2"),
        ("lab-plugin", "1.0.0", "1.1.0"),
    ]
    assert report.new_plugins == [("shiny-new-plugin", "0.1.0")]


def test_plugin_installed_elsewhere_is_never_new():
    report = compute_channels_update_report(
        [(PUBLIC, OLD, NEW), (LAB, [_pkg("shiny-new-plugin", "0.1.0")], [])],
        {"shiny-new-plugin": "0.1.0"},
        {"shiny-new-plugin": LAB},
    )

    assert not report.has_content


def test_added_channel_that_cannot_be_listed_is_reported(monkeypatch, caplog):
    def refuse(channel_url):
        if channel_url == LAB:
            raise ChannelAccessError("401 Unauthorized", 401)

        raise InstallError("connection timed out")

    other = "https://prefix.dev/research"
    monkeypatch.setattr(package_installer, "read_cached_index", lambda url: [])
    monkeypatch.setattr(package_installer, "search_channel", refuse)

    lists, failed = fetch_added_channel_lists([LAB, other])

    assert lists == []
    assert failed == [(LAB, True), (other, False)]
    assert "refused access (HTTP 401)" in caplog.text


def test_failed_channels_surface_only_when_in_use(caplog):
    research = "https://prefix.dev/research"
    unused = "https://prefix.dev/unused"

    report = compute_channels_update_report(
        [(PUBLIC, OLD, OLD)],
        {"res-plugin": "1.0.0", "lab-plugin": "1.0.0"},
        {"res-plugin": research, "lab-plugin": LAB},
        failed_channels=[(research, True), (LAB, False), (unused, True)],
    )

    assert report.has_content is True
    assert report.failed_channels == [("research", True), ("lab", False)]

    model = UpdateDialogModel(report=report)

    assert model.has_failed_channels is True
    assert "research could not be checked." in model.failed_channels_html
    assert (
        "Sign in from Manage Plugins &gt; Browse Plugins…" in model.failed_channels_html
    )
    assert "lab could not be reached." in model.failed_channels_html
    assert "unused" not in model.failed_channels_html
    assert model.update_all_label == "Update plugins"

    unused_only = compute_channels_update_report(
        [(PUBLIC, OLD, OLD)],
        {},
        {},
        failed_channels=[(research, True), (LAB, False)],
    )

    assert unused_only.has_content is False
    assert unused_only.failed_channels == []

    with_updates = UpdateDialogModel(
        report=UpdateReport(
            updates=[("a", "1.0", "2.0"), ("b", "1.0", "1.1")],
        )
    )

    assert with_updates.update_all_label == "Update 2 plugins"


def test_channels_update_report_normalizes_names_and_passes_channel_on_upgrade(
    monkeypatch,
):
    lab_old = [_pkg("lab-plugin", "1.0.0")]
    lab_new = [_pkg("lab-plugin", "1.1.0")]

    report = compute_channels_update_report(
        [(PUBLIC, OLD, NEW), (LAB, lab_old, lab_new)],
        {"lab_plugin": "1.0.0"},
        {"lab-plugin": LAB},
    )

    assert report.updates == [("lab-plugin", "1.0.0", "1.1.0")]
    assert report.update_channels == {"lab-plugin": LAB}

    upgraded = []
    monkeypatch.setattr(
        package_installer,
        "upgrade_package",
        lambda name, channel_url=None: upgraded.append((name, channel_url)) or "ok",
    )

    model = UpdateDialogModel(report=report)
    succeeded, failed = model.do_update_all()

    assert failed == []
    assert succeeded == [("lab-plugin", "ok")]
    assert upgraded == [("lab-plugin", LAB)]
