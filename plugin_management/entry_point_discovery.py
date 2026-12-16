# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Discover installed plugin packages via Python entry points without importing
any plugin code.

A plugin advertises a ``microdrop.plugins`` entry point and ships a
``microdrop_plugin.toml``. Discovery reads distribution metadata and RECORD
files only (never importing ``ep.module``), trying in order:

1. ``<ep.module path>/microdrop_plugin.toml`` in ``dist.files``.
2. ``dist.read_text("microdrop_plugin.toml")`` (dist-info metadata).
3. Any ``microdrop_plugin.toml`` entry in ``dist.files``.
"""

# Standard library imports.
import importlib.metadata as importlib_metadata
import tomllib

# Microdrop utils imports.
from microdrop_utils.plugin_ownership import read_entry_point_manifest_text

# Local imports.
from .consts import ENTRY_POINT_GROUP, MANIFEST_RESOURCE
from .manifest import ManifestError, manifest_from_dict

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _dist_name(ep):
    dist = getattr(ep, "dist", None)
    name = getattr(dist, "name", "") if dist is not None else ""

    return (name or "").strip()


def _read_manifest_text(ep):
    """Return the ``microdrop_plugin.toml`` text for ``ep`` without importing
    the entry point's module, or None when absent."""
    return read_entry_point_manifest_text(ep, manifest_filename=MANIFEST_RESOURCE)


def discover_entry_point_manifests():
    """``[(PluginManifest, dist_name)]`` for every installed package advertising a
    ``microdrop.plugins`` entry point and shipping a ``microdrop_plugin.toml``.
    Best-effort: a bad package is logged and skipped, never raised."""
    found = []

    for ep in importlib_metadata.entry_points(group=ENTRY_POINT_GROUP):
        try:
            text = _read_manifest_text(ep)

            if text is None:
                raise ManifestError(
                    f"no {MANIFEST_RESOURCE} found for entry-point plugin '{ep.name}'"
                )

            manifest = manifest_from_dict(tomllib.loads(text))

        except (
            ManifestError,
            OSError,
            ValueError,
            ModuleNotFoundError,
            tomllib.TOMLDecodeError,
        ) as error:
            logger.exception(f"skipping entry-point plugin '{ep.name}': {error}")

            continue

        found.append((manifest, _dist_name(ep)))

    return found
