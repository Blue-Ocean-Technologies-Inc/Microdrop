# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Inspect pixi workspace manifests and conda-meta for plugin dependencies."""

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


def normalize_package_name(name):
    """Return ``name`` in PEP 503 normal form so conda and dist names match."""
    return re.sub(r"[-_.]+", "-", name).lower()


def read_pixi_manifest(workspace):
    """Return the parsed pixi table from ``pixi.toml`` or ``pyproject.toml``."""
    workspace = Path(workspace)
    pixi_toml = workspace / "pixi.toml"

    if pixi_toml.exists():
        return tomllib.loads(pixi_toml.read_text(encoding="utf-8"))

    pyproject = tomllib.loads(
        (workspace / "pyproject.toml").read_text(encoding="utf-8")
    )

    return pyproject.get("tool", {}).get("pixi", {})


def _conda_meta_entry(path):
    """Return ``(conda_name, version, dep_norms)`` from a conda-meta JSON file,
    or None when unreadable or malformed."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        conda_name, version = data["name"], data["version"]

        if not conda_name or not version:
            raise ValueError("missing name or version")

        deps = {
            normalize_package_name(spec.split()[0])
            for spec in data.get("depends") or ()
            if spec.split()
        }
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        logger.warning(f"could not read conda metadata {path}: {e}")
        return None

    return str(conda_name), str(version), deps


def _read_plugin_conda_meta(prefix, wanted_norms, *, skip_unreadable=False):
    """Return ``{norm: (conda_name, version, deps)}`` for ``wanted_norms``
    under ``<prefix>/conda-meta``, or None if unreadable. With
    ``skip_unreadable`` an unreadable record is left out instead."""
    meta_dir = Path(prefix) / "conda-meta"

    if not meta_dir.is_dir():
        logger.warning(f"conda-meta directory not found at {meta_dir}")
        return None

    meta = {}

    try:
        for path in sorted(meta_dir.glob("*.json")):
            parts = path.stem.rsplit("-", 2)

            if len(parts) != 3 or normalize_package_name(parts[0]) not in wanted_norms:
                continue

            entry = _conda_meta_entry(path)

            if entry is None and skip_unreadable:
                continue

            if entry is None:
                return None

            meta[normalize_package_name(entry[0])] = entry
    except OSError as e:
        logger.warning(f"could not list conda-meta directory {meta_dir}: {e}")
        return None

    return meta


def _reachable_nodes(starts, graph, *, exclude):
    """All nodes reachable from ``starts`` in ``graph``, skipping ``exclude``."""
    visited = set()
    stack = [node for node in starts if node != exclude]

    while stack:
        node = stack.pop()

        if node in visited:
            continue

        visited.add(node)
        stack.extend(
            dep for dep in graph.get(node, ()) if dep not in visited and dep != exclude
        )

    return visited


def _declared_in_environment(manifest):
    """Normalised dependency names declared for the running pixi environment
    (top-level plus that environment's features)."""
    declared = {normalize_package_name(dep) for dep in manifest.get("dependencies", {})}
    environment = pixi_environment_name()

    if environment is None:
        return declared

    entry = manifest.get("environments", {}).get(environment)
    feature_names = (
        entry.get("features", ()) if isinstance(entry, dict) else (entry or ())
    )
    features = manifest.get("feature", {})
    declared.update(
        normalize_package_name(dep)
        for feature_name in feature_names
        for dep in features.get(feature_name, {}).get("dependencies", {})
    )

    return declared


def removable_plugin_dependencies(
    name, installed_plugins, prefix=sys.prefix, workspace=WORKSPACE_DIR
):
    """Return ``{conda_name: version}`` of installed plugin packages that pixi
    would remove alongside ``name``, sorted by conda name."""
    plugin_norms = {normalize_package_name(dist) for dist in installed_plugins}
    target = normalize_package_name(name)
    meta = _read_plugin_conda_meta(prefix, plugin_norms | {target})

    if meta is None or target not in meta:
        return {}

    installed_in_meta = plugin_norms & meta.keys()
    graph = {
        norm: {dep for dep in deps if dep in installed_in_meta and dep != norm}
        for norm, (_, _, deps) in meta.items()
    }
    reachable = _reachable_nodes(graph.get(target, ()), graph, exclude=target)

    if not reachable:
        return {}

    try:
        declared_in_env = _declared_in_environment(read_pixi_manifest(workspace))
    except (OSError, tomllib.TOMLDecodeError, AttributeError) as e:
        logger.warning(f"could not read declared dependencies for '{name}': {e}")
        declared_in_env = set()

    declared = reachable & declared_in_env
    outside = installed_in_meta - {target} - reachable
    kept = _reachable_nodes(outside | declared, graph, exclude=target)
    removable = reachable - kept

    return dict(sorted((meta[norm][0], meta[norm][1]) for norm in removable))


def dependent_plugins(name, installed_plugins, prefix=sys.prefix):
    """Return sorted conda names of installed plugin packages that depend on
    ``name`` directly or transitively, or None when conda metadata cannot be
    read. An unreadable record is skipped: the access gate locks that plugin
    itself, so it must not lock every other plugin through this lookup."""
    plugin_norms = {normalize_package_name(dist) for dist in installed_plugins}
    target = normalize_package_name(name)
    meta = _read_plugin_conda_meta(
        prefix, plugin_norms | {target}, skip_unreadable=True
    )

    if meta is None:
        return None

    installed_in_meta = plugin_norms & meta.keys()
    reverse = {}

    for norm in installed_in_meta:
        for dep in meta[norm][2]:
            if dep != norm:
                reverse.setdefault(dep, set()).add(norm)

    dependents = _reachable_nodes(reverse.get(target, ()), reverse, exclude=target)

    return sorted(meta[norm][0] for norm in dependents)
