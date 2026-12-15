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
import threading
import weakref
import webbrowser

# Enthought library imports.
from pyface.api import GUI
from pyface.qt.QtCore import QTimer
from pyface.qt.QtWidgets import QPushButton, QSplitter, QWidget
from pyface.tasks.api import Task
from traits.api import Any, Bool, Button, Instance, Int, Str, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import (
    YES,
    choose,
    confirm,
    escape_html_multiline,
)
from microdrop_application.dialogs.pyface_wrapper import error as error_dialog

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_CHEVRON_LEFT, ICON_CHEVRON_RIGHT

# Microdrop utils imports.
from microdrop_utils.icon_toolbar import style_icon_toolbar
from microdrop_utils.traitsui_qt_helpers import SafeCancelTableController

# Local imports.
from . import package_installer
from .browse_channels_model import BrowseChannelsModel
from .browse_controller import BrowseChannelsController
from .browse_view import browse_view
from .consts import UNINSTALL_KEEP_DEPS_CHOICE, UNINSTALL_REMOVE_ALL_CHOICE
from .dialog_styles import html_theme_css
from .dialog_touch_theme import attach_dialog_touch_theme
from .hot_load import capture_dist_top_modules
from .job_runner import PluginJobRunner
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

    #: Plugin-owned runner for background environment jobs (standalone default).
    job_runner = Instance(PluginJobRunner)

    #: When True (default), ``init`` populates installed rows from conda-meta.
    auto_load_installed = Bool(True)

    #: True once the dialog has closed; guards against late updates/relaunch prompts.
    _closed = Bool(False)

    #: Latest-request-wins counter for background installed-list loads.
    _installed_request_id = Int(0)

    #: Latest-request-wins counter for background channel version refreshes.
    _versions_request_id = Int(0)

    # --- Tab-scoped action buttons (Apply on Available Groups, Refresh on
    #     Installed Packages) ---
    apply_groups = Button("Apply")
    refresh_installed_btn = Button()

    # --- Installed Packages details-pane collapse (state lives on the handler;
    #     the view binds the button + visible_when to these) ---
    toggle_details = Button()
    details_shown = Bool(False)  # collapsed by default
    details_btn_label = Str(ICON_CHEVRON_LEFT)  # points the way the pane moves

    # Guards the version observer while we programmatically revert a
    # cancelled selection (so the revert doesn't re-prompt).
    _suppress_version = Bool(False)

    #: Retained Qt event filter for touch sizing, accessibility, and palette.
    _touch_theme_filter = Any()
    _control = Any()

    def _runner(self):
        if self.job_runner is not None:
            return self.job_runner

        return PluginJobRunner(
            jobs=self.model.jobs,
            application=self.model.application,
            manager=self.model.manager,
        )

    def _relaunch_if_open(self):
        controller_ref = weakref.ref(self)

        def offer(msg_html, reason):
            controller = controller_ref()

            if controller is None or controller._closed:
                return

            finish_change(controller.task, msg_html, False, reason)

        return offer

    # --- lifecycle: wire per-row installed-package Events -----------------
    def init(self, info):
        super().init(info)  # Escape deselects instead of closing
        self._control = getattr(info.ui, "control", None)
        self.model.details_css = html_theme_css()
        style_icon_toolbar(self._control)
        self._tighten_splitters(self._control)
        self._touch_theme_filter = attach_dialog_touch_theme(
            self._control, on_refresh=self._on_touch_or_palette_refresh
        )
        self._sync_details_tooltip()

        if self.auto_load_installed:
            self._load_installed_rows()

        return True

    def _on_touch_or_palette_refresh(self, touch):
        if self._closed or self.model is None:
            return

        self.model.details_css = html_theme_css()

    def closed(self, info, is_ok):
        self._closed = True

        if self._touch_theme_filter is not None:
            self._touch_theme_filter.detach()
            self._touch_theme_filter = None

        self.model.jobs = None
        self._control = None

    @observe("model:jobs:completed")
    def _on_job_completed(self, event):
        if self._closed:
            return

        self.model.refresh()
        self._load_installed_rows()

    def _load_installed_rows(self, message="Loading installed plugins…"):
        """Read conda-meta and dist-info on a background thread (latest wins)."""
        self._installed_request_id += 1
        req_id = self._installed_request_id
        plugins = self.model.installed_plugins()
        self.model.loading_installed = True
        self.model.loading_installed_message = message

        def worker():
            try:
                data = self.model.fetch_installed_rows_data(plugins)
                error = None
            except Exception as exc:
                data = None
                error = exc

            GUI.invoke_later(self._finish_installed_load, req_id, data, error)

        threading.Thread(
            target=worker, name="plugin-installed-list", daemon=True
        ).start()

    def _finish_installed_load(self, req_id, data, error):
        if self._closed or req_id != self._installed_request_id:
            return

        self.model.loading_installed = False
        self.model.loading_installed_message = ""

        if error is not None:
            logger.error(f"Could not load installed plugins: {error}")

            return

        self.model.apply_installed_rows_data(data)

    # --- details-pane collapse ---
    @observe("toggle_details")
    def _on_toggle_details(self, event):
        self.details_shown = not self.details_shown

    @observe("details_shown")
    def _on_details_shown(self, event):
        # chevron_right when shown (click collapses it rightward), chevron_left
        # when hidden (click brings it back in).
        self.details_btn_label = (
            ICON_CHEVRON_RIGHT if self.details_shown else ICON_CHEVRON_LEFT
        )
        self._sync_details_tooltip()

    def _sync_details_tooltip(self):
        if self._control is None:
            return

        tip = "Hide details" if self.details_shown else "Show details"

        for button in self._control.findChildren(QPushButton):
            if button.toolTip() in ("Show details", "Hide details"):
                button.setToolTip(tip)
                button.setAccessibleName(tip)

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
    @observe("apply_groups")
    def _on_apply_groups(self, event):
        self._apply_changes(self.model)

    def apply_changes(self, info):
        self._apply_changes(info.object)

    def _apply_changes(self, model):
        try:
            model.apply()
            model.refresh()
        except Exception as e:
            logger.exception("apply enable/disable failed")
            error_dialog(parent=None, title="Apply failed", message=str(e))

    # --- Install: open the Browse Plugins dialog (a tab per channel) ---
    def _open_browse_for_channel(self, channel_url=""):
        browse_model = BrowseChannelsModel(jobs=self.model.jobs)

        if channel_url:
            browse_model.select_channel(channel_url)

        browse = BrowseChannelsController(
            model=browse_model,
            task=self.task,
            job_runner=self._runner(),
        )
        browse.edit_traits(view=browse_view, kind="livemodal")
        # Browse's own hot-load may have registered + enabled a new plugin
        # live; refresh so the Installed Packages table reflects it without
        # requiring the user to close and reopen this dialog.
        self.model.refresh()

        if self.auto_load_installed:
            self._load_installed_rows()

    def install_plugin(self, info):
        self._open_browse_for_channel()

    # --- Refresh Versions: re-fetch the channel, update the dropdowns ---
    @observe("refresh_installed_btn")
    def _on_refresh_installed_btn(self, event):
        self._start_versions_refresh(self.model)

    def refresh_versions(self, info):
        self._start_versions_refresh(info.object)

    def _start_versions_refresh(self, model):
        self._versions_request_id += 1
        req_id = self._versions_request_id
        model.loading_installed = True
        model.loading_installed_message = "Refreshing available versions…"

        def worker():
            try:
                data = model.do_search_channel_with_status()
                error = None
            except Exception as exc:
                data = None
                error = exc

            GUI.invoke_later(self._finish_versions_refresh, req_id, data, error)

        threading.Thread(
            target=worker, name="plugin-versions-refresh", daemon=True
        ).start()

    def _finish_versions_refresh(self, req_id, data, error):
        if self._closed or req_id != self._versions_request_id:
            return

        self.model.loading_installed = False
        self.model.loading_installed_message = ""

        if error is not None:
            error_dialog(parent=None, title="Refreshing versions", message=str(error))

            return

        by_channel, channel_states = data
        self.model.apply_channel_data(by_channel, channel_states=channel_states)

    def do_close(self, info):
        info.ui.dispose()

    # --- per-row installed-package actions -------------------------------
    @observe("model:installed_rows:items:sign_in")
    def _on_row_sign_in(self, event):
        row = event.object
        QTimer.singleShot(
            0, lambda url=row.channel_url: self._open_browse_for_channel(url)
        )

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

        if getattr(self.model, "busy", False):
            self._set_row_version(row, old_version)

            return
        # This fires from inside the cell editor's commit; running a modal
        # confirm (nested event loop) + reverting the trait here reentrantly
        # corrupts the item-view mid-edit and crashes Qt. Handle it after the
        # editor has closed.
        QTimer.singleShot(
            0, lambda: self._prompt_install_version(row, new_version, old_version)
        )

    def _prompt_install_version(self, row, new_version, old_version):
        if getattr(self.model, "busy", False):
            self._set_row_version(row, old_version)

            return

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
        channel_url = row.channel_url

        if not self._runner().submit_install_version(
            label,
            dist,
            row.manifest_name,
            new_version,
            channel_url,
            work=lambda: package_installer.reinstall_from_channel(
                dist, channel_url, version=new_version
            ),
            on_relaunch_needed=self._relaunch_if_open(),
        ):
            self._set_row_version(row, old_version)

    @observe("model:installed_rows:items:upgrade")
    def _on_upgrade(self, event):
        if getattr(self.model, "busy", False):
            return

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

        channel_url = row.channel_url
        self._runner().submit_upgrade(
            label,
            dist,
            row.manifest_name,
            latest,
            channel_url,
            work=lambda: package_installer.upgrade_package(dist, channel_url),
            on_relaunch_needed=self._relaunch_if_open(),
        )

    def _dependency_labels(self, dependencies):
        """Display labels for ``dependencies`` (``{pkg_name: version}``),
        falling back to the package name."""
        by_norm = {}

        for _, dep_label, dep_dist, _ in self.model.installed_plugins():
            by_norm.setdefault(normalize_package_name(dep_dist), []).append(dep_label)

        return [
            dep_label or pkg_name
            for pkg_name in dependencies
            for dep_label in by_norm.get(normalize_package_name(pkg_name), (pkg_name,))
        ]

    @observe("model:installed_rows:items:uninstall")
    def _on_uninstall(self, event):
        if getattr(self.model, "busy", False):
            return

        row = event.object
        label, dist, manifest = row.label, row.dist_name, row.manifest_name
        dependencies = self.model.removable_plugin_dependencies(dist)

        captured_modules = None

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
        else:
            dep_labels = self._dependency_labels(dependencies)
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
            elif choice == UNINSTALL_REMOVE_ALL_CHOICE:
                keep = None
                captured_modules = capture_dist_top_modules(dependencies)
            else:
                return

        self._runner().submit_uninstall(
            label,
            dist,
            manifest,
            work=lambda: package_installer.uninstall_package(dist, keep=keep),
            captured_modules=captured_modules,
            on_relaunch_needed=self._relaunch_if_open(),
        )

    # --- helpers ---
    def _set_row_version(self, row, version):
        """Revert a cancelled dropdown selection without re-triggering the
        install prompt."""
        self._suppress_version = True
        try:
            row.version = version
        finally:
            self._suppress_version = False
