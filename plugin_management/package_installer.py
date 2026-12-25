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
import tomllib
from dataclasses import dataclass
from pathlib import Path

# Microdrop package imports.
from plugin_management import channels
from plugin_management.consts import (
    CHANNEL_ADDRESS_HINT,
    ENTRY_POINT_GROUP,
    PLUGIN_CHANNEL_URL,
)

# Microdrop utils imports.
from microdrop_utils.plugin_sources import (
    ProvenanceError,
    channel_url_carries_credentials,
)
from microdrop_utils.plugin_sources import (
    installed_package_channels as _shared_installed_package_channels,
)

# Local imports.
from . import env_snapshot
from .errors import ChannelAccessError, ChannelNotFoundError, InstallError
from .plugin_dependencies import (
    WORKSPACE_DIR,
    normalize_package_name,
    read_pixi_manifest,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


@dataclass
class EnvChangeResult:
    """The outcome of an env-mutating pixi command.

    ``diff`` is None when the environment could not be snapshotted; callers
    must treat that as 'unknown' and relaunch."""

    name: str
    diff: "env_snapshot.EnvDiff | None"
    requires_relaunch: bool


def pixi_executable():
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


def _access_error_message(status, channel_url):
    """User-facing message for a refused private-channel request, naming the
    channel and how to sign in again."""
    host = channels.channel_host(channel_url)
    name = channels.channel_name(channel_url)

    if host and name:
        return (
            f"{host} refused the saved sign-in for the {name} channel. "
            "Open Tools > Manage Plugins > Browse Plugins…, "
            f"choose the {name} tab and sign in, "
            f"then try again."
        )

    if host:
        return (
            f"{host} refused the saved sign-in (HTTP {status}). "
            "Open Tools > Manage Plugins > Browse Plugins…, "
            "choose the channel's tab and sign in, "
            f"then try again."
        )

    return (
        f"Access to the channel was refused (HTTP {status}). "
        "Open Tools > Manage Plugins > Browse Plugins…, "
        "choose the channel's tab and sign in, "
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
        if not channel_url_carries_credentials(url)
        and channels.normalize_channel_url(url) != public
    ]

    if extra_channel_url and not channel_url_carries_credentials(extra_channel_url):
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
    if channel_url_carries_credentials(channel_url):
        return f"No channel found at the supplied address. {CHANNEL_ADDRESS_HINT}"

    url = channels.normalize_channel_url(channel_url)

    return f"No channel found at {url}. {CHANNEL_ADDRESS_HINT}"


#: Placeholder replacing redacted secrets and temporary auth paths in pixi output.
_REDACTED = "***"

_AUTH_PATTERNS = (
    (
        re.compile(r"(Authorization:\s*(?:Bearer|Basic|Token)\s+)\S+", re.IGNORECASE),
        rf"\1{_REDACTED}",
    ),
    (re.compile(r"(Bearer\s+)\S+", re.IGNORECASE), rf"\1{_REDACTED}"),
    (re.compile(r"(https?://)[^/\s:@]+:[^/\s@]+@"), rf"\1{_REDACTED}@"),
    (re.compile(r"(--token(?:=|\s+))\S+"), rf"\1{_REDACTED}"),
)


def _collect_json_strings(value, out):
    """Collect leaf string values from a JSON structure (e.g. auth.json)."""
    if isinstance(value, str):
        if value:
            out.add(value)
    elif isinstance(value, dict):
        for v in value.values():
            _collect_json_strings(v, out)
    elif isinstance(value, list):
        for item in value:
            _collect_json_strings(item, out)


def _redact_output(text, env=None):
    """Scrub tokens, credentials, and temporary auth paths from pixi output."""
    if not text:
        return text

    secrets = set()
    auth_file = env.get("RATTLER_AUTH_FILE") if isinstance(env, dict) else None

    if auth_file:
        auth_path = Path(auth_file)
        secrets.update(
            {
                str(auth_path),
                auth_path.as_posix(),
                str(auth_path.parent),
                auth_path.parent.as_posix(),
            }
        )

        if auth_path.is_file():
            try:
                _collect_json_strings(
                    json.loads(auth_path.read_text(encoding="utf-8")), secrets
                )
            except (OSError, ValueError):
                # Best effort: unreadable auth file still has its path redacted.
                pass

    for secret in sorted(secrets, key=len, reverse=True):
        if secret:
            text = text.replace(secret, _REDACTED)

    for pattern, replacement in _AUTH_PATTERNS:
        text = pattern.sub(replacement, text)

    return text


class _ChannelAlreadyRegistered(InstallError):
    """Pixi reported that the channel is already in the manifest."""


def _run(args, *, cwd=None, env=None, channel_url=None):
    try:
        proc = subprocess.run(
            [pixi_executable(), *args],
            cwd=str(cwd or WORKSPACE_DIR),
            env=env,
            capture_output=True,
            text=True,
        )

    except OSError:
        raise InstallError(f"pixi {args[0]} could not run") from None

    if proc.returncode != 0:
        output = proc.stderr.strip() or proc.stdout.strip()
        status = channels.channel_access_status(output)

        if status in (401, 403):
            matched_channel = _matching_private_channel(
                output, extra_channel_url=channel_url
            )

            if matched_channel is not None:
                logger.warning(f"pixi {args[0]} refused access (HTTP {status})")

                raise ChannelAccessError(
                    _access_error_message(status, matched_channel), status
                )

        if status == 404 and args[0] == "search" and channel_url:
            raise ChannelNotFoundError(_not_found_message(channel_url))

        if args[:3] == ["workspace", "channel", "add"] and "already" in output.lower():
            raise _ChannelAlreadyRegistered(
                f"pixi workspace channel add failed (exit {proc.returncode})"
            )

        detail = f"HTTP {status}" if status else f"exit {proc.returncode}"
        redacted = _redact_output(output, env=env)

        # The solver's own explanation is the only actionable detail of a
        # failed install, so it reaches the dialog once scrubbed of secrets.
        raise InstallError(f"pixi {args[0]} failed ({detail}): {redacted}")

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


def _prefs_filename(preferences):
    """Return the backing file path of a preferences helper, or None."""
    return getattr(getattr(preferences, "preferences", None), "filename", None)


def _fresh_channel_preferences(preferences=None):
    """Load a fresh ``PluginChannelsPreferences`` from disk (same file as
    ``preferences`` when given, else the default channels file)."""
    filename = _prefs_filename(preferences)

    if filename:
        return channels.plugin_channels_preferences(filename)

    return channels.plugin_channels_preferences()


def _update_channels_added_to_manifest(transform, *, preferences=None, action="update"):
    """Freshly read, modify, and flush ``channels_added_to_manifest``.

    Always re-reads from disk right before writing so keys changed elsewhere
    (such as Browse tabs added during a slow pixi call) are never overwritten.
    """
    prefs = _fresh_channel_preferences(preferences)
    recorded = getattr(prefs, "channels_added_to_manifest", None)

    if recorded is None:
        return

    current = list(recorded)
    updated = transform(current)

    if updated == current:
        return

    prefs.channels_added_to_manifest = updated
    backing = getattr(prefs, "preferences", None)

    if backing is None:
        return

    try:
        backing.flush()
    except OSError as e:
        logger.warning(f"could not {action}: {e}")


def _record_channel_added_to_manifest(channel_url, preferences=None):
    """Remember ``channel_url`` in preferences as a channel MicroDrop added
    to the workspace manifest. Best effort: failures are only logged."""
    normalized = channels.normalize_channel_url(channel_url)

    if normalized == channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
        return

    _update_channels_added_to_manifest(
        lambda recorded: (
            recorded if normalized in recorded else [*recorded, normalized]
        ),
        preferences=preferences,
        action=f"record added channel {normalized}",
    )


def _forget_channel_added_to_manifest(channel_url, preferences=None):
    """Drop ``channel_url`` from the preferences record of manifest channels
    MicroDrop added. Best effort: failures are only logged."""
    normalized = channels.normalize_channel_url(channel_url)

    _update_channels_added_to_manifest(
        lambda recorded: [u for u in recorded if u != normalized],
        preferences=preferences,
        action=f"clear removed channel {normalized}",
    )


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
    except _ChannelAlreadyRegistered:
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
    before = env_snapshot._try_snapshot(cwd)
    spec = f"{name}=={version}" if version else name
    try:
        _ensure_channel_registered(channel_url, cwd)
        _run(add_arguments(name, version, channel_url), cwd=cwd)
        _run(["install"], cwd=cwd)
    except Exception:
        _restore(cwd, snapshot)

        raise
    diff = env_snapshot._diff_or_none(before, env_snapshot._try_snapshot(cwd))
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
    before = env_snapshot._try_snapshot(cwd)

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
        after = env_snapshot._try_snapshot(cwd)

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
    diff = env_snapshot._diff_or_none(before, after)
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
    except ValueError:
        raise InstallError("could not parse pixi search JSON") from None
    packages = []
    for subdir_packages in data.values():
        if isinstance(subdir_packages, list):
            packages.extend(subdir_packages)
    return packages


def search_channel(
    channel_url: str = PLUGIN_CHANNEL_URL, *, cwd=None, env=None
) -> list[dict]:
    """Run `pixi search "*" -c <channel_url> --json`, parse + flatten the
    result, write it to the channel's app-data cache, and return the package
    list. Raises ChannelAccessError when the channel answered 401/403,
    ChannelNotFoundError when it answered 404, InstallError on any other
    subprocess or parse failure."""
    proc = _run(
        ["search", "*", "-c", channel_url, "--json"],
        cwd=cwd,
        env=env,
        channel_url=channel_url,
    )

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
    before = env_snapshot._try_snapshot(cwd)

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
    diff = env_snapshot._diff_or_none(before, env_snapshot._try_snapshot(cwd))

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


def installed_package_channels(cwd=None, *, strict=False):
    """{name: channel URL} of every conda package in the environment, read
    from ``conda-meta/*.json``. When ``strict`` is True, any unreadable,
    malformed, or ambiguous record raises InstallError."""
    try:
        return _shared_installed_package_channels(
            env_snapshot._env_prefix(cwd), strict=strict
        )

    except ProvenanceError as error:
        raise InstallError(str(error)) from error


def _package_sources(cwd=None):
    """The channel URLs of every conda package in the environment —
    dependencies included, not only the ones the manifest names."""
    return set(installed_package_channels(cwd, strict=True).values())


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
    """`pixi workspace channel remove` a non-public channel MicroDrop added
    that no installed package comes from any more — a dependency of another
    plugin counts. Also drops its kept cache file if the channel is no longer
    saved. Best effort: a failure is only logged."""
    channel_url = channels.normalize_channel_url(channel_url)

    if channel_url == channels.normalize_channel_url(PLUGIN_CHANNEL_URL):
        return

    prefs = _fresh_channel_preferences(preferences)
    recorded = {
        channels.normalize_channel_url(u)
        for u in (getattr(prefs, "channels_added_to_manifest", None) or ())
    }

    if channel_url not in recorded:
        return

    try:
        if channel_url in _package_sources(cwd):
            return

        _delete_removed_channel_cache(channel_url, preferences=prefs)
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
    prefs = _fresh_channel_preferences(preferences)
    recorded = list(getattr(prefs, "channels_added_to_manifest", None) or [])

    if not recorded:
        return

    cwd = Path(cwd or WORKSPACE_DIR)
    skip = {channels.normalize_channel_url(u) for u in exclude}
    manifest = _manifest_channels(cwd)

    try:
        in_use = _package_sources(cwd)
    except InstallError as e:
        logger.warning(f"could not inspect installed channels for cleanup: {e}")

        return

    stale_missing = []

    for url in recorded:
        normalized = channels.normalize_channel_url(url)

        if normalized in skip:
            continue

        if manifest is not None and normalized not in manifest:
            stale_missing.append(normalized)
            continue

        saved_tabs = {
            channels.normalize_channel_url(u)
            for u in _fresh_channel_preferences(preferences).channel_urls
        }

        if normalized in saved_tabs or normalized in in_use:
            continue

        _remove_channel_if_unused(normalized, cwd, preferences=preferences)

    if stale_missing:
        missing = set(stale_missing)
        _update_channels_added_to_manifest(
            lambda current: [
                u for u in current if channels.normalize_channel_url(u) not in missing
            ],
            preferences=preferences,
            action="clear already-removed channels",
        )
