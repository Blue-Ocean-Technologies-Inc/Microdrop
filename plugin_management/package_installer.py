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
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from email.parser import HeaderParser
from pathlib import Path

# Microdrop package imports.
from plugin_management import channels
from plugin_management.consts import (
    CHANNEL_ADDRESS_HINT,
    ENTRY_POINT_GROUP,
    PLUGIN_CHANNEL_URL,
)

# Local imports.
from .plugin_dependencies import (
    WORKSPACE_DIR,
    normalize_package_name,
    read_pixi_manifest,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class InstallError(Exception):
    """A pixi command failed or a channel package could not be installed."""


class ChannelAccessError(InstallError):
    """The channel refused the request with HTTP ``status`` (401 or 403):
    it is private and needs a sign-in."""

    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


class ChannelNotFoundError(InstallError):
    """Listing the channel answered HTTP 404: nothing is at its address,
    so signing in cannot help."""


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
        """True when packages were only REMOVED. Safe once the affected
        groups are disabled (the target beforehand, removed dependency
        groups afterwards)."""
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


def _access_error_message(output, status, channel_url=None):
    """User-facing message for a refused private-channel request, naming the
    channel and how to sign in again."""
    host = (
        channels.channel_host(channel_url)
        if channel_url
        else channels.channel_access_host(output)
    )
    name = channels.channel_name(channel_url) if channel_url else ""

    if host and name:
        return (
            f"{host} refused the saved sign-in for the {name} channel. "
            f"Open Manage Plugins > Install, choose the {name} tab and sign in, "
            f"then try again."
        )

    if host:
        return (
            f"{host} refused the saved sign-in (HTTP {status}). "
            f"Open Manage Plugins > Install, choose the channel's tab and sign in, "
            f"then try again."
        )

    return (
        f"Access to the channel was refused (HTTP {status}). "
        "Open Manage Plugins > Install, choose the channel's tab and sign in, "
        "then try again."
    )


def _matching_private_channel(output, extra_channel_url=None):
    """Return the known non-public channel URL whose host refused ``output``,
    or None when the refusing host does not belong to any private channel."""
    refusing_host = channels.channel_access_host(output)

    if not refusing_host:
        return None

    public = channels.normalize_channel_url(PLUGIN_CHANNEL_URL)
    candidates = [
        url
        for url in known_channel_urls()
        if channels.normalize_channel_url(url) != public
    ]

    if extra_channel_url:
        normalized_extra = channels.normalize_channel_url(extra_channel_url)

        if normalized_extra != public and normalized_extra not in candidates:
            candidates.append(normalized_extra)

    if not candidates:
        return None

    refusing_url = channels.channel_access_url(output)
    normalized_refusing = (
        channels.normalize_channel_url(refusing_url) if refusing_url else ""
    )

    if normalized_refusing == public or normalized_refusing.startswith(f"{public}/"):
        return None

    for candidate in candidates:
        if normalized_refusing == candidate or normalized_refusing.startswith(
            f"{candidate}/"
        ):
            return candidate

    for candidate in candidates:
        if channels.channel_host(candidate) == refusing_host:
            return candidate

    return None


def _not_found_message(channel_url):
    """User-facing message for a channel address that answered 404."""
    return f"No channel found at {channel_url}. {CHANNEL_ADDRESS_HINT}"


def _run(args, *, cwd=None, env=None, channel_url=None):
    try:
        proc = subprocess.run(
            [_pixi_executable(), *args],
            cwd=str(cwd or WORKSPACE_DIR),
            env=env,
            capture_output=True,
            text=True,
        )

    except OSError as e:
        raise InstallError(f"`pixi {' '.join(args)}` could not run: {e}") from e

    if proc.returncode != 0:
        output = proc.stderr.strip() or proc.stdout.strip()
        status = channels.channel_access_status(output)

        if status in (401, 403):
            matched_channel = _matching_private_channel(
                output, extra_channel_url=channel_url
            )

            if matched_channel is not None:
                logger.warning(
                    f"`pixi {' '.join(args)}` refused access (HTTP {status}): {output}"
                )

                raise ChannelAccessError(
                    _access_error_message(output, status, matched_channel), status
                )

        raise InstallError(
            f"`pixi {' '.join(args)}` failed (exit {proc.returncode}): {output}"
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


def channel_add_arguments(channel_url):
    """The pixi arguments registering ``channel_url`` with the workspace."""
    # Added channels must stay appended (lowest priority, never --prepend)
    # so the built-in channels win unpinned installs.
    return ["workspace", "channel", "add", channel_url]


def add_arguments(name, version=None, channel_url=None):
    """The pixi arguments adding ``name``, pinned to ``version`` when given
    and to ``channel_url`` when it is not the public channel."""
    spec = f"{name}=={version}" if version else name

    if channel_url:
        normalized = channels.normalize_channel_url(channel_url)

        if normalized != channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
            spec = f"{normalized}::{spec}"

    return ["add", spec]


def _manifest_channels(cwd):
    """Normalised channel URLs listed in ``cwd``'s pixi manifest, or None
    when the manifest cannot be read."""
    try:
        manifest = read_pixi_manifest(cwd or WORKSPACE_DIR)
    except (OSError, tomllib.TOMLDecodeError):
        return None

    workspace = manifest.get("workspace") or manifest.get("project") or {}
    raw_channels = workspace.get("channels")

    if not isinstance(raw_channels, list):
        return set()

    result = set()

    for entry in raw_channels:
        raw = entry.get("channel") if isinstance(entry, dict) else entry

        if isinstance(raw, str) and raw.strip():
            result.add(channels.normalize_channel_url(raw))

    return result


def _record_channel_added_to_manifest(channel_url):
    """Remember ``channel_url`` in preferences as a channel MicroDrop added
    to the workspace manifest. Best effort: failures are only logged."""
    normalized = channels.normalize_channel_url(channel_url)

    if normalized == channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
        return

    prefs = channels.plugin_channels_preferences()
    recorded = getattr(prefs, "channels_added_to_manifest", None)

    if recorded is None or normalized in recorded:
        return

    prefs.channels_added_to_manifest = [*recorded, normalized]

    try:
        prefs.preferences.flush()
    except OSError as e:
        logger.warning(f"could not record added channel {normalized}: {e}")


def _forget_channel_added_to_manifest(channel_url, preferences=None):
    """Drop ``channel_url`` from the preferences record of manifest channels
    MicroDrop added. Best effort: failures are only logged."""
    normalized = channels.normalize_channel_url(channel_url)
    prefs = preferences or channels.plugin_channels_preferences()
    recorded = getattr(prefs, "channels_added_to_manifest", None)

    if not recorded or normalized not in recorded:
        return

    prefs.channels_added_to_manifest = [u for u in recorded if u != normalized]

    try:
        prefs.preferences.flush()
    except OSError as e:
        logger.warning(f"could not clear removed channel {normalized}: {e}")


def _ensure_channel_registered(channel_url, cwd):
    """`pixi workspace channel add <url>` when ``channel_url`` is absent from
    the workspace manifest; tolerate an already-registered channel, and fall
    back to running the add when the manifest cannot be read."""
    registered = _manifest_channels(cwd)
    normalized = channels.normalize_channel_url(channel_url)

    if registered is not None and normalized in registered:
        return

    try:
        _run(channel_add_arguments(channel_url), cwd=cwd)
    except InstallError as e:
        if "already" not in str(e).lower():
            raise

        return

    _record_channel_added_to_manifest(normalized)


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
        _run(add_arguments(name, version, channel_url), cwd=cwd)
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


def upgrade_package(name, channel_url=None, *, cwd=None) -> EnvChangeResult:
    """Upgrade a plugin to the latest channel version. Thin wrapper over
    :func:`reinstall_from_channel`."""
    return reinstall_from_channel(name, channel_url, cwd=cwd)


def _snapshot_version(snapshot, target):
    """Return the version of ``target`` (normalised) in ``snapshot``, or None."""
    for pkg, rec in snapshot.items():
        if normalize_package_name(pkg) == target:
            return rec[0]

    return None


def reinstall_from_channel(
    name, channel_url=None, *, cwd=None, version=None
) -> EnvChangeResult:
    """Replace an installed package, then `pixi install`.

    A package the manifest's top-level dependencies declare gets
    `pixi remove <name>` then `pixi add` (pinned when ``version`` is given):
    a full remove + add rather than an in-place `pixi add <name>==<version>`
    so NOTHING of the old build survives on disk — stale ``__pycache__`` or
    leftover dist-info from an in-place transaction can hand the import
    system old code under the new version's name.

    A package the top level does not declare — pulled in by another plugin,
    or declared only under a launcher feature — cannot be removed on its
    own: `pixi remove` refuses it. It is moved in place instead: `pixi add
    <name>==<version>` for a chosen version, else `pixi update <name>`, which
    leaves the manifest alone so the package still leaves with whatever
    pulled it in. A chosen version of an undeclared package leaves a top-level
    ``==`` pin in the manifest, so it is no longer removed with the plugin
    that pulled it in.

    The env is snapshotted BEFORE the remove and diffed against the state
    after the add — never against the post-remove trough, where a plugin-only
    dependency that left and came back at a different version would look like
    a harmless addition while its old version is still imported.

    Rolls back pyproject + lock on failure and best-effort re-materializes
    the env, so a failed reinstall does not leave the removed state on disk.

    ``channel_url`` None means the channel the package was installed from
    (:func:`plugin_channel`)."""
    cwd = Path(cwd or WORKSPACE_DIR)
    pkg_name = name

    if not channel_url:
        try:
            installed_channels = installed_package_channels(cwd)
        except InstallError as e:
            logger.warning(f"could not tell which channel '{name}' came from: {e}")
            installed_channels = {}

        pkg_name = _conda_package_name(name, installed_channels)
        channel_url = installed_channels.get(pkg_name, PLUGIN_CHANNEL_URL)

    target = normalize_package_name(pkg_name)
    is_declared = target in {
        normalize_package_name(dep) for dep in declared_dependencies(cwd)
    }

    snapshot = _snapshot(cwd)
    before = _try_snapshot(cwd)

    if before:
        pkg_name = _conda_package_name(pkg_name, before)

    spec = f"{pkg_name}=={version}" if version else pkg_name

    try:
        if is_declared:
            _run(["remove", pkg_name], cwd=cwd)

        _ensure_channel_registered(channel_url, cwd)

        if is_declared or version:
            _run(add_arguments(pkg_name, version, channel_url), cwd=cwd)
        else:
            _run(["update", pkg_name], cwd=cwd)
        _run(["install"], cwd=cwd)
        after = _try_snapshot(cwd)

        if not is_declared and not version and before is not None and after is not None:
            old_version = _snapshot_version(before, target)
            new_version = _snapshot_version(after, target)

            if old_version is not None and old_version == new_version:
                raise InstallError(
                    f"'{name}' is already at the newest version ({old_version}) "
                    f"its dependencies allow"
                )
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
    diff = _diff_or_none(before, after)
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


def _read_conda_meta(cwd=None):
    """Read every package JSON record in the environment's ``conda-meta``.

    Raises InstallError when the directory is missing or unreadable;
    malformed individual files are skipped with a warning."""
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
            continue

        if isinstance(data, dict) and data.get("name"):
            records.append(data)

    return records


def _read_pypi_dist_info(cwd=None):
    """{normalized_name: version} for non-conda ``*.dist-info`` directories in
    the environment's ``site-packages``.

    Skips distributions whose ``INSTALLER`` file says ``conda``. Raises
    InstallError when ``site-packages`` is missing/unreadable or any dist-info
    record cannot be read so the caller treats the snapshot as unknown."""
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
        for r in _read_conda_meta(cwd)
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


def search_channel(
    channel_url: str = PLUGIN_CHANNEL_URL, *, cwd=None, env=None
) -> list[dict]:
    """Run `pixi search "*" -c <channel_url> --json`, parse + flatten the
    result, write it to the channel's app-data cache, and return the package
    list. Raises ChannelAccessError when the channel answered 401/403,
    ChannelNotFoundError when it answered 404, InstallError on any other
    subprocess or parse failure."""
    try:
        proc = _run(
            ["search", "*", "-c", channel_url, "--json"],
            cwd=cwd,
            env=env,
            channel_url=channel_url,
        )
    except ChannelAccessError:
        raise
    except InstallError as e:
        if channels.channel_access_status(str(e)) == 404:
            raise ChannelNotFoundError(_not_found_message(channel_url)) from e

        raise

    packages = _parse_search_json(proc.stdout)
    channels.channel_index_file(channel_url).write_text(
        json.dumps(packages), encoding="utf-8"
    )

    return packages


def read_cached_index(channel_url=PLUGIN_CHANNEL_URL) -> list[dict]:
    """Return ``channel_url``'s last cached package list, or [] if
    absent/unreadable."""
    fp = channels.channel_index_file(channel_url)
    if not fp.exists():
        return []
    try:
        return json.loads(fp.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        logger.warning(f"could not read cached plugin index: {e}")
        return []


def _conda_package_name(name, installed):
    """The conda package name in ``installed`` matching ``name`` after PEP 503
    normalisation, or ``name`` when none matches."""
    target = normalize_package_name(name)

    for pkg_name in installed:
        if normalize_package_name(pkg_name) == target:
            return pkg_name

    return name


def known_channel_urls():
    """The public channel's URL, every channel the user added, and every
    channel an installed plugin came from (so removing a channel tab does
    not orphan its installed plugins)."""
    added = channels.plugin_channels_preferences().channel_urls
    plugin_names = {normalize_package_name(name) for name in installed_plugin_dists()}
    installed = []

    if plugin_names:
        try:
            installed = [
                url
                for name, url in installed_package_channels().items()
                if normalize_package_name(name) in plugin_names
            ]
        except InstallError as e:
            logger.warning(f"could not read installed package channels: {e}")

    urls = (
        channels.normalize_channel_url(url)
        for url in (PLUGIN_CHANNEL_URL, *added, *installed)
    )

    return list(dict.fromkeys(urls))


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
    (``{name: version}``) is non-empty, registers each kept package's channel
    and adds it to top-level dependencies with a ``>=<version>`` lower bound
    (or unversioned when its version is empty) before removing ``name``,
    rolling back the manifest and lock on failure.

    Raises InstallError on failure — swallowing it made a failed removal
    indistinguishable from a successful one that merely needs a relaunch, so
    the UI reported "Uninstalled X." for a package still on disk. InstallError
    names the failing pixi command, and the controllers' on_error path surfaces
    it in an error dialog.

    A private channel left without installed packages is dropped from the
    manifest: while listed, every later solve would need its token."""
    cwd = Path(cwd or WORKSPACE_DIR)

    try:
        installed_channels = installed_package_channels(cwd)
    except InstallError as e:
        logger.warning(f"could not tell which channel '{name}' came from: {e}")
        installed_channels = {}

    pkg_name = _conda_package_name(name, installed_channels)
    channel_url = installed_channels.get(pkg_name, PLUGIN_CHANNEL_URL)
    before = _try_snapshot(cwd)

    if keep:
        snapshot = _snapshot(cwd)

        try:
            for dep_name, dep_version in keep.items():
                dep_key = _conda_package_name(dep_name, installed_channels)
                dep_channel = installed_channels.get(dep_key, PLUGIN_CHANNEL_URL)
                _ensure_channel_registered(dep_channel, cwd)
                spec = f"{dep_name}>={dep_version}" if dep_version else dep_name
                normalized = channels.normalize_channel_url(dep_channel)

                if normalized != channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
                    spec = f"{normalized}::{spec}"

                _run(["add", spec], cwd=cwd)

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

    remove_unused_added_channels(cwd, exclude=(channel_url,))
    _remove_channel_if_unused(channel_url, cwd)
    diff = _diff_or_none(before, _try_snapshot(cwd))

    return EnvChangeResult(
        name=name, diff=diff, requires_relaunch=diff is None or not diff.is_pure_removal
    )


def declared_dependencies(workspace=WORKSPACE_DIR):
    """{name: spec} of the workspace manifest's top-level conda dependencies
    — the table an unfeatured `pixi add` writes to, so the record of external
    plugins installed from the channel (excluding plugins declared under
    launcher features). Raises InstallError when the manifest cannot be read."""
    try:
        manifest = read_pixi_manifest(workspace)
    except (OSError, tomllib.TOMLDecodeError) as e:
        raise InstallError(
            f"could not read the pixi manifest in {workspace}: {e}"
        ) from e

    return manifest.get("dependencies", {})


def installed_package_channels(cwd=None):
    """{name: channel URL} of every conda package in the environment, read
    from ``conda-meta/*.json``."""
    result = {}

    for record in _read_conda_meta(cwd):
        channel_url = _record_channel_url(record)

        if channel_url:
            result[record["name"]] = channel_url

    return result


def _package_sources(cwd=None):
    """The channel URLs of every conda package in the environment —
    dependencies included, not only the ones the manifest names."""
    return set(installed_package_channels(cwd).values())


def plugin_channel(name, cwd=None):
    """The channel ``name`` was installed from; the public channel when it
    cannot be told. Falling back is safe: a channel a package came from is
    still registered with the workspace, so `pixi add` finds it there."""
    try:
        installed = installed_package_channels(cwd)
    except InstallError as e:
        logger.warning(f"could not tell which channel '{name}' came from: {e}")

        return PLUGIN_CHANNEL_URL

    target = normalize_package_name(name)

    for pkg_name, url in installed.items():
        if normalize_package_name(pkg_name) == target:
            return url

    return PLUGIN_CHANNEL_URL


def _delete_removed_channel_cache(channel_url, preferences=None):
    """Delete ``channel_url``'s cached index when the channel is no longer in
    the saved channel list. Best effort: failures are only logged."""
    prefs = preferences or channels.plugin_channels_preferences()
    saved = {channels.normalize_channel_url(url) for url in prefs.channel_urls}

    if channel_url in saved:
        return

    try:
        channels.channel_index_file(channel_url).unlink(missing_ok=True)
    except OSError as e:
        logger.warning(f"could not delete the cached list of {channel_url}: {e}")


def _remove_channel_if_unused(channel_url, cwd, *, preferences=None):
    """`pixi workspace channel remove` a non-public channel no installed
    package comes from any more — a dependency of another plugin counts.
    Also drops its kept cache file if the channel is no longer saved.
    Best effort: a failure is only logged."""
    channel_url = channels.normalize_channel_url(channel_url)

    if channel_url == channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
        return

    try:
        if channel_url in _package_sources(cwd):
            return

        _delete_removed_channel_cache(channel_url, preferences=preferences)
        _run(["workspace", "channel", "remove", channel_url], cwd=cwd)

    except InstallError as e:
        logger.warning(f"could not remove the unused channel {channel_url}: {e}")

        return

    _forget_channel_added_to_manifest(channel_url, preferences=preferences)
    logger.info(f"removed the unused channel {channel_url}")


def remove_unused_added_channels(cwd=None, *, exclude=(), preferences=None):
    """Retry removing any channel MicroDrop previously added to the workspace
    manifest that no installed package uses and no saved tab lists. Best
    effort: failures are only logged."""
    prefs = preferences or channels.plugin_channels_preferences()
    recorded = list(getattr(prefs, "channels_added_to_manifest", None) or [])

    if not recorded:
        return

    cwd = Path(cwd or WORKSPACE_DIR)
    skip = {channels.normalize_channel_url(u) for u in exclude}
    saved_tabs = {channels.normalize_channel_url(u) for u in prefs.channel_urls}
    manifest = _manifest_channels(cwd)

    try:
        in_use = _package_sources(cwd)
    except InstallError as e:
        logger.warning(f"could not inspect installed channels for cleanup: {e}")

        return

    for url in recorded:
        normalized = channels.normalize_channel_url(url)

        if normalized in skip:
            continue

        if manifest is not None and normalized not in manifest:
            _forget_channel_added_to_manifest(normalized, preferences=prefs)
            continue

        if normalized in saved_tabs or normalized in in_use:
            continue

        _remove_channel_if_unused(normalized, cwd, preferences=prefs)
