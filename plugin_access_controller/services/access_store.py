# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Atomic JSON persistence for backend channel access observations.

Stores observations in ``plugin_access.json`` under ``ETSConfig.application_home``,
partitioned by ``environment_id``. Never stores tokens, credential fingerprints,
authenticated URLs, or subprocess output.
"""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import Any, HasTraits
from traits.etsconfig.api import ETSConfig

# Microdrop utils imports.
from microdrop_utils.json_state_file import read_json_state, write_json_state

# Local imports.
from ..consts import PLUGIN_ACCESS_STATE_FILENAME, ChannelStatus

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def plugin_access_state_file(state_dir=None):
    """Return the path of ``plugin_access.json`` under ``state_dir`` or app home."""
    base = (
        Path(state_dir) if state_dir is not None else Path(ETSConfig.application_home)
    )

    return base / PLUGIN_ACCESS_STATE_FILENAME


class AccessStore(HasTraits):
    """Loads and atomically saves per-environment channel access state."""

    #: Optional override path for ``plugin_access.json`` (used by unit tests).
    path = Any(None)

    def state_path(self):
        """Resolve the filesystem path for ``plugin_access.json``."""
        if self.path is not None:
            return Path(self.path)

        return plugin_access_state_file()

    def load(self, environment_id):
        """Return ``(revision, host_generations, channels, signed_out_hosts)``
        for ``environment_id``."""
        raw = read_json_state(self.state_path()) or {}
        environments = raw.get("environments")

        if not isinstance(environments, dict):
            return 0, {}, {}, set()

        entry = environments.get(environment_id)

        if not isinstance(entry, dict):
            return 0, {}, {}, set()

        try:
            revision = max(0, int(entry.get("revision", 0)))

        except (TypeError, ValueError):
            revision = 0

        raw_gens = entry.get("host_generations")
        host_generations = {}

        if isinstance(raw_gens, dict):
            for host, gen in raw_gens.items():
                try:
                    host_generations[str(host).lower()] = max(0, int(gen))

                except (TypeError, ValueError):
                    continue

        raw_channels = entry.get("channels")
        channels = {}

        if isinstance(raw_channels, dict):
            for url, status_data in raw_channels.items():
                try:
                    status = ChannelStatus.model_validate(status_data)

                except Exception as error:
                    logger.warning(
                        f"ignoring malformed channel access entry for {url}: {error}"
                    )

                    continue

                channels[status.channel_url] = status

        raw_signed_out = entry.get("signed_out_hosts")
        signed_out_hosts = set()

        if isinstance(raw_signed_out, list):
            for host in raw_signed_out:
                if isinstance(host, str) and host.strip():
                    signed_out_hosts.add(host.strip().lower())

        return revision, host_generations, channels, signed_out_hosts

    def save(
        self,
        environment_id,
        revision,
        host_generations,
        channels,
        signed_out_hosts=(),
    ):
        """Atomically persist the state for ``environment_id``."""
        path = self.state_path()
        raw = read_json_state(path) or {}
        environments = raw.get("environments")

        if not isinstance(environments, dict):
            environments = {}

        environments[environment_id] = {
            "revision": int(revision),
            "host_generations": {
                str(host).lower(): int(gen) for host, gen in host_generations.items()
            },
            "signed_out_hosts": sorted(
                {str(host).strip().lower() for host in signed_out_hosts if host}
            ),
            "channels": {
                url: status.model_dump(mode="json") for url, status in channels.items()
            },
        }

        return write_json_state(path, {"environments": environments})
