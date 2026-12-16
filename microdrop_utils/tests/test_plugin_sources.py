# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure unit tests for import-free plugin provenance and spec ownership."""

# Standard library imports.
import json
import types

# Third-party imports.
import pytest

# Microdrop utils imports.
from microdrop_utils import plugin_ownership as po
from microdrop_utils import plugin_sources as ps

MANIFEST = """schema_version = 1
name = "private_demo"
packages = ["priv_pkg"]
[[groups]]
name = "priv_group"
plugins = ["priv_pkg.plugin:PrivatePlugin"]
enabled_key = "plugin_group_enabled.priv_group"
"""


class _FakeFile:
    def __init__(self, parts, text=""):
        self.parts = tuple(parts)
        self.name = self.parts[-1]
        self._text = text

    def read_text(self, encoding=None):
        return self._text


def _write_meta(meta_dir, filename, payload):
    meta_dir.mkdir(parents=True, exist_ok=True)
    (meta_dir / filename).write_text(json.dumps(payload), encoding="utf-8")


def test_installed_package_channels_normalizes_and_detects_ambiguity(tmp_path):
    meta_dir = tmp_path / "conda-meta"
    _write_meta(
        meta_dir,
        "a.json",
        {
            "name": "priv-plugin",
            "channel": "https://prefix.dev/org/lab/noarch/",
            "subdir": "noarch",
        },
    )

    channels = ps.installed_package_channels(tmp_path, strict=True)

    assert channels == {"priv-plugin": "https://prefix.dev/org/lab"}
    assert (
        ps.resolve_distribution_channel("priv_plugin", channels)
        == "https://prefix.dev/org/lab"
    )
    assert ps.resolve_distribution_channel("unknown-plugin", channels) is None

    # Conflicting channel records for the same normalized name fail in strict mode.
    _write_meta(
        meta_dir,
        "b.json",
        {
            "name": "priv_plugin",
            "channel": "https://prefix.dev/other/chan/noarch",
            "subdir": "noarch",
        },
    )

    with pytest.raises(ps.ProvenanceError):
        ps.installed_package_channels(tmp_path, strict=True)


def test_discover_plugin_spec_ownership_is_import_free():
    dist = types.SimpleNamespace(
        name="priv-plugin",
        files=[
            _FakeFile(("priv_pkg", "__init__.py")),
            _FakeFile(("priv_pkg", "microdrop_plugin.toml"), MANIFEST),
        ],
        read_text=lambda _n: None,
    )
    ep = types.SimpleNamespace(name="priv", module="priv_pkg", dist=dist)

    spec_to_dist, module_to_dist, plugin_dists = po.discover_plugin_spec_ownership(
        entry_points=[ep]
    )

    assert spec_to_dist == {"priv_pkg.plugin:PrivatePlugin": "priv-plugin"}
    assert module_to_dist["priv_pkg"] == "priv-plugin"
    assert plugin_dists == {"priv-plugin"}


def test_app_distribution_exempt():
    assert ps.is_app_distribution("") is True
    assert ps.is_app_distribution("microdrop-py") is True
    assert ps.is_app_distribution("microdrop_py") is True
    assert ps.is_app_distribution("heater-microdrop-plugin") is False


def test_include_unknown_distinguishes_conda_without_channel(tmp_path):
    meta_dir = tmp_path / "conda-meta"
    _write_meta(meta_dir, "missing-channel.json", {"name": "no-channel-pkg"})

    default = ps.installed_package_channels(tmp_path, strict=True)
    with_unknown = ps.installed_package_channels(
        tmp_path, strict=True, include_unknown=True
    )

    assert default == {}
    assert with_unknown == {"no-channel-pkg": ""}
    assert ps.is_conda_distribution("no_channel_pkg", with_unknown) is True
    assert ps.is_conda_distribution("editable-pkg", with_unknown) is False
    assert ps.resolve_distribution_channel("no_channel_pkg", with_unknown) is None


@pytest.mark.parametrize(
    "manifest",
    [
        "groups = 1\n",
        'groups = "x"\n',
        "groups = [1, 2]\n",
        '[[groups]]\nname = "g"\nplugins = 3\n',
        "[groups]\nplugins = []\n",
    ],
)
def test_malformed_manifest_shapes_are_skipped(manifest, caplog):
    dist = types.SimpleNamespace(
        name="bad-plugin",
        files=[
            _FakeFile(("bad_pkg", "__init__.py")),
            _FakeFile(("bad_pkg", "microdrop_plugin.toml"), manifest),
        ],
        read_text=lambda _n: None,
    )
    ep = types.SimpleNamespace(name="bad", module="bad_pkg", dist=dist)

    spec_to_dist, module_to_dist, plugin_dists = po.discover_plugin_spec_ownership(
        entry_points=[ep]
    )

    assert spec_to_dist == {}
    assert module_to_dist == {"bad_pkg": "bad-plugin"}
    assert plugin_dists == {"bad-plugin"}
    assert "malformed" in caplog.text or "non-table" in caplog.text


class _UndecodableFile(_FakeFile):
    def read_text(self, encoding=None):
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")


def test_undecodable_manifest_skips_only_its_own_entry_point():
    bad_dist = types.SimpleNamespace(
        name="bad-plugin",
        files=[
            _FakeFile(("bad_pkg", "__init__.py")),
            _UndecodableFile(("bad_pkg", "microdrop_plugin.toml")),
        ],
        read_text=lambda _n: None,
    )
    good_dist = types.SimpleNamespace(
        name="priv-plugin",
        files=[
            _FakeFile(("priv_pkg", "__init__.py")),
            _FakeFile(("priv_pkg", "microdrop_plugin.toml"), MANIFEST),
        ],
        read_text=lambda _n: None,
    )
    entry_points = [
        types.SimpleNamespace(name="bad", module="bad_pkg", dist=bad_dist),
        types.SimpleNamespace(name="priv", module="priv_pkg", dist=good_dist),
    ]

    spec_to_dist, module_to_dist, plugin_dists = po.discover_plugin_spec_ownership(
        entry_points=entry_points
    )

    assert spec_to_dist == {"priv_pkg.plugin:PrivatePlugin": "priv-plugin"}
    assert module_to_dist["bad_pkg"] == "bad-plugin"
    assert plugin_dists == {"bad-plugin", "priv-plugin"}


def test_bad_record_becomes_a_stub_when_package_names_are_given(tmp_path):
    meta_dir = tmp_path / "conda-meta"
    _write_meta(
        meta_dir,
        "good-plugin-1.0-py_0.json",
        {"name": "good-plugin", "channel": "https://prefix.dev/org/lab"},
    )
    _write_meta(
        meta_dir,
        "odd-plugin-1.0-py_0.json",
        {"name": "odd-plugin", "channel": "https://prefix.dev/org/lab", "depends": 1},
    )
    (meta_dir / "bad-plugin-1.0-py_0.json").write_text("{not json", encoding="utf-8")
    names = ["good-plugin", "odd-plugin", "bad-plugin"]

    channels = ps.installed_package_channels(
        tmp_path, strict=True, include_unknown=True, package_names=names
    )
    deps = ps.installed_package_dependencies(tmp_path, strict=True, package_names=names)

    assert channels == {
        "good-plugin": "https://prefix.dev/org/lab",
        "odd-plugin": "https://prefix.dev/org/lab",
        "bad-plugin": "",
    }
    assert deps == {"good-plugin": set()}

    with pytest.raises(ps.ProvenanceError):
        ps.installed_package_channels(tmp_path, strict=True)


def test_distribution_requirement_names_skip_extras(monkeypatch):
    requires = [
        "Priv_Plugin>=1.0",
        "numpy ; python_version > '3'",
        'pytest ; extra == "test"',
    ]
    monkeypatch.setattr(
        ps.importlib_metadata,
        "distribution",
        lambda _name: types.SimpleNamespace(requires=requires),
    )

    assert ps.distribution_requirement_names("editable-plugin") == {
        "priv-plugin",
        "numpy",
    }
