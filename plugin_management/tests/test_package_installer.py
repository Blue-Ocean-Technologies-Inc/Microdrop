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
import os
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import channels, env_snapshot, package_installer, paths
from plugin_management.consts import PLUGIN_CHANNEL_URL
from plugin_management.errors import (
    ChannelAccessError,
    ChannelNotFoundError,
    InstallError,
)

LAB = "https://prefix.dev/lab"


@pytest.fixture(autouse=True)
def _isolate_channel_preferences(tmp_path, monkeypatch):
    """Keep channel preferences in ``tmp_path`` so tests never touch app data."""
    monkeypatch.setattr(
        paths, "plugin_channels_file", lambda: tmp_path / "plugin_channels.ini"
    )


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
    with pytest.raises(InstallError):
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


def test_search_channel_raises_access_error_with_status(monkeypatch):
    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(
        package_installer, "known_channel_urls", lambda: [PLUGIN_CHANNEL_URL, LAB]
    )
    monkeypatch.setattr(
        package_installer.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="HTTP status client error (403 Forbidden) for url "
            "(https://prefix.dev/lab/noarch/repodata.json)",
        ),
    )

    with pytest.raises(ChannelAccessError) as excinfo:
        package_installer.search_channel("https://prefix.dev/lab")

    message = str(excinfo.value)

    assert excinfo.value.status == 403
    assert (
        message == "prefix.dev refused the saved sign-in for the lab channel. "
        "Open Tools > Manage Plugins > Browse Plugins…, "
        "choose the lab tab and sign in, "
        "then try again."
    )
    assert "HTTP status client error" not in message


def test_run_maps_access_failure_for_install_and_uninstall(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pixi.dependencies]\np = "*"\n', encoding="utf-8"
    )
    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(
        package_installer, "known_channel_urls", lambda: [PLUGIN_CHANNEL_URL, LAB]
    )

    def fake_subprocess(argv, **kwargs):
        if argv[1:2] == ["list"]:
            return SimpleNamespace(returncode=0, stdout="[]", stderr="")

        return SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="HTTP status client error (401 Unauthorized) for url "
            "(https://prefix.dev/lab/noarch/repodata.json)",
        )

    monkeypatch.setattr(package_installer.subprocess, "run", fake_subprocess)

    for action in (
        lambda: package_installer.install_from_channel("p", LAB, cwd=tmp_path),
        lambda: package_installer.upgrade_package("p", LAB, cwd=tmp_path),
        lambda: package_installer.reinstall_from_channel("p", LAB, cwd=tmp_path),
        lambda: package_installer.uninstall_package("p", cwd=tmp_path),
    ):
        with pytest.raises(ChannelAccessError) as excinfo:
            action()

        message = str(excinfo.value)

        assert excinfo.value.status == 401
        assert "prefix.dev refused the saved sign-in for the lab channel." in message
        assert "Tools > Manage Plugins > Browse Plugins…, choose the lab tab" in message
        assert "HTTP status client error" not in message


def test_run_keeps_install_error_for_non_private_host_401_403(tmp_path, monkeypatch):
    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(
        package_installer, "known_channel_urls", lambda: [PLUGIN_CHANNEL_URL, LAB]
    )

    for url in (
        "https://conda.anaconda.org/conda-forge/win-64/repodata.json",
        f"{PLUGIN_CHANNEL_URL}/noarch/repodata.json",
    ):
        monkeypatch.setattr(
            package_installer.subprocess,
            "run",
            lambda *a, url=url, **k: SimpleNamespace(
                returncode=1,
                stdout="",
                stderr=f"HTTP status client error (403 Forbidden) for url ({url})",
            ),
        )

        with pytest.raises(InstallError) as excinfo:
            package_installer._run(["install"], cwd=tmp_path)

        assert not isinstance(excinfo.value, ChannelAccessError)
        assert str(excinfo.value).startswith("pixi install failed (HTTP 403): ")
        assert "403 Forbidden" in str(excinfo.value)
        assert "Manage Plugins" not in str(excinfo.value)


def test_run_install_failure_carries_redacted_solver_output(tmp_path, monkeypatch):
    auth_file = tmp_path / "secret_auth_dir" / "auth.json"
    auth_file.parent.mkdir()
    auth_file.write_text(
        json.dumps({"prefix.dev": {"BearerToken": "tok_top_secret"}}),
        encoding="utf-8",
    )
    stderr = (
        "Cannot solve the request because of: foo >=2 cannot be installed "
        "(Authorization: Bearer tok_top_secret, https://u:p@prefix.dev/lab)"
    )

    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(
        package_installer.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr=stderr),
    )

    with pytest.raises(InstallError) as excinfo:
        package_installer._run(
            ["install"], cwd=tmp_path, env={"RATTLER_AUTH_FILE": str(auth_file)}
        )

    message = str(excinfo.value)

    assert message.startswith("pixi install failed (exit 1): ")
    assert "foo >=2 cannot be installed" in message
    assert "tok_top_secret" not in message
    assert "u:p@" not in message


def test_run_access_error_names_the_refusing_private_channel(tmp_path, monkeypatch):
    research = "https://prefix.dev/vigne-hub/Research"
    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(
        package_installer,
        "known_channel_urls",
        lambda: [PLUGIN_CHANNEL_URL, LAB, research],
    )
    monkeypatch.setattr(
        package_installer.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="HTTP status client error (401 Unauthorized) for url "
            f"({research}/noarch/repodata.json)",
        ),
    )

    with pytest.raises(ChannelAccessError) as excinfo:
        package_installer._run(["install"], cwd=tmp_path)

    assert (
        str(excinfo.value)
        == "prefix.dev refused the saved sign-in for the Research channel. "
        "Open Tools > Manage Plugins > Browse Plugins…, "
        "choose the Research tab and sign in, "
        "then try again."
    )


def test_404_is_not_found_only_in_search_channel(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(
        package_installer.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(
            returncode=1,
            stdout="",
            stderr="HTTP status client error (404 Not Found) for url "
            "(https://prefix.dev/lab/noarch/repodata.json)",
        ),
    )

    with pytest.raises(ChannelNotFoundError) as excinfo:
        package_installer.search_channel(LAB)

    message = str(excinfo.value)

    assert not isinstance(excinfo.value, ChannelAccessError)
    assert message.startswith(f"No channel found at {LAB}.")
    assert "https://prefix.dev/<owner>/<channel>" in message
    assert "sign in" not in message.lower()

    with pytest.raises(InstallError) as excinfo:
        package_installer.install_from_channel("p", LAB, cwd=tmp_path)

    assert not isinstance(excinfo.value, ChannelAccessError)
    assert not isinstance(excinfo.value, ChannelNotFoundError)


def test_search_channel_other_failures_stay_install_errors(monkeypatch):
    def offline(*args, **kwargs):
        raise InstallError("dns error")

    monkeypatch.setattr(package_installer, "_run", offline)

    with pytest.raises(InstallError) as excinfo:
        package_installer.search_channel("https://prefix.dev/lab")

    assert not isinstance(excinfo.value, ChannelAccessError)


def test_added_channel_uses_its_own_cache(tmp_path, monkeypatch):
    public = tmp_path / "plugin_index.json"
    public.write_text(json.dumps([{"name": "public"}]), encoding="utf-8")
    monkeypatch.setattr(paths, "plugin_index_file", lambda: public)

    class _Proc:
        stdout = SAMPLE_STDOUT

    monkeypatch.setattr(package_installer, "_run", lambda *a, **k: _Proc())

    package_installer.search_channel("https://prefix.dev/lab")

    assert package_installer.read_cached_index() == [{"name": "public"}]
    lab = package_installer.read_cached_index("https://prefix.dev/lab")
    assert lab[0]["name"] == "scipy_analysis"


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


def test_ensure_channel_registered_passes_url(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(
        package_installer,
        "_run",
        lambda args, cwd=None: calls.append((list(args), cwd)),
    )
    package_installer._ensure_channel_registered(
        "https://prefix.dev/microdrop-plugins", cwd=tmp_path
    )
    assert calls[0][0] == [
        "workspace",
        "channel",
        "add",
        "https://prefix.dev/microdrop-plugins",
    ]


def test_ensure_channel_registered_reads_manifest(tmp_path, monkeypatch):
    """Skip `workspace channel add` when the normalised URL is already in the
    manifest; run it when absent (including after a manifest reset) or when
    the manifest is unreadable."""
    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(list(args))
    )

    manifest = tmp_path / "pyproject.toml"
    manifest.write_text(
        '[tool.pixi.workspace]\nchannels = ["conda-forge", "https://prefix.dev/lab/"]\n',
        encoding="utf-8",
    )
    package_installer._ensure_channel_registered(LAB, cwd=tmp_path)
    assert calls == []

    # After an environment update resets the manifest, the channel is added again.
    manifest.write_text(
        '[tool.pixi.workspace]\nchannels = ["conda-forge"]\n', encoding="utf-8"
    )
    package_installer._ensure_channel_registered(LAB, cwd=tmp_path)
    assert calls == [["workspace", "channel", "add", LAB]]

    # An unreadable manifest falls back to running the add.
    manifest.write_text("[broken toml", encoding="utf-8")
    package_installer._ensure_channel_registered(LAB, cwd=tmp_path)
    assert len(calls) == 2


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
            raise InstallError("boom")

    monkeypatch.setattr(package_installer, "_run", fake_run)
    with pytest.raises(InstallError):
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


def _rec(name, version, build="b0", channel=None, subdir="noarch"):
    rec = {"name": name, "version": version, "build": build, "subdir": subdir}

    if channel is not None:
        rec["channel"] = channel

    return rec


def _write_conda_meta(cwd, records):
    """Replace ``cwd/.pixi/envs/default/conda-meta`` with JSON files for
    ``records`` and ensure ``site-packages`` exists for snapshotting."""
    prefix = cwd / ".pixi" / "envs" / "default"
    meta_dir = prefix / "conda-meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    site_rel = (
        ("Lib", "site-packages")
        if os.name == "nt"
        else ("lib", "python3.12", "site-packages")
    )
    prefix.joinpath(*site_rel).mkdir(parents=True, exist_ok=True)

    for existing in meta_dir.glob("*.json"):
        existing.unlink()

    for rec in records:
        filename = f"{rec['name']}-{rec['version']}-{rec['build']}.json"
        (meta_dir / filename).write_text(json.dumps(rec), encoding="utf-8")


class _FakeRun:
    """Stands in for package_installer._run.

    When ``after_install`` is given, rewrites ``cwd``'s conda-meta when
    `pixi install` runs, simulating the environment changing on disk."""

    def __init__(self, after_install=None):
        self.after_install = after_install
        self.calls = []

    def __call__(self, args, cwd=None):
        self.calls.append(list(args))

        if args[:1] == ["install"] and self.after_install is not None and cwd:
            _write_conda_meta(cwd, self.after_install)

        return None


def test_install_pure_addition_does_not_require_relaunch(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    _write_conda_meta(tmp_path, [_rec("numpy", "2.1.0")])
    fake = _FakeRun(after_install=[_rec("numpy", "2.1.0"), _rec("my-plugin", "1.0.0")])
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.install_from_channel(
        "my-plugin", "https://c", cwd=tmp_path
    )

    assert result.requires_relaunch is False
    assert result.diff.added == {"my-plugin": "1.0.0"}


def test_install_that_bumps_a_dep_requires_relaunch(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    _write_conda_meta(tmp_path, [_rec("numpy", "2.1.0")])
    fake = _FakeRun(after_install=[_rec("numpy", "2.2.0"), _rec("my-plugin", "1.0.0")])
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.install_from_channel(
        "my-plugin", "https://c", cwd=tmp_path
    )

    assert result.requires_relaunch is True
    assert result.diff.changed == {"numpy": ("2.1.0", "2.2.0")}


def test_install_snapshot_failure_still_installs_and_asks_relaunch(
    tmp_path, monkeypatch
):
    """A missing conda-meta dir must never break the install — it degrades to
    the relaunch prompt."""
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    monkeypatch.setattr(package_installer, "_run", lambda args, cwd=None: None)

    result = package_installer.install_from_channel(
        "my-plugin", "https://c", cwd=tmp_path
    )

    assert result.name == "my-plugin"
    assert result.diff is None
    assert result.requires_relaunch is True


def test_uninstall_pure_removal_does_not_require_relaunch(tmp_path, monkeypatch):
    _write_conda_meta(tmp_path, [_rec("numpy", "2.1.0"), _rec("my-plugin", "1.0.0")])
    fake = _FakeRun(after_install=[_rec("numpy", "2.1.0")])
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.uninstall_package("my-plugin", cwd=tmp_path)

    assert result.requires_relaunch is False
    assert result.diff.removed == {"my-plugin": "1.0.0"}


def test_uninstall_failure_raises(tmp_path, monkeypatch):
    """A failed `pixi remove` must RAISE, not be swallowed — swallowing made
    it indistinguishable from success-needing-relaunch, so the UI reported
    'Uninstalled X.' for a package still on disk. The controllers' on_error
    path turns the raise into an error dialog."""
    _write_conda_meta(tmp_path, [_rec("numpy", "2.1.0")])

    def fake_run(args, cwd=None):
        if args[:1] == ["remove"]:
            raise InstallError("boom")

        return None

    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(InstallError):
        package_installer.uninstall_package("my-plugin", cwd=tmp_path)


DECLARED_PLUGIN_MANIFEST = """
[tool.pixi.dependencies]
my-plugin = "==1.0"
"""


def test_reinstall_diffs_across_the_whole_cycle(tmp_path, monkeypatch):
    """The diff must span pre-remove -> post-add: a plugin-only dep that left
    and came back at a DIFFERENT version is a change (its old build may still
    be imported), never a harmless addition against the post-remove trough."""
    (tmp_path / "pyproject.toml").write_text(DECLARED_PLUGIN_MANIFEST, encoding="utf-8")
    _write_conda_meta(tmp_path, [_rec("my-plugin", "1.0"), _rec("scipy", "1.10")])
    fake = _FakeRun(after_install=[_rec("my-plugin", "2.0"), _rec("scipy", "1.11")])
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.reinstall_from_channel(
        "my-plugin", "https://c", cwd=tmp_path, version="2.0"
    )

    assert ["remove", "my-plugin"] in fake.calls
    assert ["add", "https://c::my-plugin==2.0"] in fake.calls
    assert result.diff.changed == {
        "my-plugin": ("1.0", "2.0"),
        "scipy": ("1.10", "1.11"),
    }


def test_reinstall_failure_rolls_back_and_rematerializes(tmp_path, monkeypatch):
    """A failed add must restore pyproject/lock AND re-run `pixi install`, so
    the env is not left at the post-remove trough."""
    (tmp_path / "pyproject.toml").write_text(DECLARED_PLUGIN_MANIFEST, encoding="utf-8")
    _write_conda_meta(tmp_path, [_rec("my-plugin", "1.0")])
    calls = []

    def fake_run(args, cwd=None):
        calls.append(list(args))

        if args[:1] == ["add"]:
            raise InstallError("boom")

        return None

    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(InstallError):
        package_installer.reinstall_from_channel("my-plugin", "https://c", cwd=tmp_path)

    assert (tmp_path / "pyproject.toml").read_text(
        encoding="utf-8"
    ) == DECLARED_PLUGIN_MANIFEST
    assert ["install"] in calls


def test_retry_after_a_rolled_back_install_adds_the_channel_again(
    tmp_path, monkeypatch
):
    """The rollback restores a manifest that may not list the channel, so
    the memo must not skip `pixi workspace channel add` on the retry."""
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    calls = []
    failures = [InstallError("solve failed")]

    def fake_run(args, cwd=None):
        calls.append(list(args))

        if args[:1] == ["add"] and failures:
            raise failures.pop()

    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(InstallError):
        package_installer.install_from_channel("lab-plugin", LAB, cwd=tmp_path)

    package_installer.install_from_channel("lab-plugin", LAB, cwd=tmp_path)

    assert calls.count(["workspace", "channel", "add", LAB]) == 2


DEPENDENCY_PLUGIN_MANIFEST = """
[tool.pixi.dependencies]
lights-heater-board-microdrop-plugin = "==1.0.0"

[tool.pixi.feature.prod-plugins.dependencies]
fluorescence-microdrop-plugin = ">=3.0.0,<4"
"""


@pytest.mark.parametrize(
    "name", ["heater-microdrop-plugin", "fluorescence-microdrop-plugin"]
)
def test_upgrade_of_undeclared_plugin_updates_in_place(tmp_path, monkeypatch, name):
    """A plugin pulled in by another plugin, or declared only under a launcher
    feature, is refused by `pixi remove`; an upgrade must `pixi update` it
    and leave the manifest's dependencies alone."""
    (tmp_path / "pyproject.toml").write_text(
        DEPENDENCY_PLUGIN_MANIFEST, encoding="utf-8"
    )
    _write_conda_meta(tmp_path, [_rec(name, "1.13.0")])
    fake = _FakeRun(after_install=[_rec(name, "1.13.1")])
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.upgrade_package(name, "https://c", cwd=tmp_path)

    assert not any(call[:1] in (["remove"], ["add"]) for call in fake.calls)
    assert ["workspace", "channel", "add", "https://c"] in fake.calls
    assert ["update", name] in fake.calls
    assert result.diff.changed == {name: ("1.13.0", "1.13.1")}


def test_version_pick_of_undeclared_plugin_adds_without_remove(tmp_path, monkeypatch):
    """Choosing a version of a dependency plugin pins it with `pixi add`,
    skipping the `pixi remove` the manifest would refuse."""
    (tmp_path / "pyproject.toml").write_text(
        DEPENDENCY_PLUGIN_MANIFEST, encoding="utf-8"
    )
    _write_conda_meta(tmp_path, [_rec("heater-microdrop-plugin", "1.13.0")])
    fake = _FakeRun(after_install=[_rec("heater-microdrop-plugin", "1.13.1")])
    monkeypatch.setattr(package_installer, "_run", fake)

    package_installer.reinstall_from_channel(
        "heater-microdrop-plugin", "https://c", cwd=tmp_path, version="1.13.1"
    )

    assert ["remove", "heater-microdrop-plugin"] not in fake.calls
    assert not any(call[:1] == ["update"] for call in fake.calls)
    assert ["add", "https://c::heater-microdrop-plugin==1.13.1"] in fake.calls


def test_noop_upgrade_of_undeclared_plugin_raises_and_restores(tmp_path, monkeypatch):
    """A `pixi update` that leaves the package at the same version raises
    InstallError and restores the manifest and lock."""
    (tmp_path / "pyproject.toml").write_text(
        DEPENDENCY_PLUGIN_MANIFEST, encoding="utf-8"
    )
    (tmp_path / "pixi.lock").write_text("orig-lock", encoding="utf-8")
    _write_conda_meta(tmp_path, [_rec("heater-microdrop-plugin", "1.13.0")])
    calls = []

    def fake_run(args, cwd=None):
        calls.append(list(args))

        if args[:1] == ["update"]:
            (tmp_path / "pyproject.toml").write_text("mutated", encoding="utf-8")
            (tmp_path / "pixi.lock").write_text("mutated-lock", encoding="utf-8")

        return None

    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(InstallError, match="1.13.0"):
        package_installer.upgrade_package(
            "heater-microdrop-plugin", "https://c", cwd=tmp_path
        )

    assert (tmp_path / "pyproject.toml").read_text(
        encoding="utf-8"
    ) == DEPENDENCY_PLUGIN_MANIFEST
    assert (tmp_path / "pixi.lock").read_text(encoding="utf-8") == "orig-lock"
    assert calls[-1] == ["install"]


def test_failing_update_of_undeclared_plugin_rolls_back_and_rematerializes(
    tmp_path, monkeypatch
):
    """A failed `pixi update` restores pyproject/lock and re-runs `pixi install`."""
    (tmp_path / "pyproject.toml").write_text(
        DEPENDENCY_PLUGIN_MANIFEST, encoding="utf-8"
    )
    (tmp_path / "pixi.lock").write_text("orig-lock", encoding="utf-8")
    _write_conda_meta(tmp_path, [_rec("heater-microdrop-plugin", "1.13.0")])
    calls = []

    def fake_run(args, cwd=None):
        calls.append(list(args))

        if args[:1] == ["update"]:
            (tmp_path / "pyproject.toml").write_text("mutated", encoding="utf-8")
            (tmp_path / "pixi.lock").write_text("mutated-lock", encoding="utf-8")
            raise InstallError("update boom")

        return None

    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(InstallError, match="update boom"):
        package_installer.upgrade_package(
            "heater-microdrop-plugin", "https://c", cwd=tmp_path
        )

    assert (tmp_path / "pyproject.toml").read_text(
        encoding="utf-8"
    ) == DEPENDENCY_PLUGIN_MANIFEST
    assert (tmp_path / "pixi.lock").read_text(encoding="utf-8") == "orig-lock"
    assert calls[-1] == ["install"]


# --- keeping dependencies on uninstall ---


def test_uninstall_with_keep_adds_lower_bound_before_remove(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(DECLARED_PLUGIN_MANIFEST, encoding="utf-8")
    (tmp_path / "pixi.lock").write_text("lock", encoding="utf-8")
    kept = [
        _rec("heater-microdrop-plugin", "1.10.1"),
        _rec("unversioned-plugin", "0.1.0"),
    ]
    before = [_rec("lights-and-heater", "1.0.0"), *kept]
    _write_conda_meta(tmp_path, before)
    fake = _FakeRun(after_install=kept)
    monkeypatch.setattr(package_installer, "_run", fake)

    result = package_installer.uninstall_package(
        "lights-and-heater",
        cwd=tmp_path,
        keep={"heater-microdrop-plugin": "1.10.1", "unversioned-plugin": ""},
    )

    assert fake.calls == [
        ["workspace", "channel", "add", PLUGIN_CHANNEL_URL],
        ["add", "heater-microdrop-plugin>=1.10.1"],
        ["workspace", "channel", "add", PLUGIN_CHANNEL_URL],
        ["add", "unversioned-plugin"],
        ["remove", "lights-and-heater"],
        ["install"],
    ]
    assert result.requires_relaunch is False
    assert result.diff.removed == {"lights-and-heater": "1.0.0"}


def test_uninstall_with_keep_failure_restores_manifest(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig-manifest", encoding="utf-8")
    (tmp_path / "pixi.lock").write_text("orig-lock", encoding="utf-8")
    _write_conda_meta(tmp_path, [_rec("lights-and-heater", "1.0.0")])
    calls = []

    def fake_run(args, cwd=None):
        calls.append(
            (list(args), (tmp_path / "pyproject.toml").read_text(encoding="utf-8"))
        )

        if args[:1] == ["add"]:
            (tmp_path / "pyproject.toml").write_text("mutated", encoding="utf-8")
            (tmp_path / "pixi.lock").write_text("mutated-lock", encoding="utf-8")
        elif args[:1] == ["remove"]:
            raise InstallError("remove boom")

        return None

    monkeypatch.setattr(package_installer, "_run", fake_run)

    with pytest.raises(InstallError):
        package_installer.uninstall_package(
            "lights-and-heater",
            cwd=tmp_path,
            keep={"heater-microdrop-plugin": "1.10.1"},
        )

    assert (tmp_path / "pyproject.toml").read_text(encoding="utf-8") == "orig-manifest"
    assert (tmp_path / "pixi.lock").read_text(encoding="utf-8") == "orig-lock"
    assert calls[-1] == (["install"], "orig-manifest")


def test_uninstall_without_keep_issues_same_commands_as_before(tmp_path, monkeypatch):
    _write_conda_meta(tmp_path, [_rec("my-plugin", "1.0.0")])
    fake = _FakeRun(after_install=[])
    monkeypatch.setattr(package_installer, "_run", fake)

    package_installer.uninstall_package("my-plugin", cwd=tmp_path)

    assert fake.calls == [
        ["remove", "my-plugin"],
        ["install"],
    ]


# --- each installed plugin keeps its channel ---


def _source(name, channel, subdir="noarch"):
    return _rec(name, "1.0", channel=channel, subdir=subdir)


def _channels_run(tmp_path, monkeypatch, before, after=None):
    """Populate ``tmp_path``'s conda-meta with ``before`` and install a
    _FakeRun that transitions conda-meta to ``after`` on `pixi install`."""
    _write_conda_meta(tmp_path, before)
    fake = _FakeRun(after_install=after)
    monkeypatch.setattr(package_installer, "_run", fake)

    return fake


def test_installed_package_channels_reads_and_normalizes_conda_meta(tmp_path):
    _write_conda_meta(
        tmp_path,
        [
            _source("lab-plugin", LAB + "/"),
            _source("private-plugin", "https://prefix.dev/vigne-hub/private/noarch/"),
            _source(
                "numpy",
                "https://conda.anaconda.org/conda-forge/win-64",
                subdir="win-64",
            ),
            _rec("no-channel", "1.0"),
        ],
    )

    assert package_installer.installed_package_channels(tmp_path) == {
        "lab-plugin": LAB,
        "private-plugin": "https://prefix.dev/vigne-hub/private",
        "numpy": "https://conda.anaconda.org/conda-forge",
    }


def test_installed_package_channels_uses_sys_prefix_by_default(tmp_path, monkeypatch):
    meta_dir = tmp_path / "conda-meta"
    meta_dir.mkdir()
    (meta_dir / "lab-plugin-1.0-b0.json").write_text(
        json.dumps(_source("lab-plugin", LAB + "/")), encoding="utf-8"
    )
    monkeypatch.setattr(env_snapshot.sys, "prefix", str(tmp_path))

    assert package_installer.installed_package_channels() == {"lab-plugin": LAB}


def test_plugin_channel_falls_back_to_the_public_channel(tmp_path):
    # Missing conda-meta directory -> InstallError -> fallback to public.
    assert (
        package_installer.plugin_channel("lab-plugin", tmp_path) == PLUGIN_CHANNEL_URL
    )

    # Editable/pip-installed package absent from conda-meta -> fallback to public.
    _write_conda_meta(tmp_path, [_source("other-plugin", LAB)])
    assert (
        package_installer.plugin_channel("editable-plugin", tmp_path)
        == PLUGIN_CHANNEL_URL
    )


def test_upgrade_uses_the_installed_source_channel(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pixi.dependencies]\nlab-plugin = "*"\n', encoding="utf-8"
    )
    installed = [_source("lab-plugin", LAB)]
    fake = _channels_run(tmp_path, monkeypatch, installed, installed)

    package_installer.upgrade_package("lab-plugin", cwd=tmp_path)

    assert ["workspace", "channel", "add", LAB] in fake.calls
    assert ["add", f"{LAB}::lab-plugin"] in fake.calls


def test_install_from_added_channel_pins_the_channel(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text("orig", encoding="utf-8")
    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(list(args))
    )

    package_installer.install_from_channel("lab-plugin", LAB + "/", cwd=tmp_path)

    assert ["add", f"{LAB}::lab-plugin"] in calls


def test_uninstall_drops_an_orphaned_private_channel(tmp_path, monkeypatch):
    package_installer._record_channel_added_to_manifest(LAB)
    before = [_source("lab-plugin", LAB)]
    fake = _channels_run(tmp_path, monkeypatch, before, [])

    package_installer.uninstall_package("lab-plugin", cwd=tmp_path)

    assert ["workspace", "channel", "remove", LAB] in fake.calls


def test_uninstall_keeps_channel_not_added_by_microdrop(tmp_path, monkeypatch):
    before = [_source("lab-plugin", LAB)]
    fake = _channels_run(tmp_path, monkeypatch, before, [])

    package_installer.uninstall_package("lab-plugin", cwd=tmp_path)

    assert not any(
        call[:3] == ["workspace", "channel", "remove"] for call in fake.calls
    )


def test_uninstall_keeps_a_channel_still_in_use(tmp_path, monkeypatch):
    before = [_source("lab-plugin", LAB), _source("other-lab-plugin", LAB)]
    after = [_source("other-lab-plugin", LAB)]
    fake = _channels_run(tmp_path, monkeypatch, before, after)

    package_installer.uninstall_package("lab-plugin", cwd=tmp_path)

    assert not any(
        call[:3] == ["workspace", "channel", "remove"] for call in fake.calls
    )


def test_uninstall_keeps_a_channel_a_dependency_still_comes_from(tmp_path, monkeypatch):
    before = [_source("lab-plugin", LAB), _source("lab-runtime", LAB)]
    after = [_source("lab-runtime", LAB + "/")]
    fake = _channels_run(tmp_path, monkeypatch, before, after)

    package_installer.uninstall_package("lab-plugin", cwd=tmp_path)

    assert not any(
        call[:3] == ["workspace", "channel", "remove"] for call in fake.calls
    )


def test_uninstall_never_drops_the_public_channel(tmp_path, monkeypatch):
    before = [_source("heater-microdrop-plugin", PLUGIN_CHANNEL_URL)]
    fake = _channels_run(tmp_path, monkeypatch, before, [])

    package_installer.uninstall_package("heater-microdrop-plugin", cwd=tmp_path)

    assert not any(
        call[:3] == ["workspace", "channel", "remove"] for call in fake.calls
    )


def test_uninstall_channel_remove_failure_is_only_a_warning(
    tmp_path, monkeypatch, caplog
):
    package_installer._record_channel_added_to_manifest(LAB)
    before = [_source("lab-plugin", LAB)]
    fake = _channels_run(tmp_path, monkeypatch, before, [])

    def run(args, cwd=None):
        if args[:3] == ["workspace", "channel", "remove"]:
            raise InstallError("locked")

        return fake(args, cwd)

    monkeypatch.setattr(package_installer, "_run", run)

    package_installer.uninstall_package("lab-plugin", cwd=tmp_path)

    assert "could not remove the unused channel" in caplog.text


# --- known channels ---


def test_known_channel_urls_start_with_the_public_channel(monkeypatch):
    monkeypatch.setattr(
        channels,
        "plugin_channels_preferences",
        lambda: SimpleNamespace(channel_urls=[LAB, PLUGIN_CHANNEL_URL + "/"]),
    )
    monkeypatch.setattr(package_installer, "installed_plugin_dists", lambda: {})

    assert package_installer.known_channel_urls() == [PLUGIN_CHANNEL_URL, LAB]


def test_known_channel_urls_includes_installed_plugin_channels_not_deps(monkeypatch):
    monkeypatch.setattr(
        channels,
        "plugin_channels_preferences",
        lambda: SimpleNamespace(channel_urls=[]),
    )
    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"lab_plugin": "1.0.0"}
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: {
            "lab-plugin": LAB,
            "numpy": "https://conda.anaconda.org/conda-forge",
        },
    )

    assert package_installer.known_channel_urls() == [PLUGIN_CHANNEL_URL, LAB]


def test_known_channel_urls_survives_installed_channels_error(monkeypatch):
    monkeypatch.setattr(
        channels,
        "plugin_channels_preferences",
        lambda: SimpleNamespace(channel_urls=[]),
    )
    monkeypatch.setattr(
        package_installer, "installed_plugin_dists", lambda: {"lab-plugin": "1.0.0"}
    )
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: (_ for _ in ()).throw(InstallError("boom")),
    )

    assert package_installer.known_channel_urls() == [PLUGIN_CHANNEL_URL]


def test_plugin_channel_normalizes_package_name(monkeypatch):
    monkeypatch.setattr(
        package_installer,
        "installed_package_channels",
        lambda cwd=None: {"lab-plugin": LAB},
    )

    assert package_installer.plugin_channel("lab_plugin") == LAB


def test_reinstall_passes_conda_name_to_remove_and_add(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pixi.dependencies]\nlab-plugin = "*"\n', encoding="utf-8"
    )
    installed = [_source("lab-plugin", LAB)]
    fake = _channels_run(tmp_path, monkeypatch, installed, installed)

    package_installer.reinstall_from_channel(
        "lab_plugin", LAB, cwd=tmp_path, version="2.0"
    )

    assert ["remove", "lab-plugin"] in fake.calls
    assert ["add", f"{LAB}::lab-plugin==2.0"] in fake.calls

    fake_upgrade = _channels_run(tmp_path, monkeypatch, installed, installed)
    package_installer.upgrade_package("lab_plugin", cwd=tmp_path)

    assert ["remove", "lab-plugin"] in fake_upgrade.calls
    assert ["add", f"{LAB}::lab-plugin"] in fake_upgrade.calls


def test_uninstall_deletes_kept_cache_of_removed_channel(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "plugin_index_file", lambda: tmp_path / "index.json")
    monkeypatch.setattr(
        channels,
        "plugin_channels_preferences",
        lambda: SimpleNamespace(channel_urls=[], channels_added_to_manifest=[LAB]),
    )
    cache = channels.channel_index_file(LAB)
    cache.write_text('[{"name": "lab-plugin", "version": "1.0"}]', encoding="utf-8")

    before = [_source("lab-plugin", LAB)]
    _channels_run(tmp_path, monkeypatch, before, [])

    package_installer.uninstall_package("lab-plugin", cwd=tmp_path)

    assert not cache.exists()


def test_uninstall_keeps_cache_of_saved_channel(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "plugin_index_file", lambda: tmp_path / "index.json")
    monkeypatch.setattr(
        channels,
        "plugin_channels_preferences",
        lambda: SimpleNamespace(channel_urls=[LAB], channels_added_to_manifest=[LAB]),
    )
    cache = channels.channel_index_file(LAB)
    cache.write_text('[{"name": "lab-plugin", "version": "1.0"}]', encoding="utf-8")

    before = [_source("lab-plugin", LAB)]
    _channels_run(tmp_path, monkeypatch, before, [])

    package_installer.uninstall_package("lab-plugin", cwd=tmp_path)

    assert cache.exists()


def test_channel_add_arguments_append_without_prepend():
    args = package_installer.channel_add_arguments(LAB)

    assert args == ["workspace", "channel", "add", LAB]
    assert "--prepend" not in args


def test_failed_channel_removal_is_retried_when_unused(tmp_path, monkeypatch):
    other = "https://prefix.dev/other"
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.pixi.workspace]\nchannels = ["conda-forge", "{LAB}"]\n',
        encoding="utf-8",
    )
    _write_conda_meta(tmp_path, [])

    prefs = channels.plugin_channels_preferences()
    prefs.channels_added_to_manifest = [LAB, other]
    prefs.preferences.flush()

    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(list(args))
    )

    package_installer.remove_unused_added_channels(tmp_path)

    assert calls == [["workspace", "channel", "remove", LAB]]
    assert channels.plugin_channels_preferences().channels_added_to_manifest == []


def test_remove_unused_added_channels_keeps_saved_and_in_use(tmp_path, monkeypatch):
    saved = "https://prefix.dev/saved"
    in_use = "https://prefix.dev/in-use"
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.pixi.workspace]\nchannels = ["{saved}", "{in_use}"]\n',
        encoding="utf-8",
    )
    _write_conda_meta(tmp_path, [_source("p", in_use)])

    prefs = channels.plugin_channels_preferences()
    prefs.channel_urls = [saved]
    prefs.channels_added_to_manifest = [saved, in_use]
    prefs.preferences.flush()

    calls = []
    monkeypatch.setattr(
        package_installer, "_run", lambda args, cwd=None: calls.append(list(args))
    )

    package_installer.remove_unused_added_channels(tmp_path)

    assert calls == []
    assert channels.plugin_channels_preferences().channels_added_to_manifest == [
        saved,
        in_use,
    ]


def test_ensure_channel_registered_records_added_channel(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[tool.pixi.workspace]\nchannels = ["conda-forge"]\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(package_installer, "_run", lambda args, cwd=None: None)

    package_installer._ensure_channel_registered(LAB + "/", tmp_path)

    assert channels.plugin_channels_preferences().channels_added_to_manifest == [LAB]


def test_run_does_not_log_pixi_output(tmp_path, monkeypatch, caplog):
    auth_dir = tmp_path / "secret_auth_dir"
    auth_dir.mkdir()
    auth_file = auth_dir / "auth.json"
    auth_file.write_text(
        json.dumps({"prefix.dev": {"BearerToken": "tok_top_secret"}}),
        encoding="utf-8",
    )
    stderr = (
        f"HTTP status client error (401 Unauthorized) for url "
        f"({LAB}/noarch/repodata.json) using {auth_file} "
        f"(Authorization: Bearer tok_top_secret, https://u:p@prefix.dev/lab)"
    )

    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(
        package_installer.subprocess,
        "run",
        lambda *a, **kw: SimpleNamespace(returncode=1, stdout="", stderr=stderr),
    )

    with caplog.at_level("WARNING"):
        with pytest.raises(ChannelAccessError):
            package_installer._run(
                ["search", "*"],
                cwd=tmp_path,
                env={"RATTLER_AUTH_FILE": str(auth_file)},
                channel_url=LAB,
            )

    assert "tok_top_secret" not in caplog.text
    assert str(auth_file) not in caplog.text
    assert "secret_auth_dir" not in caplog.text
    assert "u:p@" not in caplog.text
    assert "pixi search refused access (HTTP 401)" in caplog.text
    assert "repodata.json" not in caplog.text


def test_channel_removal_preserves_browse_tab_added_during_pixi_call(
    tmp_path, monkeypatch
):
    added_tab = "https://prefix.dev/concurrent-tab"
    (tmp_path / "pyproject.toml").write_text(
        f'[tool.pixi.workspace]\nchannels = ["conda-forge", "{LAB}"]\n',
        encoding="utf-8",
    )
    _write_conda_meta(tmp_path, [])

    stale_prefs = channels.plugin_channels_preferences()
    stale_prefs.channels_added_to_manifest = [LAB]
    stale_prefs.preferences.flush()

    def fake_run(args, cwd=None):
        if args[:3] == ["workspace", "channel", "remove"]:
            # Simulate a Browse tab saved while the slow pixi call ran.
            concurrent = channels.plugin_channels_preferences()
            concurrent.channel_urls = [added_tab]
            concurrent.preferences.flush()

    monkeypatch.setattr(package_installer, "_run", fake_run)

    package_installer.remove_unused_added_channels(tmp_path, preferences=stale_prefs)

    reloaded = channels.plugin_channels_preferences()

    assert reloaded.channels_added_to_manifest == []
    assert reloaded.channel_urls == [added_tab]
