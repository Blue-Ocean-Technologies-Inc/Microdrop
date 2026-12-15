# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Import-free plugin distribution ownership, provenance, and channel URL helpers.

Reads installed ``conda-meta/*.json`` records and distribution metadata/files
without importing any external plugin module. Shared between the backend
``plugin_access_controller``, the frontend ``plugin_management`` package, and
the startup activation gate.
"""

# Standard library imports.
import importlib.metadata as importlib_metadata
import json
import re
import sys
import tomllib
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Entry-point group advertised by MicroDrop plugin packages.
ENTRY_POINT_GROUP = "microdrop.plugins"

#: Manifest filename shipped by MicroDrop plugin packages.
MANIFEST_RESOURCE = "microdrop_plugin.toml"

#: Hostname whose website URLs rewrite to conda channel URLs.
PREFIX_DEV_HOST = "prefix.dev"

#: Built-in public conda channel seeded as public when no observation exists.
DEFAULT_PUBLIC_CHANNEL_URL = "https://prefix.dev/microdrop-plugins"

#: Distributions belonging to the MicroDrop application itself (always exempt).
APP_DIST_NAMES = frozenset({"microdrop-py", "microdrop_py"})

#: Known conda subdir names that may trail a record's ``channel`` URL.
CONDA_SUBDIRS = frozenset(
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

#: The path of a prefix.dev website page of a namespaced channel.
_PREFIX_DEV_WEBSITE_PATH = re.compile(r"^/(?:channels/)?@([^/]+)/([^/]+)(?:/.*)?$")

#: PEP 503 package-name separator run.
_PEP503_RUN = re.compile(r"[-_.]+")


class ProvenanceError(RuntimeError):
    """Raised when strict conda-meta provenance cannot be determined."""


def normalize_package_name(name):
    """PEP 503 normalization for matching conda and Python distribution names."""
    return _PEP503_RUN.sub("-", (name or "").strip()).lower()


def is_app_distribution(dist_name):
    """True when ``dist_name`` is empty or names the MicroDrop app itself."""
    norm = normalize_package_name(dist_name)

    if not norm:
        return True

    return norm in {normalize_package_name(n) for n in APP_DIST_NAMES}


def _with_default_scheme(url):
    """Assume ``https://`` for a host/path typed without a scheme."""
    if "://" in url or "/" not in url or url.startswith("/"):
        return url

    return f"https://{url}"


def channel_url_carries_credentials(url):
    """True when ``url`` has user info or an anaconda-style
    ``/t/<token>/<channel...>`` path — places a secret hides."""
    parts = urlsplit(_with_default_scheme((url or "").strip()))
    segments = [segment for segment in parts.path.split("/") if segment]
    token_path = len(segments) >= 3 and segments[0] == "t"

    return "@" in parts.netloc or token_path


def normalize_channel_url(url):
    """Return ``url`` without surrounding whitespace, query, fragment, or
    trailing slashes, with ``https://`` assumed when omitted and scheme/host
    lowercased. A prefix.dev website page becomes its conda channel URL."""
    parts = urlsplit(_with_default_scheme((url or "").strip()))
    host = parts.netloc.lower()
    path = parts.path.rstrip("/")
    website_page = (
        _PREFIX_DEV_WEBSITE_PATH.match(path) if host == PREFIX_DEV_HOST else None
    )

    if website_page:
        owner, channel = website_page.groups()
        path = f"/{owner}/{channel}"

    return urlunsplit((parts.scheme.lower(), host, path, "", ""))


def channel_name(url):
    """Return the last non-empty path segment of ``url``."""
    segments = [segment for segment in urlsplit(url).path.split("/") if segment]

    return segments[-1] if segments else ""


def channel_host(url):
    """Return the lowercase host under which pixi stores credentials for ``url``."""
    return (urlsplit(url).hostname or "").lower()


def record_channel_url(record):
    """Normalized channel URL from a conda-meta record, or '' when absent or
    carrying embedded credentials."""
    raw = record.get("channel")

    if not raw or not isinstance(raw, str):
        return ""

    if channel_url_carries_credentials(raw):
        logger.warning(
            "ignoring conda-meta channel URL containing embedded credentials"
        )

        return ""

    url = raw.strip().rstrip("/")
    subdir = (record.get("subdir") or "").strip("/")

    if subdir and url.endswith(f"/{subdir}"):
        url = url[: -(len(subdir) + 1)]
    else:
        last_segment = url.rsplit("/", 1)[-1]

        if last_segment in CONDA_SUBDIRS:
            url = url[: -(len(last_segment) + 1)]

    return normalize_channel_url(url)


def conda_meta_dir(env_prefix=None):
    """Return ``conda-meta`` under ``env_prefix`` (default ``sys.prefix``)."""
    prefix = Path(env_prefix) if env_prefix is not None else Path(sys.prefix)

    return prefix / "conda-meta"


def read_conda_meta(env_prefix=None, *, strict=False, package_names=None):
    """Read JSON records in ``conda-meta`` (all, or filtered by ``package_names``).

    Raises ``ProvenanceError`` when the directory is missing/unreadable or,
    with ``strict=True``, when any matching record is unreadable or malformed.
    """
    meta_dir = conda_meta_dir(env_prefix)

    if not meta_dir.is_dir():
        raise ProvenanceError(f"conda-meta directory not found: {meta_dir}")

    try:
        entries = sorted(meta_dir.glob("*.json"))

    except OSError as error:
        raise ProvenanceError(f"could not list {meta_dir}: {error}") from error

    wanted = (
        {normalize_package_name(name) for name in package_names if name}
        if package_names is not None
        else None
    )
    records = []

    for path in entries:
        if wanted is not None:
            parts = path.stem.rsplit("-", 2)

            if len(parts) != 3 or normalize_package_name(parts[0]) not in wanted:
                continue

        try:
            data = json.loads(path.read_text(encoding="utf-8"))

        except (OSError, ValueError) as error:
            logger.warning(f"could not read conda-meta record {path}: {error}")

            if strict:
                raise ProvenanceError(
                    f"could not read conda-meta record {path}: {error}"
                ) from error

            continue

        if isinstance(data, dict) and data.get("name"):
            if wanted is None or normalize_package_name(data["name"]) in wanted:
                records.append(data)
        elif strict:
            logger.warning(f"malformed conda-meta record {path}")

            raise ProvenanceError(f"malformed conda-meta record {path}")

    return records


def installed_package_channels(
    env_prefix=None, *, strict=False, include_unknown=False, package_names=None
):
    """Return ``{package_name: normalized_channel_url}`` from ``conda-meta``
    (every record, or only those of ``package_names``).

    When ``strict=True``, raises ``ProvenanceError`` on unreadable records or
    conflicting channel URLs for the same normalized package name.
    When ``include_unknown=True``, conda-meta records whose channel field is
    missing or empty are included with ``""`` so callers can distinguish a
    conda package with unreadable channel from a non-conda distribution.
    """
    result = {}
    seen_normalized = {}

    for record in read_conda_meta(
        env_prefix, strict=strict, package_names=package_names
    ):
        name = record["name"]
        url = record_channel_url(record)

        if not url and not include_unknown:
            continue

        norm = normalize_package_name(name)
        previous = seen_normalized.get(norm)

        if previous is not None and previous != url:
            if strict:
                raise ProvenanceError(
                    f"ambiguous channel provenance for '{name}': {previous} vs {url}"
                )

            logger.warning(
                f"ambiguous channel provenance for '{name}': {previous} vs {url}"
            )
            result.pop(name, None)

            continue

        seen_normalized[norm] = url
        result[name] = url

    return result


def is_conda_distribution(dist_name, package_channels):
    """True when ``dist_name`` has a conda-meta entry in ``package_channels``."""
    target = normalize_package_name(dist_name)

    if not target or not package_channels:
        return False

    return any(
        normalize_package_name(pkg_name) == target for pkg_name in package_channels
    )


def installed_package_dependencies(
    env_prefix=None, *, package_names=None, strict=False
):
    """Return ``{normalized_pkg_name: set(normalized_dep_names)}`` from
    ``conda-meta`` records."""
    deps_map = {}

    for record in read_conda_meta(
        env_prefix, strict=strict, package_names=package_names
    ):
        norm = normalize_package_name(record["name"])
        raw_depends = record.get("depends") or ()

        if not isinstance(raw_depends, list):
            if strict:
                raise ProvenanceError(f"malformed depends for '{record['name']}'")

            continue

        deps_map[norm] = {
            normalize_package_name(spec.split()[0])
            for spec in raw_depends
            if isinstance(spec, str) and spec.split()
        }

    return deps_map


def resolve_distribution_channel(dist_name, package_channels):
    """Return the normalized channel URL for ``dist_name``, or None if unknown
    or ambiguous. Never falls back to a default/public channel."""
    target = normalize_package_name(dist_name)

    if not target or not package_channels:
        return None

    matched = {
        normalize_channel_url(url)
        for pkg_name, url in package_channels.items()
        if normalize_package_name(pkg_name) == target and url
    }

    if len(matched) != 1:
        return None

    return next(iter(matched))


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

        text = read_entry_point_manifest_text(ep)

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
