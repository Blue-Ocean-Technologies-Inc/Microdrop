# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Envisage plugin wiring for the pluggable protocol tree.

Registers the PROTOCOL_COLUMNS extension point; contributes a dock
pane via TASK_EXTENSIONS. Other plugins contribute IColumn instances
by declaring `List(contributes_to=PROTOCOL_COLUMNS)` in their own
plugin class."""

# Enthought library imports.
from envisage.api import TASK_EXTENSIONS, ExtensionPoint, Plugin
from envisage.ids import PREFERENCES_CATEGORIES, PREFERENCES_PANES
from envisage.ui.tasks.task_extension import TaskExtension
from pyface.action.schema.schema_addition import SchemaAddition
from traits.api import Either, Instance, List, Str, on_trait_change

# Microdrop package imports.
from message_router.consts import ACTOR_TOPIC_ROUTES
from microdrop_application.consts import FILE_MENU_SUBMENUS_GROUP_ID
from microdrop_application.consts import PKG as microdrop_application_PKG
from microdrop_status_bar.consts import STATUS_BAR_ICONS
from notifications.consts import NOTIFICATION_CATEGORIES
from pluggable_protocol_tree.builtins.duration_column import make_duration_column
from pluggable_protocol_tree.builtins.electrodes_column import make_electrodes_column
from pluggable_protocol_tree.builtins.id_column import make_id_column
from pluggable_protocol_tree.builtins.lane_left_column import make_lane_left_column
from pluggable_protocol_tree.builtins.lane_right_column import make_lane_right_column
from pluggable_protocol_tree.builtins.lanes_in_out_column import (
    make_lanes_in_out_column,
)
from pluggable_protocol_tree.builtins.linear_repeats_column import (
    make_linear_repeats_column,
)
from pluggable_protocol_tree.builtins.message_prompt_column import (
    make_message_prompt_column,
)
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.builtins.recentre_column import make_recentre_column
from pluggable_protocol_tree.builtins.repeat_duration_column import (
    make_repeat_duration_column,
)
from pluggable_protocol_tree.builtins.repetitions_column import make_repetitions_column
from pluggable_protocol_tree.builtins.rotation_lock_column import (
    make_rotation_lock_column,
)
from pluggable_protocol_tree.builtins.route_repetitions_column import (
    make_route_repetitions_column,
)
from pluggable_protocol_tree.builtins.routes_column import make_routes_column
from pluggable_protocol_tree.builtins.soft_end_column import make_soft_end_column
from pluggable_protocol_tree.builtins.soft_start_column import make_soft_start_column
from pluggable_protocol_tree.builtins.trail_length_column import (
    make_trail_length_column,
)
from pluggable_protocol_tree.builtins.trail_overlay_column import (
    make_trail_overlay_column,
)
from pluggable_protocol_tree.builtins.type_column import make_type_column
from pluggable_protocol_tree.consts import (
    ACTOR_TOPIC_DICT,
    EXECUTOR_LISTENER_NAME,
    EXPERIMENTS_MENU_ID,
    NOTIFICATION_CATEGORY_SPECS,
    PKG,
    PROTOCOL_COLUMNS,
    PROTOCOL_MENU_ID,
    PROTOCOL_QUICK_ACTIONS,
    PKG_name,
)
from pluggable_protocol_tree.interfaces.i_column import IColumn
from pluggable_protocol_tree.interfaces.i_compound_column import ICompoundColumn
from pluggable_protocol_tree.interfaces.i_quick_action import IQuickAction
from pluggable_protocol_tree.models._compound_adapters import _expand_compound
from pluggable_protocol_tree.services.repo_dir_publishing import RepoDirPublishing
from user_help_plugin.consts import TUTORIAL_ORDER_PROTOCOLS, TUTORIALS, TutorialEntry

# Microdrop utils imports.
from microdrop_utils.mcp_contract import MCP_TOOLS, collect_tool_definitions

# Local imports.
from .consts import (
    PROTOCOL_FILES_TUTORIAL_HTML_PATH,
    PROTOCOL_TREE_TUTORIAL_HTML_PATH,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class PluggableProtocolTreePlugin(RepoDirPublishing, Plugin):
    id = f"{PKG}.plugin"
    name = PKG_name

    #: Envisage extension point — other plugins contribute IColumn /
    #: ICompoundColumn instances here. Named with a leading underscore so
    #: tests can inject contributions directly via `contributed_columns`
    #: (a plain List) without needing a full Envisage application registry.
    #:
    #: The element type is untyped (plain ``List``) on purpose:
    #: ``ICompoundColumn`` is parallel to (not a subtype of) ``IColumn``,
    #: so a typed ``List(Instance(IColumn))`` would raise TraitError
    #: whenever any plugin contributes a compound column, dropping every
    #: other contribution along with it. ``_assemble_columns`` dispatches
    #: on ``isinstance(c, ICompoundColumn)`` to expand compounds and
    #: keep plain columns as-is.
    _column_extension_point = ExtensionPoint(
        List(Either(IColumn, ICompoundColumn)),
        id=PROTOCOL_COLUMNS,
        desc="Columns contributed by other plugins (IColumn or ICompoundColumn).",
    )

    #: Plain list — set directly in tests; populated from the extension
    #: point at plugin start in a live application.
    contributed_columns = List(desc="Columns contributed by other plugins")

    #: Envisage extension point — sibling plugins contribute
    #: IQuickAction instances rendered as buttons on the tree's
    #: quick-actions toolbar. Tree plugin itself contributes none.
    _quick_action_extension_point = ExtensionPoint(
        List(Instance(IQuickAction)),
        id=PROTOCOL_QUICK_ACTIONS,
        desc="IQuickAction instances contributed by sibling plugins.",
    )

    contributed_quick_actions = List(
        desc="Quick actions contributed by other plugins (populated "
        "from the extension point at plugin start, and again whenever a "
        "contributing plugin is added or removed)."
    )

    # Standard plumbing
    actor_topic_routing = List([ACTOR_TOPIC_DICT], contributes_to=ACTOR_TOPIC_ROUTES)

    task_id_to_contribute_view = Str(f"{microdrop_application_PKG}.task")
    contributed_task_extensions = List(contributes_to=TASK_EXTENSIONS)

    # Protocol Settings tab (#419) — the tree's own category id, ordered
    # like the legacy grid tab (after Device Viewer, before Peripheral
    # Settings). Imports are local so plugin import stays light (the pane
    # pulls traitsui).
    preferences_panes = List(contributes_to=PREFERENCES_PANES)
    preferences_categories = List(contributes_to=PREFERENCES_CATEGORIES)

    notification_categories = List(
        NOTIFICATION_CATEGORY_SPECS, contributes_to=NOTIFICATION_CATEGORIES
    )

    #: The AutoSave switch, added by the dock pane when it mounts; the
    #: microdrop_status_bar plugin places it in the app status bar.
    status_bar_icons = List(contributes_to=STATUS_BAR_ICONS)

    #: Device-viewer sync controller and the row manager it wraps, built at
    #: plugin start and handed to the dock pane when it mounts.
    sync = Instance(
        "pluggable_protocol_tree.services.device_viewer_sync.DeviceViewerSyncController"
    )

    #: Mirrors the protocol to the other GUI on this Redis (a laptop joined
    #: to a portable); built with its listener at plugin start, like sync.
    protocol_mirror = Instance(
        "pluggable_protocol_tree.services.protocol_mirror_controller."
        "ProtocolMirrorController"
    )

    #: Starts, controls and follows runs for other code; built with the
    #: mirror at plugin start and attached by the dock pane.
    run_service = Instance(
        "pluggable_protocol_tree.services.protocol_run_service.ProtocolRunService"
    )

    #: Protocol run tools, served by the MCP plugin where it is loaded.
    mcp_tools = List(contributes_to=MCP_TOOLS)

    def _mcp_tools_default(self):
        from pluggable_protocol_tree.mcp import run_tools

        return collect_tool_definitions(run_tools)

    def _preferences_panes_default(self):
        from pluggable_protocol_tree.services.preferences import (
            ProtocolPreferencesPane,
        )

        return [ProtocolPreferencesPane]

    def _preferences_categories_default(self):
        from pluggable_protocol_tree.services.preferences import (
            protocol_tree_tab,
        )

        return [protocol_tree_tab]

    def _contributed_task_extensions_default(self):
        from pluggable_protocol_tree.menus import (
            experiments_menu_factory,
            protocol_menu_factory,
        )

        return [
            TaskExtension(
                task_id=self.task_id_to_contribute_view,
                dock_pane_factories=[self._make_dock_pane],
                actions=[
                    # Pyface resolves after= against the additions' own ids,
                    # not their menus', so each addition repeats its menu id.
                    SchemaAddition(
                        id=EXPERIMENTS_MENU_ID,
                        factory=experiments_menu_factory,
                        path=f"MenuBar/File/{FILE_MENU_SUBMENUS_GROUP_ID}",
                    ),
                    SchemaAddition(
                        id=PROTOCOL_MENU_ID,
                        factory=protocol_menu_factory,
                        path=f"MenuBar/File/{FILE_MENU_SUBMENUS_GROUP_ID}",
                        after=EXPERIMENTS_MENU_ID,
                    ),
                ],
            ),
        ]

    def _make_dock_pane(self, *args, **kwargs):
        from pluggable_protocol_tree.views.dock_pane import PluggableProtocolDockPane

        quick_actions = self._assemble_quick_actions()

        if self.sync is None:
            return PluggableProtocolDockPane(
                columns=self._assemble_columns(),
                quick_actions=quick_actions,
                *args,
                **kwargs,
            )

        # The pane's columns must be the very objects the manager holds.
        manager = self.sync.row_manager

        return PluggableProtocolDockPane(
            columns=list(manager.columns),
            manager=manager,
            sync=self.sync,
            protocol_mirror=self.protocol_mirror,
            run_service=self.run_service,
            quick_actions=quick_actions,
            *args,
            **kwargs,
        )

    def _declare_listeners(self):
        """Declare the tree's dramatiq actors at plugin start.

        The router routes to them from the moment it starts, and the
        device viewer publishes while the window is still being built — a
        message that reaches the worker before its actor exists is
        dead-lettered, not retried. So the sync controller (with the row
        manager it wraps) is built here and handed to the dock pane later.
        """
        from pluggable_protocol_tree.models.row_manager import RowManager
        from pluggable_protocol_tree.services.device_viewer_sync import (
            DeviceViewerSyncController,
        )

        # Importing the module declares its module-level logging actor.
        from pluggable_protocol_tree.services.logging import listener  # noqa: F401
        from pluggable_protocol_tree.services.protocol_mirror_controller import (
            ProtocolMirrorController,
        )
        from pluggable_protocol_tree.services.protocol_run_service import (
            ProtocolRunService,
        )

        self.sync = DeviceViewerSyncController(
            row_manager=RowManager(columns=self._assemble_columns())
        )

        self.protocol_mirror = ProtocolMirrorController(manager=self.sync.row_manager)
        self.protocol_mirror.declare_listener()
        self.run_service = ProtocolRunService(mirror=self.protocol_mirror)

    def _assemble_columns(self):
        builtins = [
            make_type_column(),
            make_id_column(),
            make_name_column(),
            make_repetitions_column(),
            make_route_repetitions_column(),
            make_duration_column(),
            make_electrodes_column(),
            make_routes_column(),
            make_trail_length_column(),
            make_trail_overlay_column(),
            make_soft_start_column(),
            make_soft_end_column(),
            make_repeat_duration_column(),
            make_linear_repeats_column(),
            make_lane_left_column(),
            make_lane_right_column(),
            make_lanes_in_out_column(),
            make_rotation_lock_column(),
            make_recentre_column(),
            make_message_prompt_column(),
        ]
        try:
            contributed = list(self.contributed_columns)
        except Exception:
            contributed = []  # no extension registry attached (e.g. headless)
        out = []
        for c in builtins + contributed:
            if isinstance(c, ICompoundColumn):
                out.extend(_expand_compound(c))
            else:
                out.append(c)

        # The tree's table is a DataFrame keyed by col_id; a second column
        # with the same id would make its columns non-unique and break every
        # scalar lookup on it. First one wins, builtins first.
        seen, unique = set(), []

        for column in out:
            if column.model.col_id in seen:
                logger.warning(
                    f"Protocol tree: dropping a second column with id "
                    f"{column.model.col_id!r}"
                )
                continue

            seen.add(column.model.col_id)
            unique.append(column)

        return unique

    def _assemble_quick_actions(self):
        """Return contributed quick actions in deterministic order
        (priority then action_id)."""
        try:
            actions = list(self.contributed_quick_actions)
        except Exception:
            actions = []
        return sorted(actions, key=lambda a: (a.priority, a.action_id))

    def start(self):
        """Populate contributed_columns from the extension point, then
        contribute the executor listener's topics to the message router's
        routing extension point. Called by Envisage at plugin start, after
        extension points have resolved."""
        super().start()
        # Wire the registry's extension-point listeners to this plugin's
        # traits so the _items handlers below fire when a column or
        # quick-action contributing plugin is added/removed at runtime
        # (magnet hot load/unload, deferred plugins). Opt-in
        # — Envisage never calls it for you — and only possible once the
        # plugin is attached to the application.
        self.connect_extension_point_traits()
        # Pull contributions from the Envisage extension point into the
        # plain contributed_columns list so _assemble_columns sees them.
        try:
            self.contributed_columns = list(self._column_extension_point)
        except Exception as e:
            # Don't swallow silently — a TraitError here used to drop
            # every contribution from every plugin and surface only as
            # an empty dock pane. Log it so the developer sees it.
            logger.warning(f"failed to read PROTOCOL_COLUMNS extension point: {e}")
        try:
            self.contributed_quick_actions = list(self._quick_action_extension_point)
        except Exception as e:
            logger.warning(
                f"failed to read PROTOCOL_QUICK_ACTIONS extension point: {e}"
            )

        self._declare_listeners()
        self._start_protocol_repo_dir_publisher()

        try:
            # The executor's wait topics depend on the assembled column set,
            # so they can't sit in the static ACTOR_TOPIC_DICT contribution —
            # publish them at start. Works in either start order: a router
            # that starts later reads the full contribution list; one that
            # started earlier picks the change up via its extension-point
            # change handler.
            self._resync_executor_topics()
        except Exception as e:
            # If the router already started, the reassignment subscribes
            # synchronously through its change handler — Redis briefly
            # unreachable at startup shouldn't block the plugin from
            # contributing its dock pane. The protocol itself can't run
            # without Redis but the UI should still mount so the user
            # gets a meaningful error on play, not a missing pane.
            logger.warning(
                f"failed to contribute executor listener subscriptions "
                f"(Redis unreachable?): {e}"
            )

    def stop(self):
        """Stop the protocol mirror's input-lock watch (hot unload, exit)."""

        if self.protocol_mirror is not None:
            self.protocol_mirror.stop()

        self._stop_protocol_repo_dir_publisher()

        super().stop()

    # --- runtime column hot load/unload ------------------------------

    @on_trait_change("_column_extension_point_items")
    def _on_column_extension_point_changed(self, event):
        """A plugin contributing PROTOCOL_COLUMNS was added or removed while
        the app is running (magnet hot load/unload). Re-snapshot the
        contributed columns, resync the executor's wait topics for the new
        column set, and rebuild the live dock pane's columns in place so the
        column appears/disappears without a restart.

        The synthetic ``_items`` event needs ``on_trait_change`` (observe()
        rejects the name — no real trait exists); ``event`` is the
        ExtensionPointChangedEvent. Mirrors message_router/plugin.py."""
        logger.info(
            f"PROTOCOL_COLUMNS changed: added={event.added}, "
            f"removed={event.removed}, index={event.index}"
        )
        try:
            self.contributed_columns = list(self._column_extension_point)
        except Exception as e:
            logger.warning(f"failed to re-read PROTOCOL_COLUMNS: {e}")
            return
        self._resync_executor_topics()
        self._refresh_live_dock_pane()

    @on_trait_change("_quick_action_extension_point_items")
    def _on_quick_action_extension_point_changed(self, event):
        """A plugin contributing PROTOCOL_QUICK_ACTIONS was added or removed
        while the app is running. Re-snapshot the contributed actions and swap
        the live dock pane's buttons in place; a pane built later reads the
        snapshot when it is made. ``on_trait_change`` for the same reason as
        the column handler above."""
        logger.info(
            f"PROTOCOL_QUICK_ACTIONS changed: +{len(event.added)} -{len(event.removed)}"
        )

        try:
            self.contributed_quick_actions = list(self._quick_action_extension_point)

        except Exception as e:
            logger.warning(f"failed to re-read PROTOCOL_QUICK_ACTIONS: {e}")
            return

        pane = self._live_dock_pane()

        if pane is not None:
            pane.rebuild_quick_actions(self._assemble_quick_actions())

    def _resync_executor_topics(self):
        """Republish the full actor-topic routing contribution for the current
        column set. The executor listener's wait topics depend on the assembled
        columns (the magnet column adds ZStage ack topics); a wholesale
        reassignment lets the message router diff old vs new and add/retract
        subscriptions in a single change event."""
        routing = [ACTOR_TOPIC_DICT]
        executor_topics = sorted(
            {
                topic
                for col in self._assemble_columns()
                for topic in (col.handler.wait_for_topics or [])
            }
        )
        if executor_topics:
            routing.append({EXECUTOR_LISTENER_NAME: executor_topics})
        self.actor_topic_routing = routing

    def _live_dock_pane(self):
        """This plugin's dock pane on the app window, or None with no GUI
        window yet (headless/tests) or no pane mounted."""
        application = self.application
        window = getattr(application, "active_window", None)

        if window is None:
            windows = getattr(application, "windows", None) or []
            window = windows[0] if windows else None

        if window is None:
            return None

        return window.get_dock_pane("pluggable_protocol_tree.dock_pane")

    def _refresh_live_dock_pane(self):
        """Rebuild this plugin's live dock-pane columns in place. With no GUI
        window yet (headless/tests) or no pane mounted, only the plugin-owned
        row manager is brought up to date, so a pane mounted later gets the
        current column set."""
        pane = self._live_dock_pane()

        if pane is not None:
            pane.rebuild_columns(self._assemble_columns())

        elif self.sync is not None:
            logger.debug("protocol dock pane not mounted; updating its columns")
            self.sync.row_manager.set_columns(self._assemble_columns())

    #: Help > Tutorials entries for this plugin's panes.
    tutorials = List(contributes_to=TUTORIALS)

    def _tutorials_default(self):
        return [
            TutorialEntry(
                title="Protocol Tree Tutorial",
                path=PROTOCOL_TREE_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_PROTOCOLS,
            ),
            TutorialEntry(
                title="Protocol Files & Experiments Tutorial",
                path=PROTOCOL_FILES_TUTORIAL_HTML_PATH,
                order=TUTORIAL_ORDER_PROTOCOLS + 10,
            ),
        ]
