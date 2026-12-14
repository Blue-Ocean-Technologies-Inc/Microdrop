# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the channel search/parse/cache data layer."""

# Standard library imports.
import json
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import package_installer, paths
from plugin_management.consts import PLUGIN_CHANNEL_URL

# Microdrop utils imports.
from microdrop_utils.environment_update import EnvironmentUpdateError, ExternalPlugin

SAMPLE_STDOUT = """ WARN some deprecation warning on stderr-ish text
Using channels: https://prefix.dev/microdrop-plugins/
{
  "noarch": [
    {
      "name": "scipy_analysis",
      "version": "0.1.0",
      "build": "pyh4616a5c_0",
      "depends": ["scipy >=1.10", "python >=3.11"],
      "size": 5485,
      "timestamp": 1782507668846,
      "fn": "scipy_analysis-0.1.0-pyh4616a5c_0.conda",
      "url": "https://prefix.dev/microdrop-plugins/noarch/scipy_analysis-0.1.0-pyh4616a5c_0.conda"
    }
  ]
}
"""


def test_parse_search_json_flattens_subdirs():
    pkgs = package_installer._parse_search_json(SAMPLE_STDOUT)
    assert [p["name"] for p in pkgs] == ["scipy_analysis"]
    assert pkgs[0]["version"] == "0.1.0"


def test_parse_search_json_no_json_raises():
    with pytest.raises(package_installer.InstallError):
        package_installer._parse_search_json("no json here")


def test_search_channel_writes_cache(tmp_path, monkeypatch):
    cache = tmp_path / "plugin_index.json"
    monkeypatch.setattr(paths, "plugin_index_file", lambda: cache)

    class _Proc:
        stdout = SAMPLE_STDOUT

    monkeypatch.setattr(package_installer, "_run", lambda *a, **k: _Proc())

    result = package_installer.search_channel(PLUGIN_CHANNEL_URL)
    assert result[0]["name"] == "scipy_analysis"
    assert json.loads(cache.read_text(encoding="utf-8"))[0]["name"] == "scipy_analysis"


def test_read_cached_index_missing_returns_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "plugin_index_file", lambda: tmp_path / "missing.json")
    assert package_installer.read_cached_index() == []


def test_read_cached_index_valid_json(tmp_path, monkeypatch):
    cache = tmp_path / "plugin_index.json"
    data = [{"name": "my_plugin", "version": "1.0.0"}]
    cache.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(paths, "plugin_index_file", lambda: cache)
    assert package_installer.read_cached_index() == data


def test_read_cached_index_malformed_json(tmp_path, monkeypatch):
    cache = tmp_path / "plugin_index.json"
    cache.write_text("not valid json {{{{", encoding="utf-8")
    monkeypatch.setattr(paths, "plugin_index_file", lambda: cache)
    assert package_installer.read_cached_index() == []


def test_ensure_channel_registered_passes_url(monkeypatch):
    calls = []
    monkeypatch.setattr(
        package_installer,
        "_run",
        lambda args, cwd=None: calls.append((list(args), cwd)),
    )
    monkeypatch.setattr(package_installer, "_registered_channels", set())
    package_installer._ensure_channel_registered(
        "https://prefix.dev/microdrop-plugins", cwd=None
    )
    assert calls[0][0] == [
        "workspace",
        "channel",
        "add",
        "https://prefix.dev/microdrop-plugins",
    ]


def test_ensure_channel_registered_memoizes_per_process(monkeypatch):
    """The channel URL is a fixed constant; re-registering it on every install
    wastes a pixi subprocess. Once per (url, workspace) per run is enough."""
    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(list(args))
    )
    monkeypatch.setattr(package_installer, "_registered_channels", set())
    package_installer._ensure_channel_registered("https://c", cwd=None)
    package_installer._ensure_channel_registered("https://c", cwd=None)
    assert len(calls) == 1


def test_install_from_channel_adds_and_returns(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    (tmp_path / "pixi.lock").write_text("lock", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(list(args))
    )
    result = package_installer.install_from_channel(
        "scipy_analysis", "https://prefix.dev/microdrop-plugins", cwd=tmp_path
    )
    assert ["add", "scipy_analysis"] in calls
    assert result.name == "scipy_analysis"
    # The fake _run returns None, so snapshotting fails -> unknown -> relaunch.
    assert result.diff is None
    assert result.requires_relaunch is True


def test_install_from_channel_rolls_back(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    (tmp_path / "pixi.lock").write_text("lock", encoding="utf-8")

    def fake_run(args, cwd=None):
        if args[:1] == ["add"]:
            raise package_installer.InstallError("boom")

    monkeypatch.setattr(package_installer, "_run", fake_run)
    with pytest.raises(package_installer.InstallError):
        package_installer.install_from_channel("x", "https://c", cwd=tmp_path)
    assert (tmp_path / "pyproject.toml").read_text(encoding="utf-8") == "orig"


def test_installed_plugin_dists_shape():
    """Every entry maps a non-empty dist name to a non-empty version string;
    only distributions advertising the microdrop.plugins entry point appear."""
    dists = package_installer.installed_plugin_dists()
    assert isinstance(dists, dict)
    for name, version in dists.items():
        assert name and isinstance(name, str)
        assert version and isinstance(version, str)


def _rec(name, version, build="b0", kind="conda"):
    return {"name": name, "version": version, "build": build, "kind": kind}


class _FakeRun:
    """Stands in for package_installer._run.

    Serves a different `pixi list --json` payload on each successive `list`
    call, so an install can be made to look purely additive or not."""

    def __init__(self, *list_payloads):
        self.payloads = list(list_payloads)
        self.calls = []

    def __call__(self, args, cwd=None):
        self.calls.append(list(args))
        if args[:1] == ["list"]:
            return SimpleNamespace(stdout=json.dumps(self.payloads.pop(0)))
        return None


def test_install_pure_addition_does_not_require_relaunch(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    fake = _FakeRun(
        [_rec("numpy", "2.1.0")], [_rec("numpy", "2.1.0"), _rec("my-plugin", "1.0.0")]
    )
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.install_from_channel(
        "my-plugin", "https://c", cwd=tmp_path
    )

    assert result.requires_relaunch is False
    assert result.diff.added == {"my-plugin": "1.0.0"}


def test_install_that_bumps_a_dep_requires_relaunch(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    fake = _FakeRun(
        [_rec("numpy", "2.1.0")], [_rec("numpy", "2.2.0"), _rec("my-plugin", "1.0.0")]
    )
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.install_from_channel(
        "my-plugin", "https://c", cwd=tmp_path
    )

    assert result.requires_relaunch is True
    assert result.diff.changed == {"numpy": ("2.1.0", "2.2.0")}


def test_install_snapshot_failure_still_installs_and_asks_relaunch(
    tmp_path, monkeypatch
):
    """A broken `pixi list` must never break the install — it degrades to the
    relaunch prompt."""
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")

    def fake_run(args, cwd=None):
        if args[:1] == ["list"]:
            raise package_installer.InstallError("list exploded")
        return None

    monkeypatch.setattr(package_installer, "_run", fake_run)

    result = package_installer.install_from_channel(
        "my-plugin", "https://c", cwd=tmp_path
    )

    assert result.name == "my-plugin"
    assert result.diff is None
    assert result.requires_relaunch is True


def test_uninstall_pure_removal_does_not_require_relaunch(tmp_path, monkeypatch):
    fake = _FakeRun(
        [_rec("numpy", "2.1.0"), _rec("my-plugin", "1.0.0")], [_rec("numpy", "2.1.0")]
    )
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.uninstall_package("my-plugin", cwd=tmp_path)

    assert result.requires_relaunch is False
    assert result.diff.removed == {"my-plugin": "1.0.0"}


def test_uninstall_failure_raises(tmp_path, monkeypatch):
    """A failed `pixi remove` must RAISE, not be swallowed — swallowing made
    it indistinguishable from success-needing-relaunch, so the UI reported
    'Uninstalled X.' for a package still on disk. The controllers' on_error
    path turns the raise into an error dialog."""

    def fake_run(args, cwd=None):
        if args[:1] == ["remove"]:
            raise package_installer.InstallError("boom")
        return SimpleNamespace(stdout=json.dumps([_rec("numpy", "2.1.0")]))

    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(package_installer.InstallError):
        package_installer.uninstall_package("my-plugin", cwd=tmp_path)


def test_reinstall_diffs_across_the_whole_cycle(tmp_path, monkeypatch):
    """The diff must span pre-remove -> post-add: a plugin-only dep that left
    and came back at a DIFFERENT version is a change (its old build may still
    be imported), never a harmless addition against the post-remove trough."""
    fake = _FakeRun(
        [_rec("my-plugin", "1.0"), _rec("scipy", "1.10")],
        [_rec("my-plugin", "2.0"), _rec("scipy", "1.11")],
    )
    monkeypatch.setattr(package_installer, "_run", fake)
    monkeypatch.setattr(package_installer, "_registered_channels", set())

    result = package_installer.reinstall_from_channel(
        "my-plugin", "https://c", cwd=tmp_path, version="2.0"
    )

    assert ["remove", "my-plugin"] in fake.calls
    assert ["add", "my-plugin==2.0"] in fake.calls
    assert result.diff.changed == {
        "my-plugin": ("1.0", "2.0"),
        "scipy": ("1.10", "1.11"),
    }


def test_reinstall_failure_rolls_back_and_rematerializes(tmp_path, monkeypatch):
    """A failed add must restore pyproject/lock AND re-run `pixi install`, so
    the env is not left at the post-remove trough."""
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    calls = []

    def fake_run(args, cwd=None):
        calls.append(list(args))
        if args[:1] == ["add"]:
            raise package_installer.InstallError("boom")
        if args[:1] == ["list"]:
            return SimpleNamespace(stdout=json.dumps([_rec("my-plugin", "1.0")]))
        return None

    monkeypatch.setattr(package_installer, "_run", fake_run)
    monkeypatch.setattr(package_installer, "_registered_channels", set())

    with pytest.raises(package_installer.InstallError):
        package_installer.reinstall_from_channel("my-plugin", "https://c", cwd=tmp_path)

    assert (tmp_path / "pyproject.toml").read_text(encoding="utf-8") == "orig"
    assert ["install"] in calls


# --- external plugins an environment update re-adds ---

LAUNCHER_MANIFEST = """
[tool.pixi.dependencies]
numpy = ">=2,<3"
heater-microdrop-plugin = ">=1.10.1,<2"
magnet-microdrop-plugin = "==1.2.0"
gamepad-microdrop-plugin = { version = "==0.3.1" }

[tool.pixi.feature.prod-plugins.dependencies]
fluorescence-microdrop-plugin = ">=3.0.0,<4"

[tool.pixi.environments]
prod = { features = ["prod-plugins"], solve-group = "default" }
test = { features = [], solve-group = "default" }
"""


def _installed_plugins(monkeypatch, *names):
    monkeypatch.setattr(
        package_installer,
        "installed_plugin_dists",
        lambda: {name: "1.0" for name in names},
    )


def test_installed_external_plugins_reads_the_top_level_dependencies(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST)
    # Dist names may use underscores; fluorescence is only a feature
    # dependency the launcher ships, so it is not external.
    _installed_plugins(
        monkeypatch,
        "heater_microdrop_plugin",
        "magnet-microdrop-plugin",
        "gamepad-microdrop-plugin",
        "fluorescence-microdrop-plugin",
    )

    plugins = package_installer.installed_external_plugins(tmp_path)

    assert [(p.name, p.version, p.channel) for p in plugins] == [
        ("heater-microdrop-plugin", "", PLUGIN_CHANNEL_URL),
        ("magnet-microdrop-plugin", "1.2.0", PLUGIN_CHANNEL_URL),
        ("gamepad-microdrop-plugin", "0.3.1", PLUGIN_CHANNEL_URL),
    ]


def test_installed_external_plugins_skips_uninstalled_declarations(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST)
    _installed_plugins(monkeypatch)

    assert package_installer.installed_external_plugins(tmp_path) == []


def test_installed_external_plugins_unreadable_manifest_raises(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("[tool.pixi.dependencies")
    _installed_plugins(monkeypatch, "heater-microdrop-plugin")

    with pytest.raises(package_installer.InstallError, match="pixi manifest"):
        package_installer.installed_external_plugins(tmp_path)

    provider = package_installer.ExternalPluginsProvider()

    with pytest.raises(EnvironmentUpdateError, match="Could not tell"):
        provider.installed_external_plugins(tmp_path)


def test_reinstall_arguments_match_an_install_from_the_channel(monkeypatch):
    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(args)
    )
    monkeypatch.setattr(package_installer, "_registered_channels", set())
    monkeypatch.setattr(package_installer, "_try_snapshot", lambda cwd: None)
    monkeypatch.setattr(package_installer, "_snapshot", lambda cwd: {})

    package_installer.install_from_channel("magnet-microdrop-plugin", version="1.2.0")
    plugin = ExternalPlugin(
        name="magnet-microdrop-plugin", version="1.2.0", channel=PLUGIN_CHANNEL_URL
    )
    provider = package_installer.ExternalPluginsProvider()

    assert (
        provider.reinstall_arguments(plugin)
        == calls[:2]
        == [
            ["workspace", "channel", "add", PLUGIN_CHANNEL_URL],
            ["add", "magnet-microdrop-plugin==1.2.0"],
        ]
    )
    assert provider.reinstall_arguments(
        ExternalPlugin(name="heater-microdrop-plugin", channel=PLUGIN_CHANNEL_URL)
    )[1] == ["add", "heater-microdrop-plugin"]


# --- feature-declared plugins ---


def test_declaring_feature_returns_feature_in_running_environment(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "prod")

    dashed = package_installer.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )
    underscored = package_installer.declaring_feature(
        "fluorescence_microdrop_plugin", tmp_path
    )
    undeclared = package_installer.declaring_feature("undeclared-plugin", tmp_path)

    assert dashed == "prod-plugins"
    assert underscored == "prod-plugins"
    assert undeclared is None


def test_declaring_feature_ignores_feature_not_in_running_environment(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "test")

    result = package_installer.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


def test_declaring_feature_returns_none_when_environment_is_none(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: None)

    result = package_installer.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


def test_declaring_feature_returns_none_when_environment_not_in_manifest(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "unknown")

    result = package_installer.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


@pytest.mark.parametrize(
    "env_entry",
    [
        'prod = ["first", "second"]',
        'prod = { features = ["first", "second"], solve-group = "default" }',
    ],
)
def test_declaring_feature_reads_list_and_table_environment_entries(
    tmp_path, monkeypatch, env_entry
):
    manifest = f"""
[tool.pixi.feature.first.dependencies]
shared-plugin = ">=1.0"

[tool.pixi.feature.second.dependencies]
shared-plugin = ">=1.0"
second-only-plugin = ">=1.0"

[tool.pixi.environments]
{env_entry}
"""
    (tmp_path / "pyproject.toml").write_text(manifest, encoding="utf-8")
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "prod")

    shared = package_installer.declaring_feature("shared-plugin", tmp_path)
    second_only = package_installer.declaring_feature("second-only-plugin", tmp_path)

    assert shared == "first"
    assert second_only == "second"


def test_declaring_feature_prefers_top_level_over_feature(tmp_path, monkeypatch):
    manifest = """
[tool.pixi.dependencies]
heater-microdrop-plugin = ">=1.0"

[tool.pixi.feature.prod-plugins.dependencies]
heater-microdrop-plugin = ">=1.0"

[tool.pixi.environments]
prod = ["prod-plugins"]
"""
    (tmp_path / "pyproject.toml").write_text(manifest, encoding="utf-8")
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "prod")

    dashed = package_installer.declaring_feature("heater-microdrop-plugin", tmp_path)
    underscored = package_installer.declaring_feature(
        "heater_microdrop_plugin", tmp_path
    )

    assert dashed is None
    assert underscored is None


def test_declaring_feature_unreadable_manifest_returns_none(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        "[tool.pixi.dependencies", encoding="utf-8"
    )
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "prod")

    result = package_installer.declaring_feature(
        "fluorescence-microdrop-plugin", tmp_path
    )

    assert result is None


def test_declaring_feature_reads_pixi_toml(tmp_path, monkeypatch):
    (tmp_path / "pixi.toml").write_text(
        """
[dependencies]
numpy = ">=2,<3"

[feature.plugins.dependencies]
magnet-microdrop-plugin = ">=1.2.0,<2"

[environments]
default = ["plugins"]
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "default")

    top_level = package_installer.declaring_feature("numpy", tmp_path)
    featured = package_installer.declaring_feature("magnet_microdrop_plugin", tmp_path)

    assert top_level is None
    assert featured == "plugins"


# --- removable plugin dependencies and keeping them on uninstall ---


def _write_conda_meta(prefix, name, version, depends=(), build="py_0"):
    meta_dir = prefix / "conda-meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "name": name,
        "version": version,
        "build": build,
        "depends": list(depends),
    }
    (meta_dir / f"{name}-{version}-{build}.json").write_text(
        json.dumps(record), encoding="utf-8"
    )


def test_removable_plugin_dependencies_direct_and_non_plugin(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pixi.dependencies]
lights-and-heater = ">=1.0"
""",
        encoding="utf-8",
    )
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=[
            "heater-microdrop-plugin >=1.10.0,<2",
            "fluorescence-microdrop-plugin >=3.0.0",
            "numpy >=2.0",
        ],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    _write_conda_meta(tmp_path, "fluorescence-microdrop-plugin", "3.0.2")
    _write_conda_meta(tmp_path, "numpy", "2.1.0")
    _installed_plugins(
        monkeypatch,
        "lights_and_heater",
        "heater_microdrop_plugin",
        "fluorescence-microdrop-plugin",
    )
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: None)

    result = package_installer.removable_plugin_dependencies(
        "lights_and_heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {
        "fluorescence-microdrop-plugin": "3.0.2",
        "heater-microdrop-plugin": "1.10.1",
    }


def test_removable_plugin_dependencies_transitive(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pixi.dependencies]
top-plugin = ">=1.0"
""",
        encoding="utf-8",
    )
    _write_conda_meta(tmp_path, "top-plugin", "1.0.0", depends=["mid-plugin >=1.0"])
    _write_conda_meta(tmp_path, "mid-plugin", "2.0.0", depends=["leaf-plugin >=0.5"])
    _write_conda_meta(tmp_path, "leaf-plugin", "0.5.1")
    _installed_plugins(monkeypatch, "top-plugin", "mid-plugin", "leaf-plugin")
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: None)

    result = package_installer.removable_plugin_dependencies(
        "top-plugin", prefix=tmp_path, workspace=tmp_path
    )

    assert list(result.items()) == [
        ("mid-plugin", "2.0.0"),
        ("leaf-plugin", "0.5.1"),
    ]


def test_removable_plugin_dependencies_excludes_top_level_declared(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=[
            "heater-microdrop-plugin >=1.10.0",
            "other-dep-plugin >=0.1.0",
        ],
    )
    _write_conda_meta(tmp_path, "heater-microdrop-plugin", "1.10.1")
    _write_conda_meta(tmp_path, "other-dep-plugin", "0.2.0")
    _installed_plugins(
        monkeypatch,
        "lights-and-heater",
        "heater-microdrop-plugin",
        "other-dep-plugin",
    )
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "test")

    result = package_installer.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"other-dep-plugin": "0.2.0"}


def test_removable_plugin_dependencies_excludes_running_env_feature(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    _write_conda_meta(
        tmp_path,
        "lights-and-heater",
        "1.0.0",
        depends=[
            "fluorescence-microdrop-plugin >=3.0.0",
            "other-dep-plugin >=0.1.0",
        ],
    )
    _write_conda_meta(tmp_path, "fluorescence-microdrop-plugin", "3.0.2")
    _write_conda_meta(tmp_path, "other-dep-plugin", "0.2.0")
    _installed_plugins(
        monkeypatch,
        "lights-and-heater",
        "fluorescence-microdrop-plugin",
        "other-dep-plugin",
    )
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: "prod")

    result = package_installer.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"other-dep-plugin": "0.2.0"}


def test_removable_plugin_dependencies_excludes_shared_dependency(
    tmp_path, monkeypatch
):
    (tmp_path / "pyproject.toml").write_text(
        """
[tool.pixi.dependencies]
plugin-a = ">=1.0"
plugin-b = ">=1.0"
""",
        encoding="utf-8",
    )
    _write_conda_meta(
        tmp_path,
        "plugin-a",
        "1.0.0",
        depends=["shared-plugin >=1.0", "only-a-plugin >=1.0"],
    )
    _write_conda_meta(tmp_path, "plugin-b", "1.0.0", depends=["shared-plugin >=1.0"])
    _write_conda_meta(tmp_path, "shared-plugin", "1.2.0")
    _write_conda_meta(tmp_path, "only-a-plugin", "0.4.0")
    _installed_plugins(
        monkeypatch,
        "plugin-a",
        "plugin-b",
        "shared-plugin",
        "only-a-plugin",
    )
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: None)

    result = package_installer.removable_plugin_dependencies(
        "plugin-a", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {"only-a-plugin": "0.4.0"}


def test_removable_plugin_dependencies_missing_conda_meta_returns_empty(
    tmp_path, monkeypatch
):
    _installed_plugins(monkeypatch, "lights-and-heater", "heater-microdrop-plugin")

    result = package_installer.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {}


def test_removable_plugin_dependencies_unreadable_meta_returns_empty(
    tmp_path, monkeypatch
):
    meta_dir = tmp_path / "conda-meta"
    meta_dir.mkdir()
    (meta_dir / "lights-and-heater-1.0.0-py_0.json").write_text(
        "{not json", encoding="utf-8"
    )
    _installed_plugins(monkeypatch, "lights-and-heater")

    result = package_installer.removable_plugin_dependencies(
        "lights-and-heater", prefix=tmp_path, workspace=tmp_path
    )

    assert result == {}


def test_uninstall_with_keep_adds_pinned_before_remove(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    (tmp_path / "pixi.lock").write_text("lock", encoding="utf-8")
    fake = _FakeRun(
        [
            _rec("lights-and-heater", "1.0.0"),
            _rec("heater-microdrop-plugin", "1.10.1"),
            _rec("fluorescence-microdrop-plugin", "3.0.2"),
        ],
        [
            _rec("heater-microdrop-plugin", "1.10.1"),
            _rec("fluorescence-microdrop-plugin", "3.0.2"),
        ],
    )
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: None)
    monkeypatch.setattr(package_installer, "_registered_channels", set())
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.uninstall_package(
        "lights-and-heater",
        cwd=tmp_path,
        keep={
            "heater-microdrop-plugin": "1.10.1",
            "fluorescence-microdrop-plugin": "3.0.2",
        },
    )

    channel_idx = fake.calls.index(["workspace", "channel", "add", PLUGIN_CHANNEL_URL])
    heater_idx = fake.calls.index(["add", "heater-microdrop-plugin==1.10.1"])
    fluor_idx = fake.calls.index(["add", "fluorescence-microdrop-plugin==3.0.2"])
    remove_idx = fake.calls.index(["remove", "lights-and-heater"])
    install_idx = fake.calls.index(["install"])

    assert channel_idx < heater_idx < fluor_idx < remove_idx < install_idx
    assert result.requires_relaunch is False
    assert result.diff.removed == {"lights-and-heater": "1.0.0"}


def test_uninstall_with_keep_failure_restores_manifest(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig-manifest", encoding="utf-8")
    (tmp_path / "pixi.lock").write_text("orig-lock", encoding="utf-8")

    def fake_run(args, cwd=None):
        if args[:1] == ["add"]:
            (tmp_path / "pyproject.toml").write_text("mutated", encoding="utf-8")
            (tmp_path / "pixi.lock").write_text("mutated-lock", encoding="utf-8")

            return None

        if args[:1] == ["remove"]:
            raise package_installer.InstallError("remove boom")

        if args[:1] == ["list"]:
            return SimpleNamespace(
                stdout=json.dumps([_rec("lights-and-heater", "1.0.0")])
            )

        return None

    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: None)
    monkeypatch.setattr(package_installer, "_registered_channels", set())
    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(package_installer.InstallError):
        package_installer.uninstall_package(
            "lights-and-heater",
            cwd=tmp_path,
            keep={"heater-microdrop-plugin": "1.10.1"},
        )

    assert (tmp_path / "pyproject.toml").read_text(encoding="utf-8") == "orig-manifest"
    assert (tmp_path / "pixi.lock").read_text(encoding="utf-8") == "orig-lock"


def test_uninstall_without_keep_issues_same_commands_as_before(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(LAUNCHER_MANIFEST, encoding="utf-8")
    fake = _FakeRun([_rec("my-plugin", "1.0.0")], [])
    monkeypatch.setattr(package_installer, "pixi_environment_name", lambda: None)
    monkeypatch.setattr(package_installer, "_registered_channels", set())
    monkeypatch.setattr(package_installer, "_run", fake)

    package_installer.uninstall_package("my-plugin", cwd=tmp_path)

    assert fake.calls == [
        ["list", "--json"],
        ["remove", "my-plugin"],
        ["install"],
        ["list", "--json"],
    ]
