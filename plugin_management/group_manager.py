# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Runtime hot load/unload of *named groups* of Envisage plugins.

Groups come from the declarative BUILTIN_PLUGIN_GROUPS registry (consts.py);
plugin classes are dotted "module:Class" specs resolved lazily at enable/adopt
time, so a broken plugin never breaks startup.

Envisage supports adding/removing plugins at runtime, but two layers don't
self-heal: runtime ServiceOffers leak (CorePlugin discards their ids), and a
plugin's resources outlive a bare stop(). This orchestrator captures runtime
service ids generically and relies on each plugin's own stop()/teardown for
the rest. Dock panes + the menu bar are mounted/unmounted **reactively** by
LiveTaskExtensionsController when TASK_EXTENSIONS change, and topic routing by
the message router when ACTOR_TOPIC_ROUTES change — this manager never touches
the view layer.

Groups whose plugins were already composed at startup (e.g. listed in a
custom run script) are ADOPTED at launch: their live instances are attached
to the group so a toggle-off manages exactly what this process loaded.
``active_specs`` remembers which halves of a group live in THIS process
(frontend-only / backend-only runs), so a later re-enable brings back only
those.
"""

# Standard library imports.
import importlib
import traceback

# Enthought library imports.
from apptools.preferences.api import get_default_preferences
from traits.api import (
    Any,
    Bool,
    Callable,
    Dict,
    HasTraits,
    Instance,
    List,
    Str,
    provides,
)

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.isolating_plugin_manager import (
    registered_service_ids,
    unregister_services,
    withdraw_plugin,
)
from microdrop_utils.plugin_load_status import (
    LOAD_FAILED,
    PluginLoadStatus,
    summarize_exception,
)
from microdrop_utils.plugin_sources import is_app_distribution, normalize_package_name

# Local imports.
from . import entry_point_discovery
from .consts import BUILTIN_PLUGIN_GROUPS, GROUP_ENABLED_PREFERENCES_PATH
from .group_access import EnabledPreferenceStore, blocked_distributions
from .i_plugin_group_manager import IPluginGroupManager
from .plugin_dependencies import dependent_plugins

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _resolve_plugin_class(spec):
    """Import a "module:Class" spec to the plugin class."""
    module_path, _, class_name = spec.partition(":")
    module = importlib.import_module(module_path)
    return getattr(module, class_name)


def _find_registered_plugin(application, plugin_class):
    """The already-registered plugin INSTANCE of ``plugin_class``, or None.

    Matched by isinstance against the live plugin manager — a Plugin's ``id``
    cannot be read off the CLASS (Traits swallows the class-level default), so
    id-based lookup silently returns None and breaks adoption."""
    try:
        for plugin in application.plugin_manager:
            if isinstance(plugin, plugin_class):
                return plugin
    except Exception as e:
        logger.debug(f"plugin-manager scan failed: {e}")
    return None


class PluginGroup(HasTraits):
    """One named, ordered set of plugins that load/unload together."""

    name = Str()
    #: User-visible label (shown in the Manage Plugins dialog).
    label = Str()
    #: Plugin classes as dotted "module:Class" specs, in load order (unloaded
    #: in reverse). Resolved to classes lazily at enable/adopt time.
    plugin_specs = List(Str)
    #: The subset of plugin_specs active in THIS process — set by adoption
    #: (startup composition) or the last enable. A frontend-only process
    #: adopts just the UI half, and re-enabling brings back only that half.
    active_specs = List(Str)
    #: Live plugin instances while loaded (empty otherwise).
    instances = List()
    #: Service-registry ids registered while the group loaded, captured by a
    #: before/after snapshot so disable() can unregister exactly them.
    #: Empty for adopted groups (their services registered at startup and are
    #: cleaned up by each plugin's own stop()).
    service_ids = List()
    loaded = Bool(False)
    #: Key persisting this group's enabled state across runs, stored in the
    #: application preferences file under GROUP_ENABLED_PREFERENCES_PATH
    #: (app_globals is NOT durable: its Redis dies with the app).
    enabled_key = Str()
    #: Whether the group loads at startup when the user has never toggled it
    #: (no flag persisted under enabled_key yet).
    default_enabled = Bool(True)
    #: Optional topic published (empty message) right after a successful
    #: enable — re-kicks the device's connection search, since the plugin's
    #: own application_initialized probe never fires on a hot enable.
    post_enable_publish_topic = Str()
    #: The owning manifest's name + label, and the distribution the manifest
    #: was shipped by. Empty for built-in groups; used to classify bundled vs.
    #: installed plugins (installed_plugins / uninstall).
    manifest_name = Str()
    manifest_label = Str()
    dist_name = Str()
    #: True if this group is independently toggleable; built-ins always are.
    optional = Bool(True)
    #: Short label for the toggle checkbox column (falls back to label).
    toggle_label = Str()
    #: Why the last enable failed ("<plugin>: <error>"); empty after a
    #: successful one. Read by callers that report it, e.g. hot_load.
    load_error = Str()


@provides(IPluginGroupManager)
class PluginGroupManager(HasTraits):
    """Discovers, loads, and unloads named plugin groups against a live
    application. Offered as an Envisage service by PluginManagementPlugin;
    the Manage Plugins dialog and the launch-restore hook use it."""

    groups = Dict(Str, Instance(PluginGroup))

    #: Records each enabled plugin's start: the application's
    #: ``plugin_load_status``, injected by PluginManagementPlugin.
    load_status = Instance(PluginLoadStatus, ())

    #: Optional synchronous ``ActivationGate`` enforcing private-channel access.
    access_gate = Any(None)

    #: Injectable persistence seam for user enabled flags.
    preference_store = Instance(EnabledPreferenceStore)

    def _preference_store_default(self):
        return EnabledPreferenceStore(
            preferences_provider=lambda: get_default_preferences()
        )

    #: Injectable dependent-plugin lookup for blocking dependents of locked dists.
    dependents_provider = Callable(dependent_plugins)

    #: Dependent-plugin reads by (dist, installed dists); cleared by
    #: ``invalidate_provenance`` after an install, uninstall or hot load.
    _dependents_cache = Dict()

    def _groups_default(self):
        """Built-in groups plus every group declared by an installed package's
        microdrop.plugins entry-point manifest. Manifest discovery reads TOML
        package data only (no plugin imports), so a broken installed plugin
        can't break startup; last writer wins on a name collision."""
        groups = {spec["name"]: PluginGroup(**spec) for spec in BUILTIN_PLUGIN_GROUPS}
        for (
            manifest,
            dist_name,
        ) in entry_point_discovery.discover_entry_point_manifests():
            self._add_manifest_groups(manifest, dist_name=dist_name, into=groups)
        return groups

    def _add_manifest_groups(self, manifest, dist_name="", into=None):
        """Create a PluginGroup per spec in ``manifest`` and put it in ``into``
        (defaults to self.groups)."""
        target = self.groups if into is None else into
        for spec in manifest.groups:
            target[spec.name] = PluginGroup(
                name=spec.name,
                label=spec.label,
                plugin_specs=list(spec.plugins),
                enabled_key=spec.enabled_key,
                default_enabled=spec.default_enabled,
                post_enable_publish_topic=spec.post_enable_publish_topic,
                manifest_name=manifest.name,
                manifest_label=manifest.label,
                dist_name=dist_name,
                optional=spec.optional,
                toggle_label=spec.toggle_label or spec.label,
            )

    def register_manifest(self, manifest, dist_name=""):
        """Register a freshly-installed manifest's groups at runtime. Refuses
        (raises) if a colliding group name is currently loaded."""
        for spec in manifest.groups:
            existing = self.groups.get(spec.name)
            if existing is not None and existing.loaded:
                raise RuntimeError(
                    f"group '{spec.name}' is currently enabled; disable it "
                    f"before reinstalling"
                )
        self._add_manifest_groups(manifest, dist_name=dist_name)

    #: The app's own distribution — its plugins are bundled (disable-only).
    APP_DIST_NAMES = frozenset({"microdrop-py", "microdrop_py"})

    @staticmethod
    def _norm_dist(name):
        return (name or "").strip().lower().replace("_", "-")

    def installed_plugins(self):
        """User-installed plugins (whose owning distribution is NOT the app's
        own), one entry per distinct manifest, as (name, label, dist_name,
        [group_names]) in discovery order. Built-in/bundled groups (no
        dist_name, or the app's own distribution) are excluded."""
        app = {self._norm_dist(n) for n in self.APP_DIST_NAMES}
        out = {}
        for group in self.groups.values():
            if self._norm_dist(group.dist_name) in app or not group.dist_name:
                continue
            entry = out.get(group.manifest_name)
            if entry is None:
                entry = (
                    group.manifest_name,
                    group.manifest_label or group.manifest_name,
                    group.dist_name,
                    [],
                )
                out[group.manifest_name] = entry
            entry[3].append(group.name)
        return list(out.values())

    def deregister_plugin(self, manifest_name):
        """Drop every group owned by ``manifest_name`` from the registry and
        clear its persisted enabled flag. Used by uninstall."""
        for name in [
            n for n, g in self.groups.items() if g.manifest_name == manifest_name
        ]:
            group = self.groups.pop(name)
            self.preference_store.clear(group)

        self._dependents_cache.clear()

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

    # --- launch integration -------------------------------------------

    def adopt_running(self, application):
        """Attach already-registered plugin instances (startup composition) to
        their groups so a toggle-off manages them. Skips locked groups before
        resolving any plugin class."""
        for group in self.groups.values():
            if group.loaded or not self.is_group_authorized(group.name):
                continue
            instances, active = [], []
            for spec in group.plugin_specs:
                try:
                    plugin_class = _resolve_plugin_class(spec)
                except Exception as e:
                    logger.warning(f"adopt: cannot resolve {spec!r}: {e}")
                    continue
                plugin = _find_registered_plugin(application, plugin_class)
                if plugin is not None:
                    instances.append(plugin)
                    active.append(spec)
            if instances:
                group.instances = instances
                group.active_specs = active
                group.loaded = True
                logger.info(
                    f"adopt: group '{group.name}' loaded from startup "
                    f"({len(instances)}/{len(group.plugin_specs)} plugins in "
                    f"this process)"
                )

    def restore_persisted(self, application):
        """Reconcile every group to its persisted enabled flag and access
        policy without mutating saved preferences."""
        self.reconcile_access(application)

    # --- public API ----------------------------------------------------

    def is_loaded(self, group_name):
        group = self.groups.get(group_name)
        return bool(group is not None and group.loaded)

    def persisted_enabled(self, group_name):
        """Return ``group_name``'s persisted enabled flag, or its
        ``default_enabled`` when unset or preferences are unavailable."""
        group = self.groups.get(group_name)

        if group is None:
            return False

        return self.preference_store.get(group)

    def set_user_enabled(self, application, group_name, enabled):
        """Persist the user's enabled choice for ``group_name`` and reconcile
        runtime load state if authorized."""
        group = self.groups.get(group_name)

        if group is None:
            logger.warning(f"set_user_enabled: unknown plugin group '{group_name}'")

            return

        self.preference_store.set(group, bool(enabled))
        self.reconcile_access(application)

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

    def apply(self, application, desired):
        """Reconcile group load state to ``desired`` ({group_name: bool}),
        persisting the user's requested state and gating locked groups."""
        names = list(self.groups.keys())

        for group_name in names:
            if desired.get(group_name):
                group = self.groups.get(group_name)

                if group is not None and not self.is_group_authorized(group_name):
                    self.preference_store.set(group, True)
                    logger.info(
                        f"apply: group '{group_name}' is locked; saved preference only"
                    )

                    continue

                if not self.is_loaded(group_name):
                    self.enable(application, group_name)

        for group_name in reversed(names):
            if group_name in desired and not desired[group_name]:
                group = self.groups.get(group_name)

                if group is not None and not self.is_group_authorized(group_name):
                    self.preference_store.set(group, False)
                    logger.info(
                        f"apply: group '{group_name}' is locked; saved preference only"
                    )

                    continue

                if self.is_loaded(group_name):
                    self.disable(application, group_name)

    def enable(self, application, group_name, *, persist=True):
        """Resolve the group's plugin specs, add + start them, capture the
        services they register, and run the optional post-enable publish.
        Idempotent — a no-op if the group is already loaded.

        All or nothing: when a spec, a plugin's construction or its start
        fails, the plugins added are rolled back, the group is not marked
        loaded nor persisted, and the reason goes to ``group.load_error``.

        Dock panes + the menu bar are mounted/rebuilt reactively by
        LiveTaskExtensionsController when these plugins contribute their
        TASK_EXTENSIONS — this method never touches the view layer."""
        group = self.groups.get(group_name)
        if group is None:
            logger.warning(f"enable: unknown plugin group '{group_name}'")
            return
        if group.loaded:
            logger.info(f"enable: group '{group_name}' already loaded")
            return

        if not self.is_group_authorized(group_name):
            logger.info(
                f"enable: group '{group_name}' blocked by access policy "
                f"({self.group_lock_reason(group_name)})"
            )

            return

        # Prefer the specs that were active in this process before (adoption /
        # last enable); fall back to the full list on first-ever enable.
        specs = group.active_specs or group.plugin_specs
        group.load_error = ""

        # A spec's record stays only while its import keeps failing.
        for spec in specs:
            self.load_status.discard(spec)

        services_before = registered_service_ids(application)
        instances = []
        added = []
        current = None

        try:
            # Import every spec before adding any plugin: an import failure
            # leaves the group cleanly not loaded.
            factories = []

            for spec in specs:
                current = spec
                factories.append(_resolve_plugin_class(spec))

            for spec, factory in zip(specs, factories):
                current = spec

                # Belt-and-braces: if this plugin class is already registered
                # (startup composition raced ahead of adoption), ADOPT the
                # live instance — adding a second one duplicates its service
                # offers and crashes the mixin composition ("duplicate base
                # class" at the device controller's start).
                existing = _find_registered_plugin(application, factory)

                if existing is not None:
                    instances.append(existing)
                    logger.info(f"enable: adopted already-registered {existing.id}")

                    continue

                plugin = factory()
                current = plugin.id
                self.load_status.mark_pending(plugin.id, plugin.name)

                application.add_plugin(plugin)
                added.append(plugin)

                with self.load_status.recording(plugin):
                    application.start_plugin(plugin)

                instances.append(plugin)
                logger.info(f"enable: started {plugin.id}")

        except Exception as error:
            logger.error(
                f"enable: {current} failed; unloading group '{group_name}'",
                exc_info=True,
            )

            record = self.load_status.get_record(current)

            # The recording block already captured a failed start; a failed
            # import, construction or add_plugin has not been recorded yet.
            if record is None or record.state != LOAD_FAILED:
                self.load_status.mark_failed(
                    current, summarize_exception(error), traceback.format_exc()
                )

            group.load_error = f"{current}: {summarize_exception(error)}"
            self._roll_back_enable(application, added, current, services_before)

            return

        group.instances = instances
        group.active_specs = list(specs)
        group.service_ids = sorted(
            registered_service_ids(application) - services_before
        )
        logger.debug(f"enable: captured service ids {group.service_ids}")

        if group.post_enable_publish_topic:
            try:
                publish_message(topic=group.post_enable_publish_topic, message="")
                logger.info(f"enable: published {group.post_enable_publish_topic}")
            except Exception:
                logger.exception(
                    f"enable: failed to publish {group.post_enable_publish_topic}"
                )

        group.loaded = True

        if persist:
            self.preference_store.set(group, True)

        logger.info(f"enable: group '{group_name}' loaded")

    def _roll_back_enable(self, application, added, failed_id, services_before):
        """Unwind a failed enable so the group is all-or-nothing.

        Withdraws the added plugins in reverse and the services registered
        since it began; adopted startup plugins were already running and stay.
        Only the failed plugin keeps its load record.
        """
        for plugin in reversed(added):
            withdraw_plugin(application, plugin)

            if plugin.id != failed_id:
                self.load_status.discard(plugin.id)

        unregister_services(
            application, registered_service_ids(application) - services_before
        )

    def disable(self, application, group_name, *, persist=True):
        """Reverse of enable: stop + remove every plugin (reverse order) and
        unregister the captured services. Idempotent — a no-op if the group
        isn't loaded. The contributed dock panes are unmounted and the menu
        bar rebuilt reactively when remove_plugin withdraws TASK_EXTENSIONS."""
        group = self.groups.get(group_name)
        if group is None:
            logger.warning(f"disable: unknown plugin group '{group_name}'")
            return
        if not group.loaded:
            logger.info(f"disable: group '{group_name}' not loaded")
            return

        for plugin in reversed(group.instances):
            pid = getattr(plugin, "id", plugin)
            try:
                application.stop_plugin(plugin)
            except Exception:
                logger.exception(f"disable: stop_plugin failed for {pid}")
            try:
                application.remove_plugin(plugin)
            except Exception:
                logger.exception(f"disable: remove_plugin failed for {pid}")

            self.load_status.discard(pid)
            logger.info(f"disable: removed {pid}")
        group.instances = []

        for service_id in group.service_ids:
            try:
                application.unregister_service(service_id)
                logger.info(f"disable: unregistered service id {service_id}")
            except Exception:
                logger.exception(f"disable: unregister_service failed for {service_id}")
        group.service_ids = []

        group.loaded = False

        if persist:
            self.preference_store.set(group, False)

        logger.info(f"disable: group '{group_name}' unloaded")

    @staticmethod
    def _flag_path(group):
        return f"{GROUP_ENABLED_PREFERENCES_PATH}.{group.enabled_key}"
