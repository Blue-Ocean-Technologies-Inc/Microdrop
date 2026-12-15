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

# Standard library imports.
from pathlib import Path

# Local imports.
from .plugin_access import ActivationGate
from .plugin_access_decisions import _decision
from .plugin_access_identity import get_environment_id
from .plugin_sources import is_app_distribution

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Root of the application source tree, whose top-level packages are built in.
APP_SOURCE_ROOT = Path(__file__).resolve().parents[1]

#: Framework packages contributing plugins to the application's own startup.
FRAMEWORK_PLUGIN_PACKAGES = frozenset({"envisage"})


def is_builtin_module(module_name):
    """True when ``module_name`` belongs to the application or its framework,
    judged from the source tree alone (nothing is imported)."""
    top = (module_name or "").split(".")[0]

    if not top:
        return False

    if top in FRAMEWORK_PLUGIN_PACKAGES:
        return True

    return (APP_SOURCE_ROOT / top).is_dir() or (APP_SOURCE_ROOT / f"{top}.py").is_file()


class FallbackActivationGate(ActivationGate):
    """Activation gate used when the normal one could not be built.

    Ignores persisted observations, so every channel except the built-in
    public one is unclassified: external conda plugins from those channels
    stay locked until the backend publishes a status, and everything else is
    allowed. When plugin ownership cannot be read at all, only the
    application's own built-in plugins are allowed. Each provenance step is
    guarded so construction never raises.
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
        self._ownership_unread = False

        try:
            ownership = self.ownership_provider()

        except Exception:
            logger.error("Could not read plugin ownership.", exc_info=True)

            self._ownership_unread = True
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

    def distribution_status(self, dist_name):
        """Lock every external distribution while ownership is unreadable."""
        if self._ownership_unread and not is_app_distribution(dist_name):
            return _decision(
                False, "", "unknown", "locked", "Plugin ownership could not be read."
            )

        return super().distribution_status(dist_name)

    def is_spec_authorized(self, spec):
        """Allow only built-in specs while ownership is unreadable."""
        if self._ownership_unread:
            return is_builtin_module((spec or "").partition(":")[0])

        return super().is_spec_authorized(spec)

    def is_plugin_authorized(self, plugin):
        """Allow only built-in plugins while ownership is unreadable."""
        if self._ownership_unread:
            cls = plugin if isinstance(plugin, type) else type(plugin)

            return is_builtin_module(getattr(cls, "__module__", ""))

        return super().is_plugin_authorized(plugin)


def build_activation_gate():
    """Build the normal activation gate, or the fallback when it fails, so a
    broken gate never stops the application from launching."""
    try:
        return ActivationGate()

    except Exception:
        logger.error(
            "Plugin activation gate failed; using the fallback gate.", exc_info=True
        )

    return FallbackActivationGate()
