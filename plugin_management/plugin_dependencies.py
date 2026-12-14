# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Inspect pixi workspace manifests and conda-meta for plugin dependencies.

Qt-free helpers for package-name normalisation, reading pixi manifest
dependency/feature declarations, and computing which installed plugin packages
pixi would remove alongside a target plugin.
"""

# Standard library imports.
import json
import re
import sys
import tomllib
from pathlib import Path

# Microdrop utils imports.
from microdrop_utils.environment_update import pixi_environment_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: pixi workspace root (microdrop-py/, parent of src/).
WORKSPACE_DIR = Path(__file__).resolve().parents[2]


class PixiManifestError(Exception):
    """A pixi workspace manifest could not be read or parsed."""


def normalize_package_name(name):
    """``name`` in PEP 503 normal form, so a conda package name matches its
    Python distribution name (``heater-microdrop-plugin`` and
    ``heater_microdrop_plugin`` are one package)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _conda_meta_entry(path):
    """Return ``(conda_name, version, dep_norms)`` from a conda-meta JSON file,
    or None when unreadable or malformed."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning(f"could not read conda metadata {path}: {e}")

        return None

    if not isinstance(data, dict):
        logger.warning(f"unexpected conda metadata format in {path}")

        return None

    pkg_name = data.get("name")
    version = data.get("version")

    if not pkg_name or not version:
        logger.warning(f"missing name or version in conda metadata {path}")

        return None

    deps = set()

    for spec in data.get("depends") or ():
        tokens = str(spec).split()

        if tokens:
            deps.add(normalize_package_name(tokens[0]))

    return str(pkg_name), str(version), deps


def _read_plugin_conda_meta(prefix, wanted_norms):
    """Read conda-meta entries for packages in ``wanted_norms`` from
    ``<prefix>/conda-meta``. Returns ``{norm: (conda_name, version, deps)}``,
    or None if the directory is missing or a needed file cannot be read."""
    meta_dir = Path(prefix) / "conda-meta"

    if not meta_dir.is_dir():
        logger.warning(f"conda-meta directory not found at {meta_dir}")

        return None

    try:
        meta_files = sorted(meta_dir.glob("*.json"))
    except OSError as e:
        logger.warning(f"could not list conda-meta directory {meta_dir}: {e}")

        return None

    meta = {}

    for path in meta_files:
        parts = path.stem.rsplit("-", 2)

        if len(parts) != 3 or normalize_package_name(parts[0]) not in wanted_norms:
            continue

        entry = _conda_meta_entry(path)

        if entry is None:
            return None

        conda_name, version, deps = entry
        meta[normalize_package_name(conda_name)] = (conda_name, version, deps)

    return meta


def _reachable_nodes(starts, graph, *, exclude=()):
    """All nodes reachable from ``starts`` in ``graph``, skipping ``exclude``."""
    excluded = set(exclude)
    visited = set()
    stack = [node for node in starts if node not in excluded]

    while stack:
        node = stack.pop()

        if node in visited:
            continue

        visited.add(node)

        for dep in graph.get(node, ()):
            if dep not in visited and dep not in excluded:
                stack.append(dep)

    return visited


def _ordered_dependencies(removable, graph, meta):
    """Return ``{conda_name: version}`` for ``removable`` with dependents
    before their dependencies, breaking ties by conda package name."""
    remaining = set(removable)
    ordered = []

    while remaining:
        depended_on = {
            dep for pkg in remaining for dep in graph.get(pkg, ()) if dep in remaining
        }
        ready = sorted(remaining - depended_on, key=lambda norm: meta[norm][0])

        if not ready:
            ready = sorted(remaining, key=lambda norm: meta[norm][0])

        ordered.extend(ready)
        remaining.difference_update(ready)

    return {meta[norm][0]: meta[norm][1] for norm in ordered}


def _read_pixi_manifest(workspace):
    """Return the parsed pixi table from ``workspace`` (``pixi.toml`` root or
    ``pyproject.toml`` ``[tool.pixi]``). Raises PixiManifestError when
    unreadable."""
    workspace = Path(workspace)
    pixi_toml = workspace / "pixi.toml"

    try:
        if pixi_toml.exists():
            return tomllib.loads(pixi_toml.read_text(encoding="utf-8"))

        pyproject = tomllib.loads(
            (workspace / "pyproject.toml").read_text(encoding="utf-8")
        )
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise PixiManifestError(
            f"could not read the pixi manifest in {workspace}: {e}"
        ) from e

    return pyproject.get("tool", {}).get("pixi", {})


def declared_dependencies(workspace=WORKSPACE_DIR):
    """{name: spec} of the workspace manifest's top-level conda dependencies
    — the table an unfeatured `pixi add` writes to, so the record of external
    plugins installed from the channel (excluding plugins declared under
    launcher features). Raises InstallError when the manifest cannot be read."""
    try:
        manifest = _read_pixi_manifest(workspace)
    except PixiManifestError as e:
        from .package_installer import InstallError

        raise InstallError(str(e)) from e

    return manifest.get("dependencies", {})


def _environment_features(manifest, environment):
    """Feature names included by ``environment`` in ``manifest``, in order."""
    environments = manifest.get("environments", {})
    entry = environments.get(environment) if isinstance(environments, dict) else None

    if isinstance(entry, list):
        return entry

    if isinstance(entry, dict):
        features = entry.get("features", [])

        return features if isinstance(features, list) else []

    return []


def _declaring_feature_in_manifest(name, manifest):
    """The first feature of the running pixi environment declaring ``name`` in
    an already-parsed ``manifest``, or None."""
    target = normalize_package_name(name)

    if any(
        normalize_package_name(dep) == target
        for dep in manifest.get("dependencies", {})
    ):
        return None

    environment = pixi_environment_name()

    if environment is None:
        return None

    features = manifest.get("feature", {})

    if not isinstance(features, dict):
        return None

    for feature_name in _environment_features(manifest, environment):
        feature_table = features.get(feature_name)

        if not isinstance(feature_table, dict):
            continue

        if any(
            normalize_package_name(dep) == target
            for dep in feature_table.get("dependencies", {})
        ):
            return feature_name

    return None


def declaring_feature(name, workspace=WORKSPACE_DIR):
    """The first feature of the running pixi environment declaring ``name`` in
    ``workspace``'s manifest, or None when ``name`` is in the top-level
    dependencies, no pixi environment is active, the environment is absent or
    does not declare ``name`` in any of its features, or the manifest cannot be
    read."""
    try:
        manifest = _read_pixi_manifest(workspace)
    except PixiManifestError as e:
        logger.warning(f"could not look up declaring feature for '{name}': {e}")

        return None

    return _declaring_feature_in_manifest(name, manifest)


def removable_plugin_dependencies(name, prefix=sys.prefix, workspace=WORKSPACE_DIR):
    """Return ``{conda_name: version}`` of installed plugin packages that pixi
    would remove alongside ``name``, ordered with dependents before their
    dependencies.

    Excludes any dependency declared by ``workspace``'s manifest (top-level or
    in a feature of the running environment) or still needed by another
    installed plugin outside the removed set."""
    from . import package_installer

    plugin_norms = {
        normalize_package_name(dist)
        for dist in package_installer.installed_plugin_dists()
    }
    target = normalize_package_name(name)
    meta = _read_plugin_conda_meta(prefix, plugin_norms | {target})

    if meta is None or target not in meta:
        return {}

    installed_in_meta = plugin_norms & meta.keys()
    graph = {
        norm: {dep for dep in deps if dep in installed_in_meta and dep != norm}
        for norm, (_, _, deps) in meta.items()
    }
    reachable = _reachable_nodes(graph.get(target, ()), graph, exclude={target})

    if not reachable:
        return {}

    try:
        manifest = _read_pixi_manifest(workspace)
    except PixiManifestError as e:
        logger.warning(f"could not read declared dependencies for '{name}': {e}")
        manifest = {}

    top_level = {
        normalize_package_name(dep) for dep in manifest.get("dependencies", {})
    }
    declared = {
        norm
        for norm in reachable
        if norm in top_level
        or _declaring_feature_in_manifest(meta[norm][0], manifest) is not None
    }
    outside = installed_in_meta - {target} - reachable
    kept = _reachable_nodes(outside | declared, graph, exclude={target})
    removable = reachable - kept

    if not removable:
        return {}

    return _ordered_dependencies(removable, graph, meta)
