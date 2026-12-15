# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Import-free ownership of MicroDrop plugin specs by installed
distributions, read from entry points, RECORDs and manifests."""

# Standard library imports.
import importlib.metadata as importlib_metadata
import tomllib

# Local imports.
from .plugin_sources import (
    ENTRY_POINT_GROUP,
    MANIFEST_RESOURCE,
    is_app_distribution,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def read_entry_point_manifest_text(ep, manifest_filename=MANIFEST_RESOURCE):
    """Read ``microdrop_plugin.toml`` for ``ep`` without importing any module.

    Search order:
    1. A file in ``dist.files`` living under the entry-point's package path
       (e.g. ``<ep.module path>/microdrop_plugin.toml``).
    2. ``dist.read_text(manifest_filename)`` (dist-info metadata).
    3. Any file in ``dist.files`` whose basename equals ``manifest_filename``.
    """
    dist = getattr(ep, "dist", None)

    if dist is None:
        return None

    module_parts = tuple(
        part for part in (getattr(ep, "module", "") or "").split(".") if part
    )
    files = list(getattr(dist, "files", None) or ())

    # 1. Prefer the manifest under the entry-point's own package path.
    if module_parts:
        expected_parts = (*module_parts, manifest_filename)

        for path in files:
            parts = getattr(path, "parts", None)

            if parts is not None and tuple(parts) == expected_parts:
                try:
                    return path.read_text(encoding="utf-8")

                except (OSError, AttributeError):
                    break

    # 2. Dist-info metadata file.
    try:
        text = dist.read_text(manifest_filename)

        if text is not None:
            return text

    except (OSError, AttributeError):
        pass

    # 3. Any matching file installed by the distribution.
    for path in files:
        if getattr(path, "name", None) == manifest_filename:
            try:
                return path.read_text(encoding="utf-8")

            except (OSError, AttributeError):
                continue

    return None


def _dist_top_level_modules(dist):
    """Top-level Python module/package names shipped by ``dist`` from RECORD."""
    tops = set()

    for path in getattr(dist, "files", None) or ():
        parts = getattr(path, "parts", None) or ()

        if not parts:
            continue

        first = parts[0]

        if not first or first.endswith((".dist-info", ".data")):
            continue

        if len(parts) == 1:
            if first.endswith(".py"):
                tops.add(first[:-3])
        else:
            tops.add(first)

    return tops


def plugin_distribution_names(entry_points=None):
    """Names of the external distributions declaring a MicroDrop plugin entry
    point, read from entry-point metadata only (no RECORD, no import)."""
    if entry_points is None:
        entry_points = importlib_metadata.entry_points(group=ENTRY_POINT_GROUP)

    names = {
        (getattr(getattr(ep, "dist", None), "name", "") or "").strip()
        for ep in entry_points
    }

    return {name for name in names if name and not is_app_distribution(name)}


def discover_plugin_spec_ownership(entry_points=None, distributions=None):
    """Build import-free ownership maps from installed plugin metadata.

    Returns ``(spec_to_dist, module_to_dist, plugin_dists)`` where:
    - ``spec_to_dist`` maps ``"module:Class"`` spec strings to ``dist_name``.
    - ``module_to_dist`` maps top-level module names of plugin distributions
      to ``dist_name``.
    - ``plugin_dists`` is the set of external plugin distribution names.
    """
    spec_to_dist = {}
    module_to_dist = {}
    plugin_dists = set()

    if entry_points is None:
        entry_points = importlib_metadata.entry_points(group=ENTRY_POINT_GROUP)

    for ep in entry_points:
        dist = getattr(ep, "dist", None)
        dist_name = (getattr(dist, "name", "") if dist is not None else "").strip()

        if not dist_name or is_app_distribution(dist_name):
            continue

        plugin_dists.add(dist_name)

        if dist is not None:
            for top in _dist_top_level_modules(dist):
                module_to_dist.setdefault(top, dist_name)

        # One unreadable manifest (e.g. not UTF-8) must not hide the others.
        try:
            text = read_entry_point_manifest_text(ep)

        except (OSError, ValueError) as error:
            logger.warning(f"ignoring unreadable manifest in '{dist_name}': {error}")

            continue

        if not text:
            continue

        try:
            data = tomllib.loads(text)

        except tomllib.TOMLDecodeError as error:
            logger.warning(f"ignoring malformed manifest in '{dist_name}': {error}")

            continue

        raw_groups = data.get("groups")

        if raw_groups is None:
            continue

        if not isinstance(raw_groups, list):
            logger.warning(f"ignoring malformed 'groups' in manifest of '{dist_name}'")

            continue

        for group in raw_groups:
            if not isinstance(group, dict):
                logger.warning(
                    f"ignoring non-table group entry in manifest of '{dist_name}'"
                )

                continue

            raw_plugins = group.get("plugins")

            if raw_plugins is None:
                continue

            if not isinstance(raw_plugins, list):
                logger.warning(
                    f"ignoring malformed 'plugins' in manifest of '{dist_name}'"
                )

                continue

            for spec in raw_plugins:
                if isinstance(spec, str) and spec:
                    spec_to_dist[spec] = dist_name
                    top = spec.partition(":")[0].split(".")[0]

                    if top:
                        module_to_dist.setdefault(top, dist_name)

    if distributions is not None:
        for dist in distributions:
            name = (getattr(dist, "name", "") or "").strip()

            if not name or is_app_distribution(name):
                continue

            for ep in getattr(dist, "entry_points", ()) or ():
                if getattr(ep, "group", None) == ENTRY_POINT_GROUP:
                    plugin_dists.add(name)

                    for top in _dist_top_level_modules(dist):
                        module_to_dist.setdefault(top, name)

    return spec_to_dist, module_to_dist, plugin_dists
