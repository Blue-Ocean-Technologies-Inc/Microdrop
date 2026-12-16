# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for import-free manifest lookup in entry_point_discovery."""

# Standard library imports.
import builtins
import types

# Microdrop package imports.
from plugin_management import entry_point_discovery as d

MANIFEST = """schema_version = 1
name = "toplevel_demo"
packages = ["pkgx"]
[[groups]]
name = "g"
plugins = ["pkgx.plugin:P"]
enabled_key = "microdrop.x_enabled"
"""

ALT_MANIFEST = """schema_version = 1
name = "alt_demo"
packages = ["other"]
[[groups]]
name = "other_g"
plugins = ["other.plugin:P"]
enabled_key = "microdrop.other_enabled"
"""


class _FakeFile:
    def __init__(self, parts, text):
        self.parts = tuple(parts)
        self.name = self.parts[-1]
        self._text = text

    def read_text(self, encoding=None):
        return self._text


def _ep(dist, module="pkgx"):
    return types.SimpleNamespace(name="demo", module=module, dist=dist)


def test_prefers_entry_point_package_path_without_importing(monkeypatch):
    def fail_import(name, *args, **kwargs):
        if name == "pkgx" or name.startswith("pkgx."):
            raise AssertionError(f"must not import {name}")

        return real_import(name, *args, **kwargs)

    real_import = builtins.__import__
    monkeypatch.setattr(builtins, "__import__", fail_import)

    class Dist:
        name = "demo_dist"
        files = [
            _FakeFile(("other", "microdrop_plugin.toml"), ALT_MANIFEST),
            _FakeFile(("pkgx", "microdrop_plugin.toml"), MANIFEST),
        ]

        def read_text(self, n):
            return ALT_MANIFEST if n == "microdrop_plugin.toml" else None

    assert d._read_manifest_text(_ep(Dist(), module="pkgx")) == MANIFEST


def test_reads_from_dist_info_when_package_path_absent():
    class DistInfo:
        name = "demo_dist"
        files = ()

        def read_text(self, n):
            return MANIFEST if n == "microdrop_plugin.toml" else None

    assert d._read_manifest_text(_ep(DistInfo())) == MANIFEST


def test_reads_any_named_dist_file_as_fallback():
    class DistFiles:
        name = "demo_dist"
        files = [_FakeFile(("share", "demo", "microdrop_plugin.toml"), MANIFEST)]

        def read_text(self, n):
            return None

    assert d._read_manifest_text(_ep(DistFiles())) == MANIFEST


def test_missing_manifest_or_dist_returns_none():
    class NoManifest:
        name = "demo_dist"
        files = ()

        def read_text(self, n):
            return None

    assert d._read_manifest_text(_ep(NoManifest())) is None
    assert d._read_manifest_text(_ep(None)) is None
