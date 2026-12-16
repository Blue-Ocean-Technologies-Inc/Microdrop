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


class GroupAccessMixin:
    """Access-gate decisions and reconciliation of ``PluginGroupManager``
    (needs its ``groups``, ``access_gate``, ``dependents_provider``,
    ``_dependents_cache``, ``preference_store``, ``enable`` and ``disable``)."""

    def invalidate_provenance(self):
        """Re-read the gate's provenance and forget cached dependency reads,
        after an install, uninstall or hot load changed the environment."""
        self._dependents_cache.clear()

        if self.access_gate is not None:
            self.access_gate.refresh_provenance()

    def _cached_dependents(self, dist, installed):
        """``dependents_provider`` read once per environment state; an
        unreadable result (None) is retried on the next call."""
        key = (
            normalize_package_name(dist),
            frozenset(normalize_package_name(name) for name in installed),
        )

        if key not in self._dependents_cache:
            dependents = self.dependents_provider(dist, installed)

            if dependents is None:
                return None

            self._dependents_cache[key] = dependents

        return self._dependents_cache[key]

    def _blocked_dist_map(self):
        dists = [
            group.dist_name
            for group in self.groups.values()
            if group.dist_name and not is_app_distribution(group.dist_name)
        ]

        return blocked_distributions(
            dists,
            self.access_gate,
            dependents_fn=self._cached_dependents,
        )

    def is_group_authorized(self, group_name):
        """True when ``group_name`` is built-in or authorized by ``access_gate``
        and none of its plugin dependencies are locked."""
        group = self.groups.get(group_name)

        if group is None or is_app_distribution(group.dist_name):
            return True

        if self.access_gate is None:
            return True

        return normalize_package_name(group.dist_name) not in self._blocked_dist_map()

    def group_lock_reason(self, group_name):
        """Human-readable lock reason for ``group_name``, or '' if authorized."""
        group = self.groups.get(group_name)

        if group is None or is_app_distribution(group.dist_name):
            return ""

        if self.access_gate is None:
            return ""

        return self._blocked_dist_map().get(normalize_package_name(group.dist_name), "")

    def reconcile_access(self, application, *, defer_unload=False):
        """Reconcile loaded groups to ``persisted_enabled and authorized``
        without ever changing saved user preferences."""
        names = list(self.groups.keys())
        blocked = self._blocked_dist_map()
        loaded = []
        unloaded = []
        deferred_unload = []
        locked = []

        for group_name in names:
            group = self.groups[group_name]
            authorized = (
                is_app_distribution(group.dist_name)
                or normalize_package_name(group.dist_name) not in blocked
            )

            if not authorized:
                locked.append(group_name)

            if self.persisted_enabled(group_name) and authorized:
                if not self.is_loaded(group_name):
                    self.enable(application, group_name, persist=False)

                    if self.is_loaded(group_name):
                        loaded.append(group_name)

        for group_name in reversed(names):
            group = self.groups[group_name]
            authorized = (
                is_app_distribution(group.dist_name)
                or normalize_package_name(group.dist_name) not in blocked
            )
            should_run = self.persisted_enabled(group_name) and authorized

            if self.is_loaded(group_name) and not should_run:
                if defer_unload and not authorized:
                    deferred_unload.append(group_name)

                    continue

                self.disable(application, group_name, persist=False)

                if not self.is_loaded(group_name):
                    unloaded.append(group_name)

        return {
            "loaded": loaded,
            "unloaded": unloaded,
            "deferred_unload": deferred_unload,
            "locked": locked,
        }

    def apply(self, application, desired, *, record_locked=False):
        """Reconcile group load state to ``desired`` ({group_name: bool}),
        persisting the user's requested state.

        A locked group is neither loaded nor unloaded. Its saved choice is
        frozen against the user until access returns, unless
        ``record_locked``: an install records its new groups' default so
        they load once their channel is verified.

        Returns
        -------
        list of str
            Names of the locked groups skipped.
        """
        names = list(self.groups.keys())
        skipped = [
            name
            for name in names
            if name in desired and not self.is_group_authorized(name)
        ]

        for group_name in skipped:
            if record_locked:
                group = self.groups[group_name]
                self.preference_store.set(group, bool(desired[group_name]))
            else:
                logger.info(
                    f"apply: group '{group_name}' is locked; choice left unchanged"
                )

        for group_name in names:
            if group_name in desired and group_name not in skipped:
                self.preference_store.set(
                    self.groups[group_name], bool(desired[group_name])
                )

        for group_name in names:
            if group_name in skipped or not desired.get(group_name):
                continue

            if not self.is_loaded(group_name):
                self.enable(application, group_name, persist=False)

        for group_name in reversed(names):
            if group_name in skipped or desired.get(group_name, True):
                continue

            if self.is_loaded(group_name):
                self.disable(application, group_name, persist=False)

        return skipped
