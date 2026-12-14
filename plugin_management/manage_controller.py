# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Handler for the Manage Plugins window: the action-button handlers + the
per-row installed-package actions + the UI glue (dialogs, worker-thread
progress, relaunch). The model holds state/logic; this holds the flow. In each
action handler, ``info.object`` is the model.

Per-row actions (open docs / change version / upgrade / uninstall) are driven by
Events on the ``InstalledPackageRow`` objects, fired by the table's glyph and
dropdown columns; ``init`` wires observers on the model's ``installed_rows`` so
those Events land here, where dialogs + threading are allowed.
"""

# Standard library imports.
import webbrowser

# Enthought library imports.
from pyface.qt.QtCore import QTimer
from pyface.qt.QtWidgets import QSplitter, QWidget
from pyface.tasks.api import Task
from traits.api import Bool, Button, Instance, Str, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import (
    YES,
    choose,
    confirm,
    escape_html_multiline,
)
from microdrop_application.dialogs.pyface_wrapper import error as error_dialog

# Microdrop utils imports.
from microdrop_utils.icon_toolbar import style_icon_toolbar
from microdrop_utils.threaded_progress import run_with_wait
from microdrop_utils.traitsui_qt_helpers import SafeCancelTableController

# Local imports.
from .browse_controller import BrowsePluginsHandler
from .browse_model import BrowsePluginsModel
from .browse_view import browse_view
from .consts import UNINSTALL_KEEP_DEPS_CHOICE, UNINSTALL_REMOVE_ALL_CHOICE
from .hot_load import (
    hot_load_installed,
    unload_for_change,
    unload_removed_dependencies,
)
from .package_installer import EnvDiff
from .plugin_dependencies import normalize_package_name
from .relaunch import finish_change

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Even, minimal gap (px) around the Installed Packages collapse button — the
#: HSplit handle width and the pane layout spacing are both set to this.
INSTALLED_SPLIT_GAP = 4


def _esc(s):
    return escape_html_multiline(str(s))


class ManagePluginsController(SafeCancelTableController):
    """Handles the Manage Plugins view's actions over the model (info.object)."""

    task = Instance(Task)

    # --- Installed Packages details-pane collapse (state lives on the handler;
    #     the view binds the button + visible_when to these) ---
    toggle_details = Button()
    details_shown = Bool(False)  # collapsed by default
    details_btn_label = Str("chevron_left")  # points the way the pane moves

    # Guards the version observer while we programmatically revert a
    # cancelled selection (so the revert doesn't re-prompt).
    _suppress_version = Bool(False)

    # --- lifecycle: wire per-row installed-package Events -----------------
    def init(self, info):
        super().init(info)  # Escape deselects instead of closing
        style_icon_toolbar(info.ui.control)
        self._tighten_splitters(info.ui.control)
        return True

    # --- details-pane collapse ---
    @observe("toggle_details")
    def _on_toggle_details(self, event):
        self.details_shown = not self.details_shown

    @observe("details_shown")
    def _on_details_shown(self, event):
        # chevron_right when shown (click collapses it rightward), chevron_left
        # when hidden (click brings it back in).
        self.details_btn_label = (
            "chevron_right" if self.details_shown else "chevron_left"
        )

    def _tighten_splitters(self, control):
        """Shrink the Installed Packages HSplit divider and zero the pane inner
        margins so the collapse button sits flush with an even, minimal gap on
        both sides."""
        if control is None:
            return
        for splitter in control.findChildren(QSplitter):
            splitter.setHandleWidth(INSTALLED_SPLIT_GAP)
            for i in range(splitter.count()):
                pane = splitter.widget(i)
                for widget in [pane, *pane.findChildren(QWidget)]:
                    layout = widget.layout()
                    if layout is not None:
                        layout.setContentsMargins(0, 0, 0, 0)
                        layout.setSpacing(INSTALLED_SPLIT_GAP)

    # --- Apply: live hot-load, no relaunch ---
    def apply_changes(self, info):
        try:
            info.object.apply()
            info.object.refresh()
        except Exception as e:
            logger.exception("apply enable/disable failed")
            error_dialog(parent=None, title="Apply failed", message=str(e))

    # --- Install: open the Browse Plugins dialog (lists the remote channel) ---
    def install_plugin(self, info):
        model = BrowsePluginsModel()
        model.edit_traits(
            view=browse_view,
            handler=BrowsePluginsHandler(task=self.task),
            kind="livemodal",
        )
        # Browse's own hot-load may have registered + enabled a new plugin
        # live; refresh so the Installed Packages table reflects it without
        # requiring the user to close and reopen this dialog.
        self.model.refresh()
        self.model.refresh_installed()

    # --- Refresh Versions: re-fetch the channel, update the dropdowns ---
    def refresh_versions(self, info):
        model = info.object
        self._run(
            model.do_search_channel,
            title="Refreshing versions",
            message="Searching the plugin channel…",
            done=lambda data: model.apply_channel_data(data),
        )

    def do_close(self, info):
        info.ui.dispose()

    # --- per-row installed-package actions -------------------------------
    @observe("model:installed_rows:items:open_docs")
    def _on_open_docs(self, event):
        row = event.object
        if row.doc_url:
            webbrowser.open(row.doc_url)

    @observe("model:installed_rows:items:version")
    def _on_version_selected(self, event):
        if self._suppress_version:
            return
        row = event.object
        new_version, old_version = event.new, event.old
        if not new_version or new_version == old_version:
            return
        # This fires from inside the cell editor's commit; running a modal
        # confirm (nested event loop) + reverting the trait here reentrantly
        # corrupts the item-view mid-edit and crashes Qt. Handle it after the
        # editor has closed.
        QTimer.singleShot(
            0, lambda: self._prompt_install_version(row, new_version, old_version)
        )

    def _prompt_install_version(self, row, new_version, old_version):
        if (
            confirm(
                parent=None,
                title="Install version?",
                message=f"Install <b>{_esc(row.label)}</b> version "
                f"<b>{_esc(new_version)}</b>? This changes the package "
                f"in the environment.",
                cancel=False,
            )
            != YES
        ):
            self._set_row_version(row, old_version)  # revert the dropdown
            return
        label, dist = row.label, row.dist_name
        # Unload + purge first so the new version's code is genuinely
        # importable — an in-place version change hot-loads like an install.
        unload_for_change(
            self.model.manager, self.model.application, row.manifest_name, dist
        )
        self._run(
            lambda: self.model.do_install_version(dist, new_version),
            title="Installing version",
            message=f"Installing {label} {new_version}…",
            done=lambda r: self._finish_install_change(
                f"Installed <b>{_esc(label)}</b> {_esc(new_version)}.", dist, r
            ),
            error=lambda e: self._reenable_from_disk(dist),
        )

    @observe("model:installed_rows:items:upgrade")
    def _on_upgrade(self, event):
        row = event.object
        latest = row.available_versions[0] if row.available_versions else ""
        label, dist = row.label, row.dist_name
        target = f" (<b>{_esc(latest)}</b>)" if latest else ""
        if (
            confirm(
                parent=None,
                title="Upgrade plugin?",
                message=f"Upgrade <b>{_esc(label)}</b> to the latest version{target}?",
                cancel=False,
            )
            != YES
        ):
            return
        unload_for_change(
            self.model.manager, self.model.application, row.manifest_name, dist
        )
        self._run(
            lambda: self.model.do_upgrade(dist),
            title="Upgrading plugin",
            message=f"Upgrading {label}…",
            done=lambda r: self._finish_install_change(
                f"Upgraded <b>{_esc(label)}</b>.", dist, r
            ),
            error=lambda e: self._reenable_from_disk(dist),
        )

    def _dependency_entries(self, dependencies):
        """Resolve ``dependencies`` (``{pkg_name: version}``) against the
        manager's installed plugins, returning ``(display_labels, targets)``
        where ``targets`` is ``[(manifest_name, dist_name), ...]`` in
        dependency order."""
        by_norm = {}

        for dep_manifest, dep_label, dep_dist, _ in self.model.installed_plugins():
            by_norm.setdefault(normalize_package_name(dep_dist), []).append(
                (dep_manifest, dep_label, dep_dist)
            )

        labels = []
        targets = []

        for pkg_name in dependencies:
            entries = by_norm.get(normalize_package_name(pkg_name), ())

            if entries:
                for dep_manifest, dep_label, dep_dist in entries:
                    labels.append(dep_label or pkg_name)
                    targets.append((dep_manifest, dep_dist))
            else:
                labels.append(pkg_name)

        return labels, targets

    @observe("model:installed_rows:items:uninstall")
    def _on_uninstall(self, event):
        row = event.object
        label, dist, manifest = row.label, row.dist_name, row.manifest_name
        dependencies = self.model.removable_plugin_dependencies(dist)

        if not dependencies:
            if (
                confirm(
                    parent=None,
                    title="Uninstall Plugin?",
                    message=f"Uninstall <b>{_esc(label)}</b>? This removes its "
                    f"package from the environment.",
                    cancel=False,
                )
                != YES
            ):
                return

            keep = None
            dep_targets = ()
        else:
            dep_labels, dep_targets = self._dependency_entries(dependencies)
            items = "".join(f"<li>{_esc(dep)}</li>" for dep in dep_labels)
            choice = choose(
                parent=None,
                title="Uninstall Plugin?",
                message=(
                    f"Uninstalling <b>{_esc(label)}</b> will also remove the "
                    f"following plugin(s) installed as its dependencies:"
                    f"<ul>{items}</ul>"
                    f"Choose whether to uninstall only <b>{_esc(label)}</b> "
                    f"and keep the others, or uninstall all of them."
                ),
                choices=(UNINSTALL_KEEP_DEPS_CHOICE, UNINSTALL_REMOVE_ALL_CHOICE),
                cancel=True,
            )

            if choice == UNINSTALL_KEEP_DEPS_CHOICE:
                keep = dependencies
                dep_targets = ()
            elif choice == UNINSTALL_REMOVE_ALL_CHOICE:
                keep = None
            else:
                return

        unloaded_selected = False
        unloaded_deps = []

        try:
            unload_for_change(
                self.model.manager, self.model.application, manifest, dist
            )
            unloaded_selected = True

            for dep_manifest, dep_dist in dep_targets:
                unload_for_change(
                    self.model.manager, self.model.application, dep_manifest, dep_dist
                )

                if dep_dist not in unloaded_deps:
                    unloaded_deps.append(dep_dist)
        except Exception as e:
            logger.exception(f"could not unload '{dist}' before uninstall")

            if unloaded_selected:
                self._reenable_from_disk(dist, unloaded_deps)

            error_dialog(parent=None, title="Uninstalling plugin", message=str(e))

            return

        self._run(
            lambda: self.model.do_uninstall(dist, keep=keep),
            title="Uninstalling plugin",
            message=f"Removing {label}…",
            done=lambda r: self._finish_uninstall_change(
                f"Uninstalled <b>{_esc(label)}</b>.", dist, r, unloaded_deps
            ),
            error=lambda e: self._reenable_from_disk(dist, unloaded_deps),
        )

    # --- helpers ---
    def _run(self, work, *, title, message, done, error=None):
        """Threaded worker + wait dialog. ``error`` (GUI thread) runs before
        the error dialog — recovery first, then tell the user what failed."""

        def _on_error(e):
            if error is not None:
                error(e)
            error_dialog(parent=None, title=title, message=str(e))

        run_with_wait(
            work, title=title, message=message, on_success=done, on_error=_on_error
        )

    def _reenable_from_disk(self, dist_name, dependencies=()):
        """GUI thread: a failed pixi step left the plugin (and any unloaded
        dependency plugins) unloaded + purged while their files are still on
        disk (install rolls back). Re-register and re-enable from disk so the
        failure costs only the error dialog — an empty diff passes the gate,
        and the purge means fresh imports."""
        for name in (*reversed(dependencies), dist_name):
            reason = hot_load_installed(
                self.model.application, self.model.manager, name, EnvDiff({}, {}, {})
            )

            if reason is not None:
                logger.warning(
                    f"could not re-enable '{name}' after a failed change: {reason}"
                )

        self.model.refresh()
        self.model.refresh_installed()

    def _finish_install_change(self, msg_html, dist_name, result):
        """GUI thread: apply an install/upgrade live if safe, rebuild BOTH
        tables (the hot-load may have registered + enabled new groups — a
        stale Groups row would let a later Apply silently disable them), and
        report, naming the refusal reason when a relaunch is still needed."""
        reason = hot_load_installed(
            self.model.application, self.model.manager, dist_name, result.diff
        )
        self.model.refresh()
        self.model.refresh_installed()
        finish_change(self.task, msg_html, reason is None, reason or "")

    def _finish_uninstall_change(self, msg_html, dist_name, result, unloaded_deps=()):
        """GUI thread: unload any plugin dependencies pixi removed alongside
        ``dist_name``, re-enable any up-front unloaded dependencies that pixi
        kept, rebuild both tables, and report the outcome."""
        reason = unload_removed_dependencies(
            self.model.manager, self.model.application, result.diff, dist_name
        )

        if result.diff is not None and unloaded_deps:
            removed = {normalize_package_name(pkg) for pkg in result.diff.removed}

            for dep in reversed(unloaded_deps):
                if normalize_package_name(dep) in removed:
                    continue

                reenable_reason = hot_load_installed(
                    self.model.application,
                    self.model.manager,
                    dep,
                    EnvDiff({}, {}, {}),
                )

                if reenable_reason is not None:
                    logger.warning(
                        f"could not re-enable kept dependency '{dep}' after "
                        f"uninstalling '{dist_name}': {reenable_reason}"
                    )

        self.model.refresh()
        self.model.refresh_installed()

        ok = not result.requires_relaunch and reason is None
        finish_change(self.task, msg_html, ok, reason or "")

    def _set_row_version(self, row, version):
        """Revert a cancelled dropdown selection without re-triggering the
        install prompt."""
        self._suppress_version = True
        try:
            row.version = version
        finally:
            self._suppress_version = False
