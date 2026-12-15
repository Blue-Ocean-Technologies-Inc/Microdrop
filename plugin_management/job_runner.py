# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Plugin-owned runner for background plugin environment changes.

Lives on ``PluginManagementPlugin`` (or standalone when a dialog is opened
without the plugin) so post-job GUI work — hot-loading, unloading removed
dependencies, re-enabling after a failed change, and posting notification
cards — completes even if the dialog that started the job has already closed.
"""

# Enthought library imports.
from traits.api import Any, Callable, HasTraits, Instance

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import (
    YES,
    confirm,
    escape_html_multiline,
)

# Local imports.
from . import channels, package_installer
from .env_snapshot import EnvDiff
from .errors import InstallError
from .hot_load import (
    PENDING_VERIFICATION_REASON,
    hot_load_installed,
    unload_for_change,
    unload_removed_dependencies,
)
from .i_plugin_group_manager import IPluginGroupManager
from .job_cards import (
    PluginJobCard,
    channel_display_name,
    install_success_detail,
    short_error_cause,
    target_label,
    uninstall_success_detail,
)
from .jobs_model import PluginJobsModel

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _esc(text):
    return escape_html_multiline(str(text))


def confirm_exit_while_jobs_busy(application, jobs, window_event):
    """Veto window close unless the user confirms quitting mid-job."""
    if window_event is None or window_event.veto or not jobs.busy:
        return

    windows = getattr(application, "windows", ())
    explicit_exit = getattr(application, "_explicit_exit", False)

    if len(windows) > 1 and not explicit_exit:
        return

    choice = confirm(
        parent=None,
        title="Plugin change in progress",
        message=(
            "A plugin change is still running. Quitting now can leave "
            "the environment half-changed. Quit anyway?"
        ),
        cancel=False,
    )

    if choice != YES:
        window_event.veto = True


class PluginJobRunner(HasTraits):
    """Submits environment changes to ``jobs``, updates notification cards,
    and performs post-job hot-load/unload work on the GUI thread."""

    #: Shared FIFO job queue.
    jobs = Instance(PluginJobsModel)

    #: Running Envisage application, or None in standalone demos/tests.
    application = Any()

    #: PluginGroupManager service (resolved from ``application`` when None).
    manager = Any()

    #: Optional publisher override for tests; None uses notification_publisher.
    post_notification = Callable()

    #: Optional callback ``(channels=..., force=...) -> None`` to probe a new channel.
    request_access_refresh = Callable()

    def _jobs_default(self):
        return PluginJobsModel()

    def _resolve_manager(self):
        if self.manager is not None:
            return self.manager

        if self.application is not None:
            return self.application.get_service(IPluginGroupManager)

        return None

    def _make_card(self):
        return PluginJobCard(post_notification=self.post_notification)

    def _hot_load(self, dist_name, diff):
        """None when applied live; otherwise the refusal reason."""
        if self.application is None:
            return "no running application to load it into"

        manager = self._resolve_manager()

        if manager is None:
            return "the plugin-group manager is unavailable"

        return hot_load_installed(self.application, manager, dist_name, diff)

    def _unload_for_change(self, manifest_name, dist_name):
        manager = self._resolve_manager()

        if manager is None or self.application is None:
            return

        unload_for_change(manager, self.application, manifest_name, dist_name)

    def _unload_removed_dependencies(self, diff, dist_name, captured_modules=None):
        manager = self._resolve_manager()

        if manager is None or self.application is None:
            return None

        return unload_removed_dependencies(
            manager,
            self.application,
            diff,
            dist_name,
            captured_modules=captured_modules,
        )

    def _reenable_from_disk(self, dist_name):
        """Re-register and re-enable ``dist_name`` from disk after a failed
        pixi change rolled back the environment."""
        reason = self._hot_load(dist_name, EnvDiff({}, {}, {}))

        if reason is not None:
            logger.warning(
                f"could not re-enable '{dist_name}' after a failed change: {reason}"
            )

    def _submit_with_card(
        self,
        label,
        work,
        card,
        running_title,
        running_detail="",
        *,
        on_success=None,
        on_error=None,
        prepare=None,
    ):
        """Submit ``work`` and post the running card only if accepted."""
        accepted = self.jobs.submit(
            label,
            work,
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
        )

        if not accepted:
            logger.warning(f"Plugin job not queued ({label}); skipping card.")

            return False

        card.post_running(running_title, running_detail)

        return True

    def _schedule_relaunch(self, on_relaunch_needed, msg, reason):
        """Defer the modal relaunch prompt to a later GUI turn so ``_finish_job``
        returns and releases the environment lock before the dialog blocks."""
        if on_relaunch_needed is None:
            return

        self.jobs.dispatch(on_relaunch_needed, msg, reason or "")

    def _request_channel_probe(self, channel_url):
        """Ask the access backend to immediately probe ``channel_url``."""
        refresh = self.request_access_refresh

        if refresh is None and self.application is not None:
            get_plugin = getattr(self.application, "get_plugin", None)
            plugin = (
                get_plugin("plugin_management.plugin") if callable(get_plugin) else None
            )
            controller = getattr(plugin, "access_controller", None)
            refresh = getattr(controller, "request_refresh", None)

        if refresh is None:
            return

        targets = [channel_url] if channel_url else None
        refresh(channels=targets, force=True)

    def submit_install(
        self, name, version, channel_url, *, work, on_relaunch_needed=None
    ):
        """Queue a fresh plugin install and post its running/final card."""
        card = self._make_card()
        target = target_label(name, version)

        def on_success(result):
            reason = self._hot_load(name, result.diff)

            if reason == PENDING_VERIFICATION_REASON:
                self._request_channel_probe(channel_url)
                card.post_success(
                    f"{target} installed — pending verification",
                    "Checking channel access… The plugin will load once verified.",
                )

                return

            ok = reason is None
            card.post_success(
                f"{target} installed", install_success_detail(ok, reason or "")
            )

            if not ok:
                msg = f"Installed <b>{_esc(name)}</b> {_esc(version)}."
                self._schedule_relaunch(on_relaunch_needed, msg, reason)

        def on_error(exc):
            card.post_failure(f"{name} installation failed", exc)

        return self._submit_with_card(
            f"Installing {target}…",
            work,
            card,
            f"Installing {target}",
            channel_display_name(channel_url),
            on_success=on_success,
            on_error=on_error,
        )

    def submit_install_version(
        self,
        label,
        dist_name,
        manifest_name,
        version,
        channel_url,
        *,
        work,
        on_relaunch_needed=None,
    ):
        """Unload ``dist_name`` when the job starts, install ``version``, then
        hot-load or re-enable on failure."""
        card = self._make_card()
        target = target_label(label, version)

        def prepare():
            self._unload_for_change(manifest_name, dist_name)

        def on_success(result):
            reason = self._hot_load(dist_name, result.diff)
            ok = reason is None
            card.post_success(
                f"{target} installed", install_success_detail(ok, reason or "")
            )

            if not ok:
                msg = f"Installed <b>{_esc(label)}</b> {_esc(version)}."
                self._schedule_relaunch(on_relaunch_needed, msg, reason)

        def on_error(exc):
            self._reenable_from_disk(dist_name)
            card.post_failure(f"{label} installation failed", exc)

        return self._submit_with_card(
            f"Installing {target}…",
            work,
            card,
            f"Installing {target}",
            channel_display_name(channel_url),
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
        )

    def submit_upgrade(
        self,
        label,
        dist_name,
        manifest_name,
        version,
        channel_url,
        *,
        work,
        on_relaunch_needed=None,
    ):
        """Unload ``dist_name`` when the job starts, upgrade it, then hot-load
        or re-enable on failure."""
        card = self._make_card()
        target = target_label(label, version)

        def prepare():
            self._unload_for_change(manifest_name, dist_name)

        def on_success(result):
            reason = self._hot_load(dist_name, result.diff)
            ok = reason is None
            card.post_success(
                f"{target} upgraded", install_success_detail(ok, reason or "")
            )

            if not ok:
                msg = f"Upgraded <b>{_esc(label)}</b>."
                self._schedule_relaunch(on_relaunch_needed, msg, reason)

        def on_error(exc):
            self._reenable_from_disk(dist_name)
            card.post_failure(f"{label} upgrade failed", exc)

        return self._submit_with_card(
            f"Upgrading {target}…",
            work,
            card,
            f"Upgrading {target}",
            channel_display_name(channel_url),
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
        )

    def submit_uninstall(
        self,
        label,
        dist_name,
        manifest_name,
        *,
        work,
        captured_modules=None,
        on_relaunch_needed=None,
    ):
        """Unload ``dist_name`` when the job starts, uninstall it, then clean up
        removed dependencies or re-enable on failure."""
        card = self._make_card()

        def prepare():
            self._unload_for_change(manifest_name, dist_name)

        def on_success(result):
            reason = self._unload_removed_dependencies(
                result.diff, dist_name, captured_modules=captured_modules
            )
            ok = not result.requires_relaunch and reason is None
            card.post_success(
                f"{label} uninstalled", uninstall_success_detail(ok, reason or "")
            )

            if not ok:
                msg = f"Uninstalled <b>{_esc(label)}</b>."
                self._schedule_relaunch(on_relaunch_needed, msg, reason)

        def on_error(exc):
            self._reenable_from_disk(dist_name)
            card.post_failure(f"{label} uninstall failed", exc)

        return self._submit_with_card(
            f"Uninstalling {label}…",
            work,
            card,
            f"Uninstalling {label}",
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
        )

    def submit_bulk_update(self, updates, *, work):
        """Unload updated plugins when the job starts, run the bulk update, and
        report via card."""
        names = [name for name, _installed, _latest in updates]
        count = len(updates)
        noun = "plugin" if count == 1 else "plugins"
        card = self._make_card()

        def prepare():
            manager = self._resolve_manager()

            if manager is None or self.application is None:
                return

            norm = manager._norm_dist
            updating = {norm(name) for name in names}

            for (
                manifest_name,
                _label,
                dist_name,
                _groups,
            ) in manager.installed_plugins():
                if norm(dist_name) in updating:
                    unload_for_change(
                        manager, self.application, manifest_name, dist_name
                    )

        def on_success(result):
            succeeded, failed = result

            for name, _err in failed:
                self._reenable_from_disk(name)

            refusals = []

            for name, change in succeeded:
                reason = self._hot_load(name, change.diff)

                if reason is not None:
                    refusals.append((name, reason))

            relaunch_reason = "; ".join(
                f"{name}: {reason}" for name, reason in refusals
            )

            if not failed:
                ok = not refusals
                card.post_success(
                    f"Updated {count} {noun}",
                    install_success_detail(ok, relaunch_reason),
                )

                return

            causes = "; ".join(
                f"{name}: {short_error_cause(InstallError(err))}"
                for name, err in failed
            )

            if succeeded:
                detail = causes

                if relaunch_reason:
                    detail = (
                        f"{causes}. {install_success_detail(False, relaunch_reason)}"
                    )

                card.post_failure(
                    f"Updated {len(succeeded)} of {count} plugins", detail
                )
            else:
                card.post_failure("Plugin update failed", causes)

        def on_error(exc):
            for name in names:
                self._reenable_from_disk(name)

            card.post_failure("Plugin update failed", exc)

        return self._submit_with_card(
            f"Updating {count} {noun}…",
            work,
            card,
            f"Updating {count} {noun}",
            ", ".join(names),
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
        )

    def submit_channel_cleanup(self, preferences=None, post_cleanup=None):
        """Queue removing unused added channels from the pixi manifest."""
        prefs_file = getattr(
            getattr(preferences, "preferences", None), "filename", None
        )

        def cleanup():
            current = (
                channels.plugin_channels_preferences(prefs_file) if prefs_file else None
            )
            package_installer.remove_unused_added_channels(preferences=current)

        accepted = self.jobs.submit(
            "Cleaning up removed channel…",
            cleanup,
            on_success=(lambda _r: post_cleanup())
            if post_cleanup is not None
            else None,
        )

        if not accepted:
            logger.warning("Channel cleanup job not queued.")

        return accepted

    def submit_access_reconcile(self, *, defer_unload=False, on_complete=None):
        """Serialize GUI-thread plugin access reconciliation through ``jobs``
        so lock/unlock transitions never overlap with install/uninstall jobs."""

        def _reconcile(_result):
            manager = self._resolve_manager()
            summary = {
                "loaded": [],
                "unloaded": [],
                "deferred_unload": [],
                "locked": [],
            }
            should_defer = (
                bool(defer_unload()) if callable(defer_unload) else bool(defer_unload)
            )

            if manager is not None and self.application is not None:
                summary = manager.reconcile_access(
                    self.application, defer_unload=should_defer
                )

            if on_complete is not None:
                on_complete(summary)

        accepted = self.jobs.submit(
            "Updating plugin access…",
            lambda: None,
            on_success=_reconcile,
            kind="access",
        )

        if not accepted:
            logger.warning("Access reconcile job not queued.")

        return accepted
