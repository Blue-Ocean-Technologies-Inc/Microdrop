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
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

# Enthought library imports.
from traits.api import Any, Callable, HasTraits, Int, Str
from traits.etsconfig.api import ETSConfig

# Local imports.
from .deferred_plugins import DeferredPlugin
from .json_state_file import read_json_state, write_json_state
from .plugin_sources import (
    DEFAULT_PUBLIC_CHANNEL_URL,
    ProvenanceError,
    channel_host,
    channel_name,
    discover_plugin_spec_ownership,
    installed_package_channels,
    is_app_distribution,
    is_conda_distribution,
    normalize_channel_url,
    resolve_distribution_channel,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Filename under ETSConfig.application_home storing environment ids.
_INSTALLATION_ID_FILENAME = "plugin_access_installations.json"

#: Filename under ETSConfig.application_home storing backend channel observations.
_ACCESS_STATE_FILENAME = "plugin_access.json"


def _utc_now():
    return datetime.now(timezone.utc)


def _parse_utc(value):
    if not value or not isinstance(value, str):
        return None

    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))

    except ValueError:
        return None

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)

    return parsed.astimezone(timezone.utc)


def canonical_environment_prefix(env_prefix=None):
    """Return the canonical string path of the active pixi environment."""
    raw = env_prefix if env_prefix is not None else sys.prefix

    return str(Path(raw).resolve())


def installation_identity_file(state_dir=None):
    """Return the path of the JSON file holding installation identifiers."""
    base = (
        Path(state_dir) if state_dir is not None else Path(ETSConfig.application_home)
    )

    return base / _INSTALLATION_ID_FILENAME


def get_environment_id(env_prefix=None, *, state_dir=None):
    """Return the persistent random installation id for this OS account and
    canonical pixi environment.

    Same-account processes sharing the same pixi environment receive the same
    identifier; distinct environments or accounts receive distinct random ids.
    """
    prefix_key = canonical_environment_prefix(env_prefix)
    path = installation_identity_file(state_dir=state_dir)
    data = read_json_state(path) or {}
    installations = data.get("installations")

    if not isinstance(installations, dict):
        installations = {}

    existing = installations.get(prefix_key)

    if isinstance(existing, str) and existing.strip():
        return existing.strip()

    new_id = uuid.uuid4().hex
    installations[prefix_key] = new_id
    write_json_state(path, {"installations": installations})

    return new_id


def _default_package_channels():
    try:
        return installed_package_channels(strict=True, include_unknown=True)

    except ProvenanceError as error:
        logger.warning(f"strict package provenance unavailable: {error}")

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
    clock = Callable(_utc_now)

    #: Injectable provider returning ``{pkg_name: channel_url}`` or None on error.
    package_channels_provider = Callable(_default_package_channels)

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
        self._package_channels = None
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

        self.revision = revision
        self._host_generations = gens
        self._channels = channels

    def refresh_provenance(self):
        """Reload installed package provenance and import-free spec ownership."""
        self._package_channels = self.package_channels_provider()
        (
            self._spec_to_dist,
            self._module_to_dist,
            self._plugin_dists,
        ) = self.ownership_provider()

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
                return {
                    "authorized": True,
                    "channel_url": normalized,
                    "visibility": "public",
                    "eligibility": "allowed",
                    "reason": "",
                }

            return {
                "authorized": False,
                "channel_url": normalized,
                "visibility": "unknown",
                "eligibility": "pending",
                "reason": "Checking access…",
            }

        visibility = str(record.get("visibility", "unknown")).lower()
        eligibility = str(record.get("eligibility", "locked")).lower()
        reason = str(record.get("reason") or "")

        if visibility == "public":
            return {
                "authorized": True,
                "channel_url": normalized,
                "visibility": "public",
                "eligibility": "allowed",
                "reason": "",
            }

        if visibility != "private":
            if eligibility == "pending":
                return {
                    "authorized": False,
                    "channel_url": normalized,
                    "visibility": visibility,
                    "eligibility": "pending",
                    "reason": reason or "Checking access…",
                }

            return {
                "authorized": False,
                "channel_url": normalized,
                "visibility": visibility,
                "eligibility": "locked",
                "reason": reason or "Channel visibility could not be verified.",
            }

        if eligibility not in ("allowed", "grace"):
            return {
                "authorized": False,
                "channel_url": normalized,
                "visibility": "private",
                "eligibility": "locked",
                "reason": reason or f"Sign in to {channel_name(normalized)} on {host}.",
            }

        expected_gen = self._host_generations.get(host, 0)

        try:
            record_gen = int(record.get("generation", 0))

        except (TypeError, ValueError):
            record_gen = -1

        if record_gen < expected_gen:
            return {
                "authorized": False,
                "channel_url": normalized,
                "visibility": "private",
                "eligibility": "locked",
                "reason": f"Signed out of {host}.",
            }

        deadline = _parse_utc(record.get("valid_until_utc"))
        now = self.clock()

        if deadline is None or now > deadline:
            return {
                "authorized": False,
                "channel_url": normalized,
                "visibility": "private",
                "eligibility": "locked",
                "reason": f"Offline grace expired for {channel_name(normalized)}.",
            }

        return {
            "authorized": True,
            "channel_url": normalized,
            "visibility": "private",
            "eligibility": eligibility,
            "reason": reason,
        }

    def distribution_status(self, dist_name):
        """Return the access decision dict for ``dist_name``."""
        if is_app_distribution(dist_name):
            return {
                "authorized": True,
                "channel_url": "",
                "visibility": "public",
                "eligibility": "allowed",
                "reason": "",
            }

        if self._package_channels is None:
            return {
                "authorized": False,
                "channel_url": "",
                "visibility": "unknown",
                "eligibility": "locked",
                "reason": "Source channel could not be determined.",
            }

        if not is_conda_distribution(dist_name, self._package_channels):
            return {
                "authorized": True,
                "channel_url": "",
                "visibility": "public",
                "eligibility": "allowed",
                "reason": "",
            }

        channel_url = resolve_distribution_channel(dist_name, self._package_channels)

        if not channel_url:
            return {
                "authorized": False,
                "channel_url": "",
                "visibility": "unknown",
                "eligibility": "locked",
                "reason": "Source channel could not be determined.",
            }

        return self.channel_decision(channel_url)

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
