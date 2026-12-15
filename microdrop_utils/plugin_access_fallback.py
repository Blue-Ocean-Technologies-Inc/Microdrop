# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Startup activation gate that cannot stop the application from launching."""

# Local imports.
from .plugin_access import ActivationGate
from .plugin_access_identity import get_environment_id

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class FallbackActivationGate(ActivationGate):
    """Activation gate used when the normal one could not be built.

    Ignores persisted observations, so every channel except the built-in
    public one is unclassified: external conda plugins from those channels
    stay locked until the backend publishes a status, and everything else is
    allowed. Each provenance step is guarded so construction never raises.
    """

    def _environment_id_default(self):
        try:
            return get_environment_id()

        except Exception:
            logger.error("Could not read the installation identity.", exc_info=True)

            return ""

    def reload_from_disk(self):
        """Keep no persisted observations: they may be what broke the gate."""

    def refresh_provenance(self):
        """Reload provenance, tolerating a failure of any single provider."""

        try:
            ownership = self.ownership_provider()

        except Exception:
            logger.error("Could not read plugin ownership.", exc_info=True)

            ownership = ({}, {}, set())

        self._spec_to_dist, self._module_to_dist, self._plugin_dists = ownership

        try:
            self._package_channels = self.package_channels_provider(self._plugin_dists)

        except Exception:
            logger.error("Could not read plugin source channels.", exc_info=True)

            self._package_channels = None

        try:
            raw_deps = self.package_dependencies_provider(self._plugin_dists)

        except Exception:
            logger.error("Could not read plugin dependencies.", exc_info=True)

            raw_deps = None

        self._package_dependencies = self._normalize_dependencies(raw_deps)
