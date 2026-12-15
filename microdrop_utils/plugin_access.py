# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Shared installation identity and synchronous plugin-access activation gate.

Provides:
- ``get_environment_id``: persistent per-(OS account, pixi environment) random
  installation identifier isolating access state across machines/environments.
- ``ActivationGate``: synchronous, import-free access decision gate backed by
  local persisted ``plugin_access.json`` observations and live same-environment
  snapshots. Never performs network calls or Redis round trips.
"""

# Standard library imports.
from datetime import timedelta
from pathlib import Path

# Enthought library imports.
from traits.api import Any, Callable, HasTraits, Int, Str
from traits.etsconfig.api import ETSConfig

# Local imports.
from .deferred_plugins import DeferredPlugin
from .json_state_file import read_json_state
from .plugin_access_identity import (
    CLOCK_ROLLBACK_SKEW_SECONDS,
    canonical_environment_prefix,
    get_environment_id,
    installation_identity_file,
    parse_utc,
    utc_now,
)
from .plugin_sources import (
    DEFAULT_PUBLIC_CHANNEL_URL,
    ProvenanceError,
    channel_host,
    channel_name,
    discover_plugin_spec_ownership,
    installed_package_channels,
    installed_package_dependencies,
    is_app_distribution,
    is_conda_distribution,
    normalize_channel_url,
    normalize_package_name,
    resolve_distribution_channel,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Filename under ETSConfig.application_home storing backend channel observations.
_ACCESS_STATE_FILENAME = "plugin_access.json"

__all__ = [
    "ActivationGate",
    "canonical_environment_prefix",
    "get_environment_id",
    "installation_identity_file",
]


def _decision(
    authorized, channel_url="", visibility="public", eligibility="allowed", reason=""
):
    return {
        "authorized": authorized,
        "channel_url": channel_url,
        "visibility": visibility,
        "eligibility": eligibility,
        "reason": reason,
    }


def _default_package_channels(package_names=None):
    try:
        return installed_package_channels(
            strict=True, include_unknown=True, package_names=package_names
        )

    except ProvenanceError as error:
        logger.warning(f"strict package provenance unavailable: {error}")

        return None


def _default_package_dependencies(package_names=None):
    try:
        return installed_package_dependencies(
            package_names=package_names,
            strict=True,
        )

    except ProvenanceError as error:
        logger.warning(f"strict package dependencies unavailable: {error}")

        return None


class ActivationGate(HasTraits):
    """Synchronous gate deciding whether external plugin distributions may load.

    Reads persisted observations from ``plugin_access.json`` on construction
    and accepts live ``AccessStatusMessage`` updates for this environment only.
    Built-in and app-owned plugins are always allowed. External distributions
    with unknown provenance, unclassified channels, revoked credentials, or
    expired grants fail closed.
    """

    #: Persistent local installation id.
    environment_id = Str()

    #: Optional override path to ``plugin_access.json`` (used by unit tests).
    state_path = Any(None)

    #: Injectable UTC clock for expiry checks.
    clock = Callable(utc_now)

    #: Injectable provider returning ``{pkg_name: channel_url}`` or None on error.
    package_channels_provider = Callable(_default_package_channels)

    #: Injectable provider returning ``{norm_pkg: set(norm_deps)}`` or None on error.
    package_dependencies_provider = Callable(_default_package_dependencies)

    #: Injectable provider returning ``(spec_to_dist, module_to_dist, plugin_dists)``.
    ownership_provider = Callable(discover_plugin_spec_ownership)

    #: Highest revision applied from disk or live snapshots.
    revision = Int(0)

    def _environment_id_default(self):
        return get_environment_id()

    def __init__(self, **traits):
        super().__init__(**traits)
        self._channels = {}
        self._host_generations = {}
        self._signed_out_hosts = set()
        self._package_channels = None
        self._package_dependencies = None
        self._spec_to_dist = {}
        self._module_to_dist = {}
        self._plugin_dists = set()
        self.reload_from_disk()
        self.refresh_provenance()

    def _resolve_state_path(self):
        if self.state_path is not None:
            return Path(self.state_path)

        return Path(ETSConfig.application_home) / _ACCESS_STATE_FILENAME

    def reload_from_disk(self):
        """Synchronously load persisted observations for ``self.environment_id``."""
        raw = read_json_state(self._resolve_state_path()) or {}
        environments = raw.get("environments")

        if not isinstance(environments, dict):
            return

        entry = environments.get(self.environment_id)

        if not isinstance(entry, dict):
            return

        try:
            revision = max(0, int(entry.get("revision", 0)))

        except (TypeError, ValueError):
            revision = 0

        if revision < self.revision:
            return

        raw_gens = entry.get("host_generations")
        gens = {}

        if isinstance(raw_gens, dict):
            for host, gen in raw_gens.items():
                try:
                    gens[str(host).lower()] = max(0, int(gen))

                except (TypeError, ValueError):
                    continue

        raw_channels = entry.get("channels")
        channels = {}

        if isinstance(raw_channels, dict):
            for url, status in raw_channels.items():
                if isinstance(status, dict):
                    normalized = normalize_channel_url(status.get("channel_url") or url)
                    channels[normalized] = dict(status)

        raw_signed_out = entry.get("signed_out_hosts")
        signed_out_hosts = set()

        if isinstance(raw_signed_out, list):
            for host in raw_signed_out:
                if isinstance(host, str) and host.strip():
                    signed_out_hosts.add(host.strip().lower())

        self.revision = revision
        self._host_generations = gens
        self._signed_out_hosts = signed_out_hosts
        self._channels = channels

    def refresh_provenance(self):
        """Reload import-free spec ownership and the conda provenance of the
        plugin distributions only (not every package in the environment)."""
        (
            self._spec_to_dist,
            self._module_to_dist,
            self._plugin_dists,
        ) = self.ownership_provider()
        self._package_channels = self.package_channels_provider(self._plugin_dists)
        raw_deps = self.package_dependencies_provider(self._plugin_dists)

        self._package_dependencies = self._normalize_dependencies(raw_deps)

    @staticmethod
    def _normalize_dependencies(raw_deps):
        """Normalize ``{pkg: deps}`` names; None stays None (unreadable)."""
        if raw_deps is None:
            return None

        return {
            normalize_package_name(pkg): {
                normalize_package_name(dep) for dep in deps if dep
            }
            for pkg, deps in raw_deps.items()
            if pkg
        }

    def apply_snapshot(self, snapshot):
        """Apply a live ``AccessStatusMessage`` (or dict) if it belongs to this
        installation and is not older than ``self.revision``.

        Returns True when applied, False when ignored.
        """
        if hasattr(snapshot, "model_dump"):
            data = snapshot.model_dump(mode="json")
        elif isinstance(snapshot, dict):
            data = snapshot
        else:
            return False

        if data.get("environment_id") != self.environment_id:
            return False

        try:
            revision = int(data.get("revision", -1))

        except (TypeError, ValueError):
            return False

        if revision < self.revision:
            return False

        raw_channels = data.get("channels") or {}
        updated = {}
        gens = dict(self._host_generations)

        for url, status in raw_channels.items():
            if not isinstance(status, dict):
                continue

            normalized = normalize_channel_url(status.get("channel_url") or url)
            updated[normalized] = dict(status)
            host = channel_host(normalized)

            if host:
                try:
                    gen = int(status.get("generation", 0))
                    gens[host] = max(gens.get(host, 0), gen)

                except (TypeError, ValueError):
                    pass

        raw_signed_out = data.get("signed_out_hosts")

        if isinstance(raw_signed_out, list):
            self._signed_out_hosts = {
                str(host).strip().lower() for host in raw_signed_out if host
            }

        self.revision = revision
        self._channels = updated
        self._host_generations = gens

        return True

    def channel_decision(self, channel_url):
        """Evaluate ``channel_url`` against local observations and the clock.

        Returns a dict with ``authorized``, ``channel_url``, ``visibility``,
        ``eligibility``, and ``reason``.
        """
        normalized = normalize_channel_url(channel_url)
        host = channel_host(normalized)
        record = self._channels.get(normalized)

        if not record:
            if normalized == normalize_channel_url(DEFAULT_PUBLIC_CHANNEL_URL):
                return _decision(True, normalized, "public", "allowed", "")

            return _decision(
                False, normalized, "unknown", "pending", "Checking access…"
            )

        visibility = str(record.get("visibility", "unknown")).lower()
        eligibility = str(record.get("eligibility", "locked")).lower()
        reason = str(record.get("reason") or "")

        if visibility == "public":
            return _decision(True, normalized, "public", "allowed", "")

        if visibility != "private":
            if eligibility == "pending":
                return _decision(
                    False,
                    normalized,
                    visibility,
                    "pending",
                    reason or "Checking access…",
                )

            return _decision(
                False,
                normalized,
                visibility,
                "locked",
                reason or "Channel visibility could not be verified.",
            )

        if host and host in self._signed_out_hosts:
            return _decision(
                False, normalized, "private", "locked", f"Signed out of {host}."
            )

        if eligibility not in ("allowed", "grace"):
            return _decision(
                False,
                normalized,
                "private",
                "locked",
                reason or f"Sign in to {channel_name(normalized)} on {host}.",
            )

        expected_gen = self._host_generations.get(host, 0)

        try:
            record_gen = int(record.get("generation", 0))

        except (TypeError, ValueError):
            record_gen = -1

        if record_gen < expected_gen:
            return _decision(
                False, normalized, "private", "locked", f"Signed out of {host}."
            )

        validated = parse_utc(record.get("last_validated_utc"))
        deadline = parse_utc(record.get("valid_until_utc"))
        now = self.clock()
        skew = timedelta(seconds=CLOCK_ROLLBACK_SKEW_SECONDS)

        if validated is not None and now < validated - skew:
            return _decision(
                False,
                normalized,
                "private",
                "locked",
                f"System clock rolled back for {channel_name(normalized)}.",
            )

        if deadline is None or now > deadline:
            return _decision(
                False,
                normalized,
                "private",
                "locked",
                f"Offline grace expired for {channel_name(normalized)}.",
            )

        return _decision(True, normalized, "private", eligibility, reason)

    def _own_distribution_status(self, dist_name):
        """Return the access decision dict for ``dist_name``'s own channel."""
        if is_app_distribution(dist_name):
            return _decision(True)

        if self._package_channels is None:
            return _decision(
                False,
                "",
                "unknown",
                "locked",
                "Source channel could not be determined.",
            )

        if not is_conda_distribution(dist_name, self._package_channels):
            return _decision(True)

        channel_url = resolve_distribution_channel(dist_name, self._package_channels)

        if not channel_url:
            return _decision(
                False,
                "",
                "unknown",
                "locked",
                "Source channel could not be determined.",
            )

        return self.channel_decision(channel_url)

    def _find_locked_dependency(self, dist_name):
        """Return the name of a locked transitive dependency of ``dist_name``,
        or '' when all dependencies are authorized."""
        target = normalize_package_name(dist_name)

        if not target or not self._package_dependencies:
            return ""

        known_by_norm = {
            normalize_package_name(name): name
            for name in (self._package_channels or ())
            if name
        }
        visited = {target}
        stack = list(self._package_dependencies.get(target, ()))

        while stack:
            dep_norm = stack.pop()

            if dep_norm in visited:
                continue

            visited.add(dep_norm)
            dep_name = known_by_norm.get(dep_norm)

            if dep_name is not None:
                dep_status = self._own_distribution_status(dep_name)

                if not dep_status["authorized"]:
                    return dep_name

            stack.extend(self._package_dependencies.get(dep_norm, ()))

        return ""

    def distribution_status(self, dist_name):
        """Return the dependency-aware access decision dict for ``dist_name``."""
        own = self._own_distribution_status(dist_name)

        if not own["authorized"] or is_app_distribution(dist_name):
            return own

        if not is_conda_distribution(dist_name, self._package_channels):
            return own

        if self._package_dependencies is None:
            return _decision(
                False,
                own["channel_url"],
                own["visibility"],
                "locked",
                "Plugin dependency information could not be read.",
            )

        locked_dep = self._find_locked_dependency(dist_name)

        if locked_dep:
            return _decision(
                False,
                own["channel_url"],
                own["visibility"],
                "locked",
                f"Requires locked plugin '{locked_dep}'.",
            )

        return own

    def is_distribution_authorized(self, dist_name):
        """True when ``dist_name`` is built-in or its channel is authorized."""
        return bool(self.distribution_status(dist_name)["authorized"])

    def spec_distribution(self, spec):
        """Return the external distribution owning ``spec``, or '' if built-in."""
        if not spec:
            return ""

        direct = self._spec_to_dist.get(spec)

        if direct:
            return direct

        top = spec.partition(":")[0].split(".")[0]

        return self._module_to_dist.get(top, "")

    def is_spec_authorized(self, spec):
        """True when ``spec`` is built-in or its owning distribution is allowed."""
        dist_name = self.spec_distribution(spec)

        if not dist_name:
            return True

        return self.is_distribution_authorized(dist_name)

    def is_plugin_authorized(self, plugin):
        """True when ``plugin`` (instance or class) is built-in or authorized."""
        cls = plugin if isinstance(plugin, type) else type(plugin)
        module_name = getattr(cls, "__module__", "") or ""
        class_name = getattr(cls, "__name__", "") or ""
        spec = f"{module_name}:{class_name}" if module_name and class_name else ""

        if spec and spec in self._spec_to_dist:
            return self.is_distribution_authorized(self._spec_to_dist[spec])

        top = module_name.split(".")[0] if module_name else ""
        dist_name = self._module_to_dist.get(top, "")

        if not dist_name:
            return True

        return self.is_distribution_authorized(dist_name)

    def filter_startup_plugins(self, plugins):
        """Filter startup plugin classes and ``DeferredPlugin`` declarations
        synchronously before any locked external plugin spec is imported."""
        allowed = []

        for entry in plugins:
            if isinstance(entry, DeferredPlugin):
                if not self.is_spec_authorized(entry.spec):
                    logger.info(f"Activation gate blocked deferred plugin {entry.spec}")

                    continue
            elif not self.is_plugin_authorized(entry):
                logger.info(f"Activation gate blocked startup plugin {entry}")

                continue

            allowed.append(entry)

        return allowed
