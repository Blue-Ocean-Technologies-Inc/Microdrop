# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Install/uninstall plugins from the hosted conda channel.

Uses `pixi add <name>` (channel registered on demand) so the conda solver
resolves the package + its run-dependencies. Qt-free; snapshots pyproject.toml
+ pixi.lock for rollback.
"""

# Standard library imports.
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

# Enthought library imports.
from traits.api import HasTraits, provides

# Microdrop package imports.
from plugin_management import paths
from plugin_management.consts import ENTRY_POINT_GROUP, PLUGIN_CHANNEL_URL

# Microdrop utils imports.
from microdrop_utils.environment_update import (
    EnvironmentUpdateError,
    ExternalPlugin,
    IExternalPluginsProvider,
    pixi_environment_name,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: pixi workspace root (microdrop-py/, parent of src/).
WORKSPACE_DIR = Path(__file__).resolve().parents[2]


class InstallError(Exception):
    """A pixi command failed or a channel package could not be installed."""


@dataclass
class EnvChangeResult:
    """The outcome of an env-mutating pixi command.

    ``diff`` is None when the environment could not be snapshotted; callers
    must treat that as 'unknown' and relaunch."""

    name: str
    diff: "EnvDiff | None"
    requires_relaunch: bool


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
        """True when packages were only REMOVED. Safe after pre_change has
        already disabled the affected groups."""
        return not self.changed and not self.added


def _pixi_executable():
    """Return the pixi to run: the one on PATH, else pixi's default install.

    A launch from a desktop entry or a service (the Pi's) can start without
    ``~/.pixi/bin`` on PATH.

    Raises InstallError when neither exists.
    """
    on_path = shutil.which("pixi")

    if on_path:
        return on_path

    default = (
        Path.home() / ".pixi" / "bin" / ("pixi.exe" if os.name == "nt" else "pixi")
    )

    if default.is_file():
        return str(default)

    raise InstallError("pixi was found neither on PATH nor in ~/.pixi/bin")


def _run(args, *, cwd=None):
    try:
        proc = subprocess.run(
            [_pixi_executable(), *args],
            cwd=str(cwd or WORKSPACE_DIR),
            capture_output=True,
            text=True,
        )

    except OSError as e:
        raise InstallError(f"`pixi {' '.join(args)}` could not run: {e}") from e

    if proc.returncode != 0:
        raise InstallError(
            f"`pixi {' '.join(args)}` failed (exit {proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    return proc


def _snapshot(cwd):
    files = {}
    for name in ("pyproject.toml", "pixi.lock"):
        fp = Path(cwd) / name
        if fp.exists():
            files[name] = fp.read_bytes()
    return files


def _restore(cwd, snapshot):
    for name, data in snapshot.items():
        (Path(cwd) / name).write_bytes(data)


#: (channel_url, workspace dir) pairs this process has already registered —
#: `pixi workspace channel add` is idempotent but costs a subprocess, and the
#: channel URL is a fixed constant, so paying it once per run is enough.
_registered_channels = set()


def channel_add_arguments(channel_url):
    """The pixi arguments registering ``channel_url`` with the workspace."""
    return ["workspace", "channel", "add", channel_url]


def add_arguments(name, version=None):
    """The pixi arguments adding ``name``, pinned to ``version`` when given."""
    return ["add", f"{name}=={version}" if version else name]


def _ensure_channel_registered(channel_url, cwd):
    """`pixi workspace channel add <url>`; tolerate an already-registered
    channel, and skip the subprocess entirely once this process has
    registered the pair."""
    key = (channel_url, str(cwd or WORKSPACE_DIR))
    if key in _registered_channels:
        return
    try:
        _run(channel_add_arguments(channel_url), cwd=cwd)
    except InstallError as e:
        if "already" not in str(e).lower():
            raise
    _registered_channels.add(key)


def install_from_channel(
    name, channel_url=PLUGIN_CHANNEL_URL, *, cwd=None, version=None
) -> EnvChangeResult:
    """Register the channel and `pixi add <name>` so the solver resolves the
    package + its deps. When ``version`` is given, pin it (`pixi add
    <name>==<version>`) to install that specific version (down/upgrade).
    Snapshot/restore pyproject + lock on any failure.

    Snapshots the environment either side of the install so the caller can
    tell a purely-additive change (hot-loadable) from one that moved a
    package already imported by this interpreter (needs a relaunch)."""
    cwd = Path(cwd or WORKSPACE_DIR)
    snapshot = _snapshot(cwd)
    before = _try_snapshot(cwd)
    spec = f"{name}=={version}" if version else name
    try:
        _ensure_channel_registered(channel_url, cwd)
        _run(add_arguments(name, version), cwd=cwd)
        _run(["install"], cwd=cwd)
    except Exception:
        _restore(cwd, snapshot)
        raise
    diff = _diff_or_none(before, _try_snapshot(cwd))
    logger.info(f"installed plugin '{spec}' from {channel_url}")
    return EnvChangeResult(
        name=name,
        diff=diff,
        requires_relaunch=diff is None or not diff.is_pure_addition,
    )


def upgrade_package(
    name, channel_url=PLUGIN_CHANNEL_URL, *, cwd=None
) -> EnvChangeResult:
    """Upgrade a plugin to the latest channel version via a full
    remove + add cycle. Thin wrapper over :func:`reinstall_from_channel`."""
    return reinstall_from_channel(name, channel_url, cwd=cwd)


def reinstall_from_channel(
    name, channel_url=PLUGIN_CHANNEL_URL, *, cwd=None, version=None
) -> EnvChangeResult:
    """Replace an installed package: `pixi remove <name>` then `pixi add`
    (pinned when ``version`` is given) then `pixi install`.

    A full remove + add rather than an in-place `pixi add <name>==<version>`
    so NOTHING of the old build survives on disk — stale ``__pycache__`` or
    leftover dist-info from an in-place transaction can hand the import
    system old code under the new version's name.

    The env is snapshotted BEFORE the remove and diffed against the state
    after the add — never against the post-remove trough, where a plugin-only
    dependency that left and came back at a different version would look like
    a harmless addition while its old version is still imported.

    Rolls back pyproject + lock on failure and best-effort re-materializes
    the env, so a failed reinstall does not leave the removed state on disk."""
    cwd = Path(cwd or WORKSPACE_DIR)
    snapshot = _snapshot(cwd)
    before = _try_snapshot(cwd)
    spec = f"{name}=={version}" if version else name
    try:
        _run(["remove", name], cwd=cwd)
        _ensure_channel_registered(channel_url, cwd)
        _run(add_arguments(name, version), cwd=cwd)
        _run(["install"], cwd=cwd)
    except Exception:
        _restore(cwd, snapshot)
        try:
            _run(["install"], cwd=cwd)
        except InstallError as e:
            logger.warning(
                f"could not re-materialize the env after a failed reinstall "
                f"of '{name}': {e}"
            )
        raise
    diff = _diff_or_none(before, _try_snapshot(cwd))
    logger.info(f"reinstalled plugin '{spec}' from {channel_url}")
    return EnvChangeResult(
        name=name,
        diff=diff,
        requires_relaunch=diff is None or not diff.is_pure_addition,
    )


def _parse_search_json(stdout: str) -> list[dict]:
    """Parse `pixi search --json` stdout (which may be preceded by warning
    lines) into a flat list of package dicts across all subdirs."""
    start = stdout.find("{")
    if start == -1:
        raise InstallError("no JSON object in pixi search output")
    try:
        data = json.loads(stdout[start:])
    except ValueError as e:
        raise InstallError(f"could not parse pixi search JSON: {e}") from e
    packages = []
    for subdir_packages in data.values():
        if isinstance(subdir_packages, list):
            packages.extend(subdir_packages)
    return packages


def _parse_list_json(stdout: str) -> list[dict]:
    """Parse `pixi list --json` stdout (which may be preceded by warning
    lines) into the package record list."""
    start = stdout.find("[")
    if start == -1:
        raise InstallError("no JSON array in pixi list output")
    try:
        return json.loads(stdout[start:])
    except ValueError as e:
        raise InstallError(f"could not parse pixi list JSON: {e}") from e


def env_snapshot(*, cwd=None) -> dict:
    """{name: (version, build, kind)} for every package in the workspace env.

    `pixi list` defaults to the platform best matching this machine — the
    same platform, and the same prefix, the running interpreter uses."""
    proc = _run(["list", "--json"], cwd=cwd)
    return {
        r["name"]: (r["version"], r["build"], r["kind"])
        for r in _parse_list_json(proc.stdout)
    }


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


def search_channel(channel_url: str = PLUGIN_CHANNEL_URL, *, cwd=None) -> list[dict]:
    """Run `pixi search "*" -c <channel_url> --json`, parse + flatten the
    result, write it to the app-data cache, and return the package list.
    Raises InstallError on subprocess or parse failure."""
    proc = _run(["search", "*", "-c", channel_url, "--json"], cwd=cwd)
    packages = _parse_search_json(proc.stdout)
    paths.plugin_index_file().write_text(json.dumps(packages), encoding="utf-8")
    return packages


def read_cached_index() -> list[dict]:
    """Return the last cached channel package list, or [] if absent/unreadable."""
    fp = paths.plugin_index_file()
    if not fp.exists():
        return []
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning(f"could not read cached plugin index: {e}")
        return []


def installed_plugin_dists() -> dict[str, str]:
    """{distribution name: version} for every installed distribution that
    exposes a ``microdrop.plugins`` entry point — i.e. every installed
    MicroDrop plugin package. Dist names match channel package names
    (e.g. heater-microdrop-plugin)."""
    dists = {}
    for dist in importlib.metadata.distributions():
        if not any(ep.group == ENTRY_POINT_GROUP for ep in dist.entry_points):
            continue
        name = dist.metadata["Name"] if dist.metadata else None
        if name:
            dists[name] = dist.version
    return dists


#: Project-URL labels we surface as a plugin's "Documentation" link, in
#: preference order: a dedicated docs site if the package declares one, else
#: its homepage (repo landing page). Matched case-insensitively against the
#: labels in the installed distribution's core metadata (PEP 621
#: `[project.urls]` -> `Project-URL: <label>, <url>`).
DOCUMENTATION_URL_LABELS = ("documentation", "homepage")


def documentation_url(dist_name) -> str:
    """The best documentation link for an installed distribution, or "" if it
    declares none. Reads the standard `Project-URL` metadata (populated from
    `[project.urls]`), preferring a Documentation URL and falling back to the
    Homepage — so no MicroDrop-specific manifest field is needed and the same
    data serves PyPI, IDEs, and other package managers."""
    try:
        metadata = importlib.metadata.metadata(dist_name)
    except importlib.metadata.PackageNotFoundError:
        return ""
    urls = {}
    for entry in metadata.get_all("Project-URL") or ():
        label, _, url = entry.partition(",")
        urls[label.strip().lower()] = url.strip()
    for label in DOCUMENTATION_URL_LABELS:
        if urls.get(label):
            return urls[label]
    # Legacy core-metadata field, emitted by older tools for Homepage.
    return (metadata.get("Home-page") or "").strip()


def uninstall_package(name, *, cwd=None, keep=None) -> EnvChangeResult:
    """`pixi remove <name>` + `pixi install`. When ``keep``
    (``{name: version}``) is non-empty, registers the plugin channel and pins
    each kept package into top-level dependencies before removing ``name``,
    rolling back the manifest and lock on failure.

    Raises InstallError on failure — swallowing it made a failed removal
    indistinguishable from a successful one that merely needs a relaunch, so
    the UI reported "Uninstalled X." for a package still on disk. InstallError
    names the failing pixi command, and the controllers' on_error path surfaces
    it in an error dialog."""
    cwd = Path(cwd or WORKSPACE_DIR)
    before = _try_snapshot(cwd)

    if keep:
        snapshot = _snapshot(cwd)

        try:
            _ensure_channel_registered(PLUGIN_CHANNEL_URL, cwd)

            for dep_name, dep_version in keep.items():
                _run(add_arguments(dep_name, dep_version or None), cwd=cwd)

            _run(["remove", name], cwd=cwd)
            _run(["install"], cwd=cwd)
        except Exception:
            _restore(cwd, snapshot)

            try:
                _run(["install"], cwd=cwd)
            except InstallError as e:
                logger.warning(
                    f"could not re-materialize the env after a failed uninstall "
                    f"of '{name}': {e}"
                )

            raise
    else:
        _run(["remove", name], cwd=cwd)
        _run(["install"], cwd=cwd)

    diff = _diff_or_none(before, _try_snapshot(cwd))

    return EnvChangeResult(
        name=name, diff=diff, requires_relaunch=diff is None or not diff.is_pure_removal
    )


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
            deps.add(_normalized_name(tokens[0]))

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

        if len(parts) != 3 or _normalized_name(parts[0]) not in wanted_norms:
            continue

        entry = _conda_meta_entry(path)

        if entry is None:
            return None

        conda_name, version, deps = entry
        meta[_normalized_name(conda_name)] = (conda_name, version, deps)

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


def removable_plugin_dependencies(name, prefix=sys.prefix, workspace=WORKSPACE_DIR):
    """Return ``{conda_name: version}`` of installed plugin packages that pixi
    would remove alongside ``name``, ordered with dependents before their
    dependencies.

    Excludes any dependency declared by ``workspace``'s manifest (top-level or
    in a feature of the running environment) or still needed by another
    installed plugin outside the removed set."""
    plugin_norms = {_normalized_name(dist) for dist in installed_plugin_dists()}
    target = _normalized_name(name)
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
        top_level = {_normalized_name(dep) for dep in declared_dependencies(workspace)}
    except InstallError as e:
        logger.warning(f"could not read declared dependencies for '{name}': {e}")
        top_level = set()

    declared = {
        norm
        for norm in reachable
        if norm in top_level or declaring_feature(meta[norm][0], workspace) is not None
    }
    outside = installed_in_meta - {target} - reachable
    kept = _reachable_nodes(outside | declared, graph, exclude={target})
    removable = reachable - kept

    if not removable:
        return {}

    return _ordered_dependencies(removable, graph, meta)


def _normalized_name(name):
    """``name`` in PEP 503 normal form, so a conda package name matches its
    Python distribution name (``heater-microdrop-plugin`` and
    ``heater_microdrop_plugin`` are one package)."""
    return re.sub(r"[-_.]+", "-", name).lower()


def _read_pixi_manifest(workspace):
    """Return the parsed pixi table from ``workspace`` (``pixi.toml`` root or
    ``pyproject.toml`` ``[tool.pixi]``). Raises InstallError when unreadable."""
    workspace = Path(workspace)
    pixi_toml = workspace / "pixi.toml"

    try:
        if pixi_toml.exists():
            return tomllib.loads(pixi_toml.read_text(encoding="utf-8"))

        pyproject = tomllib.loads(
            (workspace / "pyproject.toml").read_text(encoding="utf-8")
        )
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise InstallError(
            f"could not read the pixi manifest in {workspace}: {e}"
        ) from e

    return pyproject.get("tool", {}).get("pixi", {})


def declared_dependencies(workspace=WORKSPACE_DIR):
    """{name: spec} of the workspace manifest's top-level conda dependencies
    — the table an unfeatured `pixi add` writes to, so the record of external
    plugins installed from the channel (excluding plugins declared under
    launcher features). Raises InstallError when the manifest cannot be read."""
    return _read_pixi_manifest(workspace).get("dependencies", {})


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


def declaring_feature(name, workspace=WORKSPACE_DIR):
    """The first feature of the running pixi environment declaring ``name`` in
    ``workspace``'s manifest, or None when ``name`` is in the top-level
    dependencies, no pixi environment is active, the environment is absent or
    does not declare ``name`` in any of its features, or the manifest cannot be
    read."""
    try:
        manifest = _read_pixi_manifest(workspace)
    except InstallError as e:
        logger.warning(f"could not look up declaring feature for '{name}': {e}")

        return None

    target = _normalized_name(name)

    if any(_normalized_name(dep) == target for dep in manifest.get("dependencies", {})):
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
            _normalized_name(dep) == target
            for dep in feature_table.get("dependencies", {})
        ):
            return feature_name

    return None


def _pinned_version(spec):
    """The version an install pinned (``==<version>``, as
    ``install_from_channel`` records it), or "" for a range."""
    if isinstance(spec, dict):
        spec = spec.get("version", "")

    spec = str(spec).strip()

    if spec.startswith("==") and "," not in spec:
        return spec[2:].strip()

    return ""


def installed_external_plugins(workspace=WORKSPACE_DIR):
    """The ExternalPlugins installed into ``workspace`` from the channel, in
    manifest order: installed plugin distributions
    (``installed_plugin_dists``) that the manifest's top-level dependencies
    declare. Plugins the launcher ships in its own features are not
    external, so they are left out. Raises InstallError when the manifest
    cannot be read."""
    installed = {_normalized_name(name) for name in installed_plugin_dists()}
    plugins = []

    for name, spec in declared_dependencies(workspace).items():
        if _normalized_name(name) not in installed:
            continue

        plugins.append(
            ExternalPlugin(
                name=name, version=_pinned_version(spec), channel=PLUGIN_CHANNEL_URL
            )
        )

    return plugins


@provides(IExternalPluginsProvider)
class ExternalPluginsProvider(HasTraits):
    """The plugins an environment update must re-add, and how — the same
    channel registration and ``pixi add`` an install from the channel runs."""

    def installed_external_plugins(self, workspace):
        """``installed_external_plugins``, failing as the interface says."""
        try:
            return installed_external_plugins(workspace)
        except InstallError as e:
            raise EnvironmentUpdateError(
                f"Could not tell which plugins are installed: {e}"
            ) from e

    def reinstall_arguments(self, plugin):
        """Register the plugin's channel, then add it as it was installed."""
        return [
            channel_add_arguments(plugin.channel),
            add_arguments(plugin.name, plugin.version or None),
        ]
