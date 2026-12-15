# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""PluginManagementPlugin — runtime plugin management.

Wires the reactive TASK_EXTENSIONS consumer (any plugin added to / removed
from the running application gets its dock panes mounted/unmounted and the
menu bar rebuilt automatically — the UI-side analogue of the message router's
reactive ACTOR_TOPIC_ROUTES handling), offers the PluginGroupManager service
and the IExternalPluginsProvider an environment update re-adds plugins with,
contributes the Tools ▸ Manage Plugins action, restores each group's
persisted enabled state on launch, and then starts the run configuration's
deferred plugins, whose panes show placeholders until then.
"""

# Standard library imports.
from functools import partial

# Third-party imports.
import dramatiq

# Enthought library imports.
from envisage.api import SERVICE_OFFERS, TASK_EXTENSIONS, Plugin, ServiceOffer
from envisage.ui.tasks.api import TaskExtension
from pyface.action.schema.schema_addition import SchemaAddition
from pyface.api import GUI
from traits.api import Any, Bool, Instance, List, Str, observe

# Microdrop package imports.
from message_router.consts import ACTOR_TOPIC_ROUTES
from microdrop_application.consts import PKG as microdrop_application_PKG
from microdrop_status_bar.consts import STATUS_BAR_ICONS
from notifications.consts import (
    NOTIFICATION_CATEGORIES,
    NOTIFICATION_SECTIONS,
    NOTIFICATIONS_PLUGIN_ID,
    show_notifications_panel_publisher,
)
from user_help_plugin.consts import TUTORIAL_ORDER_MANAGEMENT, TUTORIALS, TutorialEntry

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    generate_class_method_dramatiq_listener_actor,
    unregister_dramatiq_listener_actor,
)
from microdrop_utils.environment_update import IExternalPluginsProvider
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE
from microdrop_utils.tasks_runtime_helpers import restore_saved_task_layout

# Local imports.
from . import external_plugins, package_installer
from .consts import (
    ACCESS_LISTENER_ACTOR_NAME,
    ACTOR_TOPIC_DICT,
    LOAD_STATUS_SECTION_ID,
    PLUGIN_ID,
    PLUGIN_MANAGEMENT_CATEGORIES,
    PLUGIN_MANAGEMENT_TUTORIAL_HTML_PATH,
    PKG_name,
)
from .errors import InstallError
from .i_plugin_group_manager import IPluginGroupManager
from .update_controller import show_update_dialog
from .update_model import (
    compute_channels_update_report,
    fetch_added_channel_lists,
    installed_plugin_channels,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class PluginManagementPlugin(Plugin):
    """Reactive pane/menu mounting + the plugin-group manager service + UI."""

    id = PLUGIN_ID
    name = f"{PKG_name} Plugin"

    #: The task whose Tools menu we contribute to.
    task_id_to_contribute_view = Str(f"{microdrop_application_PKG}.task")

    my_service_offers = List(contributes_to=SERVICE_OFFERS)
    contributed_task_extensions = List(contributes_to=TASK_EXTENSIONS)

    #: Help > Tutorials entry for the Manage Plugins window.
    tutorials = List(contributes_to=TUTORIALS)

    #: Cached singleton group manager (lazily built by the service factory).
    _manager = Any()

    #: Shared synchronous ActivationGate (reused from plugin_manager when set).
    _access_gate = Any()

    #: View-layer controller that reactively mounts/unmounts dock panes +
    #: rebuilds the menu bar when TASK_EXTENSIONS change at runtime.
    _live_task_exts = Any()

    #: The plugin load-status indicator while the plugin runs.
    status_bar_icons = List(contributes_to=STATUS_BAR_ICONS)

    #: The plugin load list as the notifications pane's top section.
    notification_sections = List(contributes_to=NOTIFICATION_SECTIONS)

    #: Declared notification categories for background plugin jobs.
    notification_categories = List(
        PLUGIN_MANAGEMENT_CATEGORIES, contributes_to=NOTIFICATION_CATEGORIES
    )

    #: Contributes frontend access-status and protocol-running routes.
    actor_topic_routing = List(contributes_to=ACTOR_TOPIC_ROUTES)

    def _actor_topic_routing_default(self):
        from device_viewer.consts import PROTOCOL_RUNNING

        topics = [*ACTOR_TOPIC_DICT[ACCESS_LISTENER_ACTOR_NAME], PROTOCOL_RUNNING]

        return [{ACCESS_LISTENER_ACTOR_NAME: topics}]

    #: Frontend sanitized channel access model.
    access_model = Instance("plugin_management.access_model.PluginAccessModel")

    #: Frontend Dramatiq subscriber reconciling group access on the GUI thread.
    access_controller = Instance(
        "plugin_management.access_controller.PluginAccessFrontendController"
    )

    #: Plugin-owned FIFO job queue for background environment changes.
    jobs = Instance("plugin_management.jobs_model.PluginJobsModel")

    #: Plugin-owned runner executing post-job GUI work independently of dialogs.
    job_runner = Instance("plugin_management.job_runner.PluginJobRunner")

    #: Keeps the indicator in step with the application's load records.
    _load_status_indicator = Instance(
        "plugin_management.load_status_view.PluginLoadStatusIndicator"
    )

    #: Opens the load-status panel when the indicator is clicked.
    _load_status_controller = Instance(
        "plugin_management.load_status_controller.PluginLoadStatusController"
    )

    #: Starts the run configuration's deferred plugins after launch.
    _deferred_loader = Instance(
        "plugin_management.deferred_loader.DeferredPluginLoader"
    )

    def start(self):
        """Listen for runtime TASK_EXTENSIONS changes so a hot-loaded plugin's
        dock panes get mounted and the menu bar rebuilt reactively (debounced).
        Uses the same registry mechanism connect_extension_point_traits() uses,
        applied as a consumer of the TasksApplication-owned TASK_EXTENSIONS
        extension point. Also contributes the plugin load-status indicator,
        with the deferred plugins already counted as pending."""
        super().start()
        self._contribute_load_status_indicator()
        unregister_dramatiq_listener_actor(ACCESS_LISTENER_ACTOR_NAME)
        generate_class_method_dramatiq_listener_actor(
            listener_name=ACCESS_LISTENER_ACTOR_NAME,
            class_method=self.access_controller.handle_message,
            listener_queue=SESSION_LISTENER_QUEUE,
        )

        # Guard against a double start() (envisage starts a plugin once, but
        # add_extension_point_listener does not dedup — a second registration
        # would fire two reconciles per delta).
        if self._live_task_exts is None:
            from .live_task_extensions import LiveTaskExtensionsController

            self._live_task_exts = LiveTaskExtensionsController(
                application=self.application
            )
            self.application.add_extension_point_listener(
                self._on_task_extensions_changed, TASK_EXTENSIONS
            )

    def stop(self):
        super().stop()
        unregister_dramatiq_listener_actor(ACCESS_LISTENER_ACTOR_NAME)
        self.jobs.shutdown()
        self._withdraw_load_status_indicator()

        try:
            self.application.remove_extension_point_listener(
                self._on_task_extensions_changed, TASK_EXTENSIONS
            )
        except Exception as e:
            logger.debug(f"TASK_EXTENSIONS listener already removed: {e}")

    def _on_task_extensions_changed(self, registry, event):
        """Extension-registry listener: ``listener(registry, event)`` where
        ``event`` is an ExtensionPointChangedEvent carrying added/removed
        TaskExtensions. Forward the delta to the debounced controller."""
        if self._live_task_exts is not None:
            self._live_task_exts.on_changed(list(event.added), list(event.removed))

    # --- plugin load-status indicator ------------------------------------

    def _contribute_load_status_indicator(self):
        """Put the load-status indicator in the status bar.

        Built in ``start()``, like the battery icon: the QApplication exists
        by then, and the status-bar plugin places contributions made before
        its window exists once it builds the bar at application_initialized.
        The records are the application's ``plugin_load_status``.
        """
        if self._load_status_indicator is not None:
            return

        from .load_status_controller import PluginLoadStatusController
        from .load_status_model import PluginLoadStatusPanelModel
        from .load_status_view import PluginLoadStatusIndicator

        status = self.application.plugin_load_status

        # Before the indicator reads the records, so it pulses until the
        # last deferred plugin is in.
        self._deferred_loader.mark_pending()

        self._load_status_indicator = PluginLoadStatusIndicator(status=status)
        self._load_status_controller = PluginLoadStatusController(
            model=PluginLoadStatusPanelModel(status=status)
        )

        widget = self._load_status_indicator.widget
        widget.clicked.connect(self._show_load_status)

        self.status_bar_icons.append(widget)

    def _show_load_status(self):
        """Open the load list: the notifications pane's Plugins section when
        that plugin runs, else the load-status panel."""

        if self.application.get_plugin(NOTIFICATIONS_PLUGIN_ID) is not None:
            show_notifications_panel_publisher.publish(
                {"section_id": LOAD_STATUS_SECTION_ID}
            )

            return

        # The panel is parented to the icon's window, not the icon: the icon's
        # colour style sheet would cascade into every child widget.
        widget = self._load_status_indicator.widget
        self._load_status_controller.show_panel(widget.window())

    def _withdraw_load_status_indicator(self):
        """Close the panel and take the indicator out of the status bar."""
        if self._load_status_indicator is None:
            return

        self._load_status_controller.close_panel()
        self.status_bar_icons.remove(self._load_status_indicator.widget)

        self._load_status_indicator = None
        self._load_status_controller = None

    def _access_model_default(self):
        from .access_model import PluginAccessModel

        return PluginAccessModel()

    def _access_controller_default(self):
        from .access_controller import PluginAccessFrontendController
        from .job_cards import dispatch_access_notice

        return PluginAccessFrontendController(
            model=self.access_model,
            access_gate=self._get_access_gate(),
            job_runner=self.job_runner,
            on_access_notice=dispatch_access_notice,
        )

    def _jobs_default(self):
        from .jobs_model import PluginJobsModel

        return PluginJobsModel()

    def _job_runner_default(self):
        from .job_runner import PluginJobRunner

        return PluginJobRunner(
            jobs=self.jobs,
            application=self.application,
            manager=self._create_plugin_group_manager(),
        )

    @observe("application:window_closing")
    def _confirm_exit_while_jobs_busy(self, event):
        """Ask before quitting while a background plugin change is running."""
        from .job_runner import confirm_exit_while_jobs_busy

        confirm_exit_while_jobs_busy(self.application, self.jobs, event.new)

    def _notification_sections_default(self):
        from .load_status_section import PluginLoadStatusSection

        return [PluginLoadStatusSection(status=self.application.plugin_load_status)]

    # --- group-manager service -----------------------------------------

    def _my_service_offers_default(self):
        return [
            ServiceOffer(
                protocol=IPluginGroupManager,
                factory=self._create_plugin_group_manager,
            ),
            ServiceOffer(
                protocol=IExternalPluginsProvider,
                factory=external_plugins.ExternalPluginsProvider,
            ),
        ]

    def _get_access_gate(self):
        if self._access_gate is not None:
            return self._access_gate

        pm = getattr(self.application, "plugin_manager", None)
        gate = getattr(pm, "access_gate", None)

        if gate is None:
            from microdrop_utils.plugin_access import ActivationGate

            gate = ActivationGate()

            if pm is not None and hasattr(pm, "access_gate"):
                pm.access_gate = gate

        self._access_gate = gate

        return gate

    def _create_plugin_group_manager(self, *args, **kwargs):
        """Factory for the group manager, cached on the plugin so every lookup
        shares one manager (and thus the loaded-group state)."""
        if self._manager is None:
            from .group_manager import PluginGroupManager

            self._manager = PluginGroupManager(
                load_status=self.application.plugin_load_status,
                access_gate=self._get_access_gate(),
            )
        return self._manager

    # --- menu contribution ----------------------------------------------

    def _tutorials_default(self):
        return [
            TutorialEntry(
                title="Plugin Management Tutorial",
                path=PLUGIN_MANAGEMENT_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_MANAGEMENT,
            ),
        ]

    def _contributed_task_extensions_default(self):
        return [
            TaskExtension(
                task_id=self.task_id_to_contribute_view,
                dock_pane_factories=self._placeholder_pane_factories(),
                actions=[
                    SchemaAddition(
                        id="plugin_management.tools_actions",
                        factory=self._tools_actions_group,
                        path="MenuBar/Tools",
                    )
                ],
            )
        ]

    def _placeholder_pane_factories(self):
        """One factory per dock pane a deferred plugin declares.

        The placeholders are created with the window, so its saved layout
        places them once, and each real pane later takes its placeholder's
        place.
        """
        return [
            partial(self._create_placeholder_pane, deferred, dock_pane)
            for deferred in self._deferred_loader.deferred_plugins
            for dock_pane in deferred.dock_panes
        ]

    def _create_placeholder_pane(self, deferred, dock_pane, **traits):
        from .placeholder_pane_model import PlaceholderPaneModel
        from .placeholder_pane_view import DeferredPanePlaceholder

        model = PlaceholderPaneModel(
            pane_name=dock_pane.name, record=self._deferred_loader.record_for(deferred)
        )

        return DeferredPanePlaceholder(
            id=dock_pane.id,
            name=dock_pane.name,
            dock_area=dock_pane.dock_area,
            visible=dock_pane.visible,
            model=model,
            **traits,
        )

    # --- deferred plugins ---------------------------------------------------

    def __deferred_loader_default(self):
        from .deferred_loader import DeferredPluginLoader

        return DeferredPluginLoader(
            application=self.application,
            deferred_plugins=getattr(self.application, "deferred_plugins", []),
            load_status=self.application.plugin_load_status,
            access_gate=self._get_access_gate(),
        )

    @observe("_deferred_loader:finished")
    def _announce_extra_plugins_loaded(self, event):
        """Tell the app every plugin loaded after its initialization is in."""
        self.application.extra_plugins_loaded = True

    def _tools_actions_group(self):
        """Single Manage Plugins action in Tools."""
        from pyface.tasks.action.api import SGroup

        from .menus import ManagePluginsAction

        return SGroup(ManagePluginsAction(), id="plugin_management_actions")

    # --- launch restore ---------------------------------------------------

    #: True once the launch restore has run (it must run exactly once).
    _groups_restored = Bool(False)

    # COLON (not dot) observe: "application:application_initialized" fires only
    # when the application_initialized event fires. The dot form ALSO fires when
    # the intermediate `application` trait is assigned — i.e. at app
    # CONSTRUCTION, before the startup plugins are adoptable, which made this
    # restore enable() duplicate heater plugin instances and crash startup with
    # "duplicate base class HeaterMonitorMixinService".
    @observe("application:application_initialized")
    def _restore_groups_on_launch(self, event):
        """Adopt the startup-composed group plugins, then reconcile every
        group to its persisted enabled flag (or its default_enabled) — so a group
        toggled off in a previous session stays off. Runs exactly once."""
        if self._groups_restored:
            return
        self._groups_restored = True
        manager = self._create_plugin_group_manager()
        try:
            manager.adopt_running(self.application)
            manager.restore_persisted(self.application)
        except Exception:
            logger.exception("plugin-group launch restore failed")

        # Request the backend's current access snapshot now that listeners exist.
        self.access_controller.request_snapshot()

        # The reactive pane mount for any group enabled above is already
        # queued (LiveTaskExtensionsController defers its reconcile), and
        # mounts one pane per turn.
        if self._live_task_exts is None:
            GUI.invoke_later(self._after_launch_restore_mounts)
        else:
            self._live_task_exts.call_when_settled(self._after_launch_restore_mounts)

    def _after_launch_restore_mounts(self):
        """Once the panes of the groups enabled at launch are mounted,
        re-apply the saved layout and start the deferred plugins."""
        # At window creation those panes did not exist yet, so envisage
        # dropped their saved placement (restore_saved_task_layout).
        self._reapply_saved_layout_after_launch_restore()

        # Then the deferred plugins, one at a time; their panes take the
        # places the layout gave their placeholders. extra_plugins_loaded
        # fires when the last one is in (_announce_extra_plugins_loaded).
        self._deferred_loader.start(self._live_task_exts)

    def _reapply_saved_layout_after_launch_restore(self):
        """Give the user back their saved window layout when the enabled
        plugin set is unchanged from the previous session. Only re-applies
        when the launch restore actually hot-mounted panes — a mid-session
        Manage Plugins toggle never re-runs this, so it cannot stomp a live
        arrangement."""
        if self._live_task_exts is None or not self._live_task_exts.has_mounted_panes:
            return
        window = self.application.active_window
        if window is None:
            return
        try:
            restore_saved_task_layout(window, self.application)
        except Exception:
            logger.exception("saved-layout re-apply after launch restore failed")

    #: True once the launch update check has started (runs exactly once).
    _update_check_started = Bool(False)

    @observe("application:application_initialized")
    def _check_plugin_updates_on_launch(self, event):
        """Fetch every plugin channel in the background and, when an
        installed package has an update or new plugins appeared since the
        last launch, show the update dialog. Never blocks launch; offline
        (or any fetch failure) is silent. Colon-observe for the same
        reason as _restore_groups_on_launch above."""
        if self._update_check_started:
            return
        self._update_check_started = True
        self._make_update_check_actor().send()

    def _make_update_check_actor(self):
        """Declare the one-shot update-check actor on the shared broker.

        max_retries=0: a crash escaping the internal guards must not make
        the Retries middleware re-enqueue the check (repeated channel
        fetches, duplicate dialogs) — a failed check just waits for the
        next launch. It goes on this process's own queue: another process
        on the same Redis declares an actor of the same name, and would run
        the check (and show the dialog) for its own installation instead.
        """

        @dramatiq.actor(max_retries=0, queue_name=SESSION_LISTENER_QUEUE)
        def plugin_update_check():
            try:
                public, *added = package_installer.known_channel_urls()

                # Read the previous launch's copy BEFORE the fetch rewrites it.
                old = package_installer.read_cached_index(public)
                new = package_installer.search_channel(public)
                installed = package_installer.installed_plugin_dists()

                # Plugins from added channels are checked against their own
                # channel; channels that fail to list are reported so they do
                # not look up to date.
                added_lists, failed_channels = fetch_added_channel_lists(added)
                report = compute_channels_update_report(
                    [(public, old, new), *added_lists],
                    installed,
                    installed_plugin_channels(),
                    failed_channels=failed_channels,
                )

            except InstallError as e:
                logger.info(f"plugin update check skipped: {e}")
                return
            except Exception:
                # The design promises a silent, log-only skip on ANY failure —
                # e.g. the post-fetch cache write raising OSError (disk full /
                # read-only app home), which is not an InstallError.
                logger.exception("plugin update check failed unexpectedly")
                return

            if not report.has_content:
                logger.info("plugin update check: everything up to date")
                return
            logger.info(
                f"plugin update check: {len(report.updates)} update(s), "
                f"{len(report.new_plugins)} new plugin(s), "
                f"{len(report.failed_channels)} unchecked channel(s)"
            )
            GUI.invoke_later(
                show_update_dialog,
                report,
                self.application,
                self.jobs,
                self.job_runner,
            )

        return plugin_update_check
