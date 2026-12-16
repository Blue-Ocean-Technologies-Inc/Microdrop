# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Apply a freshly-installed plugin to the LIVE app instead of relaunching.

Handles the requested distribution and any plugin dependencies pulled in
alongside it.

``pixi install`` writes into the same site-packages the running interpreter
imports from, so a brand-new package is importable without a restart —
``enable()`` already imports never-before-seen plugin code every time a group
is toggled on. What is NOT safe is upgrading or removing an already-imported
package: modules cannot be un-imported, live objects keep their old classes,
and on Windows a loaded .pyd/.dll cannot be replaced.

Two INDEPENDENT checks gate the fast path:

1. No package OTHER than the target dist itself may change or vanish in the
   env diff. The target changing itself (an in-place version change) is fine
   *because of check 2*: callers unload + ``purge_plugin_modules`` the plugin
   first, so its fresh code is genuinely importable.
2. None of the modules ``enable()`` would import may already be in
   ``sys.modules``. The diff alone reports a reinstall-after-uninstall as a
   pure addition, but ``import_module`` would hand back the stale module and
   silently run the old code under the new version's name.

Anything unexpected refuses, and the caller falls back to the relaunch
prompt — always correct, just slower. A refusal returns its REASON (a short
human-readable string, also logged) so the relaunch dialog can say why the
change could not be applied live instead of looking like arbitrary nagging.
"""

# Standard library imports.
import importlib
import importlib.metadata as importlib_metadata
import sys

# Microdrop package imports.
from plugin_management.entry_point_discovery import discover_entry_point_manifests
from plugin_management.group_manager import PluginGroupManager
from plugin_management.plugin_dependencies import (
    dependent_plugins,
    normalize_package_name,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Sentinel returned by ``hot_load_installed`` when groups were saved enabled
#: but cannot load yet because their channel awaits access verification.
PENDING_VERIFICATION_REASON = "Pending channel access verification."


def _top_modules(plugin_specs):
    """The top-level module of each ``"module.path:ClassName"`` spec — exactly
    what ``group_manager._resolve_plugin_class`` imports. Derived from the
    specs rather than by mapping package names to modules — conda names,
    python dist names and module names all differ, and native libs map to no
    dist at all, so any mapping-based check under-reports in the unsafe
    direction."""
    return {spec.partition(":")[0].split(".")[0] for spec in plugin_specs}


def _live_modules(manifest, already_imported):
    """Top-level modules ``enable()`` would import that were ALREADY loaded
    before this install — i.e. stale code we cannot replace in-process.

    ``already_imported`` MUST be a snapshot of ``sys.modules`` taken before
    discovery runs, NOT a live read. ``discover_entry_point_manifests()``
    resolves each entry point's package data via
    ``importlib.resources.files(ep.module)``, which *imports that module* — so
    a live read would report the module discovery itself had just imported and
    refuse every install. See ``_hot_load_installed``."""
    specs = [p for group in manifest.groups for p in group.plugins]
    for top in sorted(_top_modules(specs)):
        if top in already_imported:
            yield top


def _dist_top_modules(dist_name):
    """Every top-level module the installed distribution SHIPS, from its file
    RECORD. The group specs name only the plugin-class modules; a dist may
    ship additional top-level helper packages those modules import — purging
    by specs alone leaves them cached, and the fresh re-import silently binds
    old helper code under the new version. Empty set if not installed, or if
    no dist_name was given at all (Distribution.from_name("") raises
    ValueError rather than PackageNotFoundError)."""
    if not dist_name:
        return set()

    try:
        dist = importlib_metadata.distribution(dist_name)
    except importlib_metadata.PackageNotFoundError:
        return set()
    tops = set()
    for f in dist.files or ():
        first = f.parts[0] if f.parts else ""
        if not first or first.endswith((".dist-info", ".data")):
            continue
        if len(f.parts) == 1:
            if first.endswith(".py"):
                tops.add(first[:-3])
        else:
            tops.add(first)
    return tops


def capture_dist_top_modules(dist_names):
    """Return ``{normalised_dist_name: set_of_top_level_modules}`` from each
    distribution's installed RECORD.

    Call before pixi removes packages so ``unload_removed_dependencies`` can
    still purge helper packages whose RECORD is gone by the time it runs."""
    norm = PluginGroupManager._norm_dist
    captured = {}

    for dist_name in dist_names:
        key = norm(dist_name)

        if not key:
            continue

        captured.setdefault(key, set()).update(_dist_top_modules(dist_name))

    return captured


def purge_plugin_modules(plugin_specs, dist_name="", extra_modules=None):
    """Drop the plugin's top-level modules (and all their submodules) from
    ``sys.modules`` so a later install re-imports FRESH code from disk instead
    of binding to the cached, now-stale module objects.

    Purges the union of the spec-derived tops, any ``extra_modules`` captured
    beforehand, and — when ``dist_name`` is given and still installed — every
    top-level module the distribution's RECORD ships, so helper packages
    outside the specs cannot survive as stale code.

    Call only after the plugin's groups are disabled and deregistered. Safe
    because MicroDrop plugins are fully isolated (decoupled via dramatiq
    topics / app_globals, no cross-plugin imports — they can even run as
    separate processes), so once a plugin's own instances are torn down
    nothing else holds references into its modules. This is what lets an
    install → uninstall → reinstall cycle, and an in-place version change,
    hot-load instead of demanding a relaunch."""
    tops = _top_modules(plugin_specs) | _dist_top_modules(dist_name)

    if extra_modules:
        tops |= set(extra_modules)

    purged = [name for name in list(sys.modules) if name.split(".")[0] in tops]
    for name in purged:
        del sys.modules[name]
    if purged:
        logger.info(
            f"purged {len(purged)} module(s) under {sorted(tops)} for reinstall"
        )
    return purged


def unload_for_change(
    manager, application, manifest_name, dist_name="", extra_modules=None
):
    """Hot-unload + deregister a plugin's groups, then purge its modules
    from ``sys.modules``.

    Called before a package is removed or replaced, and also after removal
    for dependency plugins pixi removed alongside it (pass ``extra_modules``
    captured beforehand, since the uninstalled distribution's RECORD is
    already gone).

    GUI THREAD ONLY: disabling groups mutates the manager's traits and
    withdraws TASK_EXTENSIONS.

    The purge is what lets an install → uninstall → reinstall cycle and
    an in-place version change hot-load instead of demanding a relaunch:
    the next ``enable()`` re-imports FRESH code from disk rather than
    binding to the cached, stale module objects. Safe because plugins are
    fully isolated (no cross-plugin imports; they can run as separate
    processes), so after disable() nothing else references their modules."""
    specs = []
    for name in [
        n for n, g in manager.groups.items() if g.manifest_name == manifest_name
    ]:
        specs += manager.groups[name].plugin_specs
        if manager.is_loaded(name):
            manager.disable(application, name)
    manager.deregister_plugin(manifest_name)
    purge_plugin_modules(specs, dist_name, extra_modules=extra_modules)


def unload_removed_dependencies(
    manager, application, diff, uninstalled_dist, captured_modules=None
):
    """Unload, deregister and purge any plugin dependencies pixi removed
    alongside ``uninstalled_dist``.

    GUI THREAD ONLY: disabling groups mutates the manager's traits and
    withdraws TASK_EXTENSIONS.

    ``captured_modules`` is an optional ``{normalised_dist: set_of_tops}``
    mapping from :func:`capture_dist_top_modules` taken before pixi ran, so
    helper packages shipped by a now-uninstalled dependency are still purged.

    Tolerates ``diff`` being None (no-op; the caller already prompts a
    relaunch in that case) and never raises. Returns None when everything
    unloaded cleanly, otherwise a short human-readable reason for the
    relaunch dialog."""
    if diff is None or not diff.removed:
        return None

    norm = PluginGroupManager._norm_dist
    removed = {norm(pkg) for pkg in diff.removed} - {norm(uninstalled_dist)}

    if not removed:
        return None

    try:
        targets = [
            (manifest_name, dist)
            for manifest_name, _, dist, _ in reversed(manager.installed_plugins())
            if norm(dist) in removed
        ]
    except Exception:
        logger.exception(
            f"failed to inspect removed dependencies for '{uninstalled_dist}'"
        )

        return "an unexpected error occurred (see the log)"

    if not targets:
        return None

    unloaded = []
    failed = []

    for manifest_name, dist in targets:
        try:
            plugin_ids = [
                plugin.id
                for group in manager.groups.values()
                if group.manifest_name == manifest_name and group.loaded
                for plugin in group.instances
            ]
            extra = captured_modules.get(norm(dist)) if captured_modules else None
            unload_for_change(
                manager, application, manifest_name, dist, extra_modules=extra
            )

            # PluginGroupManager.disable catches and logs teardown exceptions,
            # so verify that none of the dependency's plugins remained live.
            remaining = [
                pid for pid in plugin_ids if application.get_plugin(pid) is not None
            ]

            if remaining:
                logger.error(
                    f"hot-unload of removed dependency '{dist}' "
                    f"(manifest '{manifest_name}') left plugins "
                    f"registered: {sorted(remaining)}"
                )
                failed.append(dist)

                continue

            unloaded.append(dist)
        except Exception:
            logger.exception(
                f"hot-unload of removed dependency '{dist}' "
                f"(manifest '{manifest_name}') failed"
            )
            failed.append(dist)

    if unloaded:
        logger.info(
            f"hot-unloaded removed dependencies for '{uninstalled_dist}': {unloaded}"
        )

    if failed:
        return f"could not unload removed dependencies: {', '.join(failed)}"

    return None


def hot_load_installed(application, manager, dist_name, diff) -> str | None:
    """Register and enable a just-installed plugin on the live application.

    Also registers any newly-added dependency distributions' plugin groups
    before the requested distribution's groups, enabling each dependency
    group according to its persisted enabled flag (falling back to
    ``default_enabled``); the requested distribution's groups are always
    enabled.

    GUI THREAD ONLY: mutates the manager's traits and fires the
    TASK_EXTENSIONS delta that LiveTaskExtensionsController reconciles into
    mounted dock panes.

    Returns None when the plugin is live and no relaunch is needed; otherwise
    a short human-readable reason the fast path was refused, for the caller
    to show alongside the relaunch prompt."""
    try:
        return _hot_load_installed(application, manager, dist_name, diff)
    except Exception:
        logger.exception(f"hot-load of '{dist_name}' failed; falling back to relaunch")
        return "an unexpected error occurred (see the log)"


def _refuse(dist_name, reason):
    """Log a refusal and return its reason for the relaunch dialog."""
    logger.info(f"hot-load refused for '{dist_name}': {reason}")
    return reason


def _loaded_dependent_labels(manager, dist_name):
    """Labels of installed plugins depending on ``dist_name`` that still
    have a loaded group, or None when dependency metadata cannot be read."""
    installed = manager.installed_plugins()

    if not installed:
        return []

    raw_dependents = dependent_plugins(dist_name, [dist for _, _, dist, _ in installed])

    if raw_dependents is None:
        return None

    dependents = {normalize_package_name(name) for name in raw_dependents}

    if not dependents:
        return []

    return [
        label or dist
        for _, label, dist, group_names in installed
        if normalize_package_name(dist) in dependents
        and any(manager.is_loaded(g) for g in group_names)
    ]


def _hot_load_installed(application, manager, dist_name, diff):
    norm = PluginGroupManager._norm_dist
    if diff is None:
        return _refuse(dist_name, "the environment change could not be determined")
    # The target dist changing ITSELF (in-place version change) is allowed:
    # the caller unloads + purges its modules first, and the sys.modules
    # guard below still refuses if that didn't happen. Any OTHER package
    # moving may be live in this interpreter — relaunch.
    moved = sorted(diff.changed) + sorted(diff.removed)
    blocking = [m for m in moved if norm(m) != norm(dist_name)]
    if blocking:
        return _refuse(
            dist_name,
            f"existing packages were changed or removed: {', '.join(blocking)}",
        )

    target = norm(dist_name)

    if any(norm(pkg) == target for pkg in diff.changed):
        loaded = _loaded_dependent_labels(manager, dist_name)

        if loaded is None:
            return _refuse(
                dist_name,
                "could not check which loaded plugins use this plugin",
            )

        if loaded:
            plural = len(loaded) > 1

            return _refuse(
                dist_name,
                f"{', '.join(loaded)} {'use' if plural else 'uses'} this plugin "
                f"and {'are' if plural else 'is'} still running the previous version",
            )

    # Snapshot sys.modules BEFORE discovery. discover_entry_point_manifests()
    # reads each entry point's package-data manifest via
    # importlib.resources.files(ep.module), which IMPORTS that module — so a
    # guard reading sys.modules afterwards would always see the plugin's own
    # module and refuse every install. What we need to know is what was stale
    # *before* this install, and only a pre-discovery snapshot answers that.
    already_imported = set(sys.modules)

    # The metadata cache is mtime-keyed and would self-invalidate, but the
    # FileFinder / sys.path_importer_cache layer that enable()'s
    # import_module goes through is not.
    importlib.invalidate_caches()

    discovered = discover_entry_point_manifests()
    added = {norm(pkg) for pkg in diff.added} - {target}

    mine = [(m, d) for m, d in discovered if norm(d) == target]
    deps = [(m, d) for m, d in discovered if norm(d) in added]

    if not mine:
        return _refuse(dist_name, "no plugin manifest was found for it")

    for manifest, _ in deps + mine:
        live = sorted(set(_live_modules(manifest, already_imported)))

        if live:
            return _refuse(
                dist_name,
                f"{', '.join(live)} is already loaded from an earlier install",
            )

    desired = {}

    try:
        # Register dependencies first: apply() enables groups in registration
        # order, so a dependency loads before the plugin that pulls it in.
        for manifest, dist in deps:
            manager.register_manifest(manifest, dist_name=dist)

            for group in manifest.groups:
                enabled = manager.persisted_enabled(group.name)

                if enabled or manager.is_loaded(group.name):
                    desired[group.name] = enabled

        for manifest, dist in mine:
            manager.register_manifest(manifest, dist_name=dist)

            for group in manifest.groups:
                desired[group.name] = True
    except RuntimeError as e:
        return _refuse(dist_name, str(e))

    # Refresh provenance after pixi installed the package so the activation
    # gate evaluates the actual installed source channel.
    invalidate = getattr(manager, "invalidate_provenance", None)
    access_gate = getattr(manager, "access_gate", None)

    if invalidate is not None:
        invalidate()
    elif access_gate is not None:
        access_gate.refresh_provenance()

    # apply() rather than enable(): it is the public reconcile entry point AND
    # it persists the enabled flag, so a hot-installed plugin comes back on
    # the next launch exactly like a toggled one. Groups still locked while
    # their channel is verified are recorded too, so they load on its status.
    manager.apply(application, desired, record_locked=True)

    wanted = [name for name, enabled in desired.items() if enabled]
    is_authorized = getattr(manager, "is_group_authorized", lambda _n: True)
    not_loaded = [
        name for name in wanted if not manager.is_loaded(name) and is_authorized(name)
    ]

    if not_loaded:
        failures = [
            f"{name} ({manager.groups[name].load_error})"
            if manager.groups[name].load_error
            else name
            for name in not_loaded
        ]

        return _refuse(
            dist_name, f"plugin groups failed to load: {', '.join(failures)}"
        )

    pending_access = [
        name
        for name in wanted
        if not manager.is_loaded(name) and not is_authorized(name)
    ]

    if pending_access:
        logger.info(
            f"hot-loaded '{dist_name}': groups {pending_access} "
            "pending channel access verification"
        )

        return PENDING_VERIFICATION_REASON

    dep_names = [g.name for m, _ in deps for g in m.groups]

    if dep_names:
        logger.info(
            f"hot-loaded '{dist_name}': enabled groups {wanted} "
            f"(dependency groups: {dep_names})"
        )
    else:
        logger.info(f"hot-loaded '{dist_name}': enabled groups {wanted}")

    return None
