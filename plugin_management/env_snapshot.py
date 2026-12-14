# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pixi environment snapshots and diffs from conda-meta and site-packages."""

# Standard library imports.
import json
import os
import sys
from dataclasses import dataclass
from email.parser import HeaderParser
from pathlib import Path

# Microdrop package imports.
from plugin_management import channels

# Local imports.
from .errors import InstallError
from .plugin_dependencies import WORKSPACE_DIR, normalize_package_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Known conda subdir names that may trail a record's ``channel`` URL.
_CONDA_SUBDIRS = frozenset(
    {
        "noarch",
        "win-64",
        "win-32",
        "win-arm64",
        "linux-64",
        "linux-aarch64",
        "linux-armv7l",
        "linux-ppc64le",
        "osx-64",
        "osx-arm64",
    }
)


@dataclass(frozen=True)
class EnvDiff:
    """What a pixi command did to the environment, keyed by package name.

    ``added``/``removed`` map name -> version; ``changed`` maps
    name -> (old_version, new_version)."""

    added: dict
    changed: dict
    removed: dict

    @property
    def is_pure_addition(self):
        """True when packages were only ADDED — nothing upgraded, downgraded,
        rebuilt or removed. The only shape safe to import into a live
        interpreter."""
        return not self.changed and not self.removed

    @property
    def is_pure_removal(self):
        """True when packages were only REMOVED. Safe once the affected
        groups are disabled (the target beforehand, removed dependency
        groups afterwards)."""
        return not self.changed and not self.added


def _env_prefix(cwd=None):
    """The default pixi environment prefix for ``cwd``, or ``sys.prefix``
    when ``cwd`` is None or the default workspace."""
    if cwd is None or Path(cwd).resolve() == WORKSPACE_DIR:
        return Path(sys.prefix)

    return Path(cwd) / ".pixi" / "envs" / "default"


def _conda_meta_dir(cwd=None):
    """The ``conda-meta`` directory of ``cwd``'s default pixi environment."""
    return _env_prefix(cwd) / "conda-meta"


def _site_packages_dir(cwd=None):
    """The ``site-packages`` directory of ``cwd``'s default pixi environment.

    Raises InstallError when the directory cannot be found."""
    prefix = _env_prefix(cwd)

    if os.name == "nt":
        candidate = prefix / "Lib" / "site-packages"

        if candidate.is_dir():
            return candidate

        raise InstallError(f"site-packages directory not found: {candidate}")

    lib_dir = prefix / "lib"

    try:
        matches = sorted(p for p in lib_dir.glob("python*/site-packages") if p.is_dir())
    except OSError as e:
        raise InstallError(f"could not search {lib_dir} for site-packages: {e}") from e

    if not matches:
        raise InstallError(f"site-packages directory not found under {lib_dir}")

    return matches[0]


def _record_channel_url(record):
    """Normalised channel URL from a conda-meta record, or '' when absent.

    Strips any trailing subdir segment (e.g. ``/noarch``, ``/win-64``) and
    trailing slashes before normalising with ``channels.normalize_channel_url``
    so the result compares equal to saved channel URLs."""
    raw = record.get("channel")

    if not raw or not isinstance(raw, str):
        return ""

    url = raw.strip().rstrip("/")
    subdir = (record.get("subdir") or "").strip("/")

    if subdir and url.endswith(f"/{subdir}"):
        url = url[: -(len(subdir) + 1)]
    else:
        last_segment = url.rsplit("/", 1)[-1]

        if last_segment in _CONDA_SUBDIRS:
            url = url[: -(len(last_segment) + 1)]

    return channels.normalize_channel_url(url)


def _read_conda_meta(cwd=None, *, strict=False):
    """Read every package JSON record in the environment's ``conda-meta``.

    Raises InstallError when the directory is missing or unreadable. When
    ``strict`` is True (snapshots used for hot-load and channel-cleanup
    decisions), any unreadable or malformed record also raises InstallError;
    otherwise it is skipped with a warning."""
    meta_dir = _conda_meta_dir(cwd)

    if not meta_dir.is_dir():
        raise InstallError(f"conda-meta directory not found: {meta_dir}")

    try:
        entries = sorted(meta_dir.glob("*.json"))
    except OSError as e:
        raise InstallError(f"could not list {meta_dir}: {e}") from e

    records = []

    for path in entries:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            logger.warning(f"could not read conda-meta record {path}: {e}")

            if strict:
                raise InstallError(
                    f"could not read conda-meta record {path}: {e}"
                ) from e

            continue

        if isinstance(data, dict) and data.get("name"):
            records.append(data)
        elif strict:
            logger.warning(f"malformed conda-meta record {path}")
            raise InstallError(f"malformed conda-meta record {path}")

    return records


def _is_editable_dist(dist_info):
    """True when ``dist_info/direct_url.json`` marks an editable install.

    Raises InstallError when an existing ``direct_url.json`` cannot be read or
    parsed so the caller treats the snapshot as unknown."""
    direct_url_file = dist_info / "direct_url.json"

    if not direct_url_file.exists():
        return False

    try:
        data = json.loads(direct_url_file.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning(f"could not read dist-info direct_url {direct_url_file}: {e}")
        raise InstallError(f"could not read {direct_url_file}: {e}") from e

    dir_info = data.get("dir_info") if isinstance(data, dict) else None

    return isinstance(dir_info, dict) and dir_info.get("editable") is True


def _read_pypi_dist_info(cwd=None):
    """{normalized_name: version} for non-conda, non-editable ``*.dist-info``
    directories in the environment's ``site-packages``.

    Skips distributions whose ``INSTALLER`` file says ``conda`` and editable
    installs (whose VCS versions change on rebuild). Raises InstallError when
    ``site-packages`` is missing/unreadable or any dist-info record cannot be
    read so the caller treats the snapshot as unknown."""
    site_packages = _site_packages_dir(cwd)

    try:
        entries = sorted(p for p in site_packages.glob("*.dist-info") if p.is_dir())
    except OSError as e:
        raise InstallError(f"could not list {site_packages}: {e}") from e

    records = {}

    for dist_info in entries:
        installer_file = dist_info / "INSTALLER"

        if installer_file.exists():
            try:
                installer = installer_file.read_text(encoding="utf-8").strip().lower()
            except (OSError, UnicodeDecodeError) as e:
                logger.warning(
                    f"could not read dist-info installer {installer_file}: {e}"
                )
                raise InstallError(f"could not read {installer_file}: {e}") from e

            if installer == "conda":
                continue

        if _is_editable_dist(dist_info):
            continue

        metadata_file = dist_info / "METADATA"

        try:
            raw = metadata_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as e:
            logger.warning(f"could not read dist-info metadata {metadata_file}: {e}")
            raise InstallError(f"could not read {metadata_file}: {e}") from e

        headers = HeaderParser().parsestr(raw)
        name = (headers.get("Name") or "").strip()
        version = (headers.get("Version") or "").strip()

        if not name or not version:
            logger.warning(
                f"dist-info metadata missing Name or Version: {metadata_file}"
            )
            raise InstallError(
                f"dist-info metadata missing Name or Version: {metadata_file}"
            )

        records[normalize_package_name(name)] = version

    return records


def env_snapshot(*, cwd=None) -> dict:
    """{name: (version, build, kind)} for every conda and PyPI package in the
    environment (``conda-meta`` plus non-conda ``site-packages/*.dist-info``).
    Conda records take precedence when a package appears in both."""
    snapshot = {
        r["name"]: (str(r.get("version", "")), str(r.get("build", "")), "conda")
        for r in _read_conda_meta(cwd, strict=True)
    }
    conda_names = {normalize_package_name(name) for name in snapshot}

    for name, version in _read_pypi_dist_info(cwd).items():
        if name not in conda_names:
            snapshot[name] = (version, "", "pypi")

    return snapshot


def diff_snapshots(before, after) -> EnvDiff:
    """Classify per-package differences between two env_snapshot() results.

    Compares the FULL (version, build, kind) record, so a same-version
    rebuild counts as changed — it still replaces files on disk underneath
    whatever is already imported."""
    added = {n: rec[0] for n, rec in after.items() if n not in before}
    removed = {n: rec[0] for n, rec in before.items() if n not in after}
    changed = {
        n: (before[n][0], after[n][0])
        for n in before.keys() & after.keys()
        if before[n] != after[n]
    }
    return EnvDiff(added=added, changed=changed, removed=removed)


def _try_snapshot(cwd):
    """env_snapshot() or None. Snapshotting must never break an install: it
    runs through _run, which raises InstallError on a non-zero exit."""
    try:
        return env_snapshot(cwd=cwd)
    except Exception as e:
        logger.warning(f"could not snapshot the pixi environment: {e}")
        return None


def _diff_or_none(before, after):
    """EnvDiff, or None when either snapshot is missing."""
    if before is None or after is None:
        return None
    return diff_snapshots(before, after)
