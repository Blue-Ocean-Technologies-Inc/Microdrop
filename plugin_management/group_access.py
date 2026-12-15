# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Injectable preference storage and dependency-blocking helpers for
``PluginGroupManager``."""

# Enthought library imports.
from apptools.preferences.api import get_default_preferences
from traits.api import Callable, HasTraits

# Microdrop utils imports.
from microdrop_utils.plugin_sources import is_app_distribution, normalize_package_name

# Local imports.
from .consts import GROUP_ENABLED_PREFERENCES_PATH
from .plugin_dependencies import dependent_plugins

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class EnabledPreferenceStore(HasTraits):
    """Injectable persistence seam for per-group user enabled flags."""

    #: Injectable factory returning an Enthought Preferences object.
    preferences_provider = Callable(get_default_preferences)

    @staticmethod
    def flag_path(group):
        return f"{GROUP_ENABLED_PREFERENCES_PATH}.{group.enabled_key}"

    def get(self, group):
        """Return ``group``'s saved enabled flag, or ``group.default_enabled``."""
        if not group.enabled_key:
            return group.default_enabled

        try:
            preferences = self.preferences_provider()

        except Exception as error:
            logger.warning(f"restore: preferences unavailable: {error}")

            return group.default_enabled

        if preferences is None:
            return group.default_enabled

        raw = preferences.get(self.flag_path(group), str(group.default_enabled))

        # Preferences stores strings — bool("False") is True, parse.
        return str(raw).strip().lower() != "false"

    def set(self, group, value):
        """Persist ``group``'s enabled flag immediately."""
        if not group.enabled_key:
            return

        try:
            preferences = self.preferences_provider()

            if preferences is None:
                return

            preferences.set(self.flag_path(group), value)
            preferences.flush()

        except Exception as error:
            logger.warning(f"could not persist {group.enabled_key}: {error}")

    def clear(self, group):
        """Remove ``group``'s persisted enabled flag (used on uninstall only)."""
        if not group.enabled_key:
            return

        try:
            preferences = self.preferences_provider()

            if preferences is None:
                return

            preferences.remove(self.flag_path(group))

        except Exception as error:
            logger.debug(f"could not clear flag {group.enabled_key}: {error}")


def blocked_distributions(installed_dists, access_gate, *, dependents_fn=None):
    """Return ``{normalized_dist_name: reason}`` for every distribution that is
    locked directly or depends on a locked distribution."""
    if access_gate is None:
        return {}

    dep_lookup = dependents_fn or dependent_plugins
    external = [dist for dist in installed_dists if not is_app_distribution(dist)]
    blocked = {}

    for dist in external:
        decision = access_gate.distribution_status(dist)

        if not decision["authorized"]:
            blocked[normalize_package_name(dist)] = (
                decision.get("reason") or "Sign in to use this plugin."
            )

    if not blocked:
        return blocked

    for dist in external:
        norm = normalize_package_name(dist)

        if norm not in blocked:
            continue

        raw_dependents = dep_lookup(dist, external)

        if raw_dependents is None:
            for candidate in external:
                cand_norm = normalize_package_name(candidate)

                if cand_norm not in blocked:
                    blocked[cand_norm] = (
                        "Plugin dependency information could not be read."
                    )

            break

        for dependent in raw_dependents:
            dep_norm = normalize_package_name(dependent)

            if dep_norm not in blocked:
                blocked[dep_norm] = f"Requires locked plugin '{dist}'."

    return blocked
