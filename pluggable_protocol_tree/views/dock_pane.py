# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pyface TaskPane hosting ProtocolTreePane.

Receives its column set from the plugin on construction and constructs
the experiment + sticky-note services from the live Envisage
application so the experiment-bar buttons drive real handlers."""

# Standard library imports.
import html as _html
import json
import threading
import time
from functools import wraps

# Third-party imports.
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.schedulers.base import STATE_PAUSED, STATE_RUNNING, STATE_STOPPED
from apscheduler.triggers.interval import IntervalTrigger

# Enthought library imports.
from pyface.api import GUI
from pyface.tasks.api import TraitsDockPane
from traits.api import Any, Bool, Event, Float, Instance, List, Str, observe

# Microdrop package imports.
from device_viewer.consts import PROTOCOL_RUNNING
from microdrop_application.dialogs.pyface_wrapper import (
    NO,
    YES,
    confirm,
    escape_html_multiline,
    format_traceback_detail,
    information,
)
from microdrop_application.dialogs.pyface_wrapper import (
    error as error_dialog,
)
from microdrop_application.helpers import is_advanced_mode
from notifications.consts import LOG_RECORDED_EXTRA
from pluggable_protocol_tree.consts import (
    ACK_WAIT_FOREVER,
    ELECTRODES_STATE_APPLIED,
    ELECTRODES_STATE_CHANGE,
    PHASE_NAVIGATION_MODE,
    PHASE_NAVIGATION_REQUEST,
    PKG,
    PORTABLE_IN_CONTROL_TOOLTIP,
    PROTOCOL_END_MESSAGE_KEY,
    PROTOCOL_START_MESSAGE_KEY,
    RUN_ACTION_PAUSE,
    RUN_ACTION_START,
    RUN_ACTION_STOP,
    RUN_ACTION_TOGGLE_PAUSE,
    RUN_REFUSED_NOTICE_MS,
)
from pluggable_protocol_tree.execution.events import PauseEvent
from pluggable_protocol_tree.execution.exceptions import StepExecutionError
from pluggable_protocol_tree.execution.executor import ProtocolExecutor
from pluggable_protocol_tree.execution.lifecycle.logging import LoggingHandler
from pluggable_protocol_tree.execution.lifecycle.realtime_mode import (
    RealtimeModeHandler,
)
from pluggable_protocol_tree.execution.listener import next_message_event
from pluggable_protocol_tree.execution.signals import ExecutorSignals
from pluggable_protocol_tree.interfaces.i_column import IColumn
from pluggable_protocol_tree.models.protocol_messages import protocol_messages
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.preflight.host import PreflightHost
from pluggable_protocol_tree.services.device_viewer_sync import (
    DeviceViewerSyncController,
)
from pluggable_protocol_tree.services.experiment_manager import ExperimentManager
from pluggable_protocol_tree.services.logging.controller import (
    ProtocolLoggingController,
)
from pluggable_protocol_tree.services.preferences import ProtocolPreferences
from pluggable_protocol_tree.services.protocol_history import ProtocolHistory
from pluggable_protocol_tree.services.protocol_mirror_controller import (
    ProtocolMirrorController,
)
from pluggable_protocol_tree.services.protocol_run_service import ProtocolRunService
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)
from pluggable_protocol_tree.services.protocol_status_controller import (
    ProtocolStatusController,
)
from pluggable_protocol_tree.services.repeat_duration_reconciler import (
    clamp_trail_overlay_for_row,
    reconcile_repeat_duration_for_row,
)
from pluggable_protocol_tree.views.navigation_bar import STATUS_POLL_INTERVAL_MS
from pluggable_protocol_tree.views.protocol_message_dialogs import (
    StartMessageDialog,
    show_end_message,
    wait_for_electrode_clear,
)
from pluggable_protocol_tree.views.protocol_tree_pane import (
    PREVIEW_COMPLETE_TOAST_MS,
    RUN_OUTCOME_ABORTED,
    RUN_OUTCOME_ERROR,
    RUN_OUTCOME_FINISHED,
    ProtocolTreePane,
)
from pluggable_protocol_tree.views.quick_action_bar import QuickActionsController
from pluggable_protocol_tree.views.status_bar_widgets import ProtocolStatusBarWidgets
from pluggable_protocol_tree.views.timeline_bar import collapse_phase_view

# Microdrop style imports.
from microdrop_style.colors import DIALOG_ERROR_TEXT_COLOR

# Microdrop utils imports.
from microdrop_utils.decorators import attempt_func_execution_with_error_dialog
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.remote_join import is_joined_remote
from microdrop_utils.sticky_notes import StickyWindowManager

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# The status-time poll job runs at 10 Hz; silence APScheduler's per-execution
# logs so it doesn't flood the log.
get_logger("apscheduler.executors.default").setLevel(level="WARNING")

_EXITED = False


def _marks_run_finishing(handler):
    """Keep ``protocol_state_tracker.is_finishing`` set while a run-ended
    ``handler`` runs: its dialogs spin the event loop with the buttons already
    idle, so a requested start could otherwise slip in under them."""

    @wraps(handler)
    def marked(self, event=None):
        tracker = self.protocol_state_tracker
        was_finishing = tracker.is_finishing
        tracker.is_finishing = True

        try:
            handler(self, event)
        finally:
            tracker.is_finishing = was_finishing

    return marked


class PluggableProtocolDockPane(TraitsDockPane):
    id = "pluggable_protocol_tree.dock_pane"
    name = Str("Protocol (pluggable)")

    columns = List(Instance(IColumn))
    manager = Instance(RowManager)

    #: The tree view, built by create_contents — None until the pane mounts.
    _pane = Instance(ProtocolTreePane)

    sync = Instance(DeviceViewerSyncController)

    #: Mirrors the protocol to the other GUI on this Redis; handed in by the
    #: plugin, None in a standalone pane.
    protocol_mirror = Instance(ProtocolMirrorController)

    #: Lets other code (the MCP tools) start and follow runs; handed in by the
    #: plugin, None in a standalone pane.
    run_service = Instance(ProtocolRunService)

    sticky_manager = Instance(StickyWindowManager)
    experiment_manager = Instance(ExperimentManager)
    quick_actions = List(desc="Quick actions to mount under the tree.")
    protocol_state_tracker = Instance(PluggableProtocolStateTracker)

    #: Undo/redo of protocol edits (#967), shared with the tree pane.
    protocol_history = Instance(ProtocolHistory)

    #: Links the executor's Qt signals to the status model and binds the
    #: status bar to it (issue #467). The dock pane is the app's HasTraits
    #: composition root that "sets up the link" between Qt and the model.
    status_controller = Instance(ProtocolStatusController)
    #: 10 Hz background job that ticks the live status-bar time readouts. It
    #: runs on its own thread and only fires ``time_update_event`` — the actual
    #: widget writes happen on the GUI thread via the dispatch="ui" observer.
    _protocol_poll_scheduler = Instance(
        BackgroundScheduler, desc="Ticks the status-bar time readouts at 10 Hz"
    )
    #: Fired (carrying time.monotonic()) on each poll tick from the scheduler's
    #: background thread; _update_protocol_time observes it with dispatch="ui".
    protocol_time_update_event = Event(Float)

    #: Protocol preferences model (the "microdrop.protocol" node). Bound to
    #: the live application's preferences in create_contents, then passed
    #: down to ProtocolTreePane, which hands it to whatever needs it (save
    #: dialogs, realtime-mode settling/restore, logging settling, column
    #: visibility).
    preferences = Instance(ProtocolPreferences)

    executor = Instance(ProtocolExecutor)

    #: Logging controller (executor signals -> per-run report). Owned here;
    #: its GUI-thread completion bridge + dialogs live on the pane (view).
    logging_controller = Instance(ProtocolLoggingController)

    # Run state owned by the controller — the pane is a pure view (#471).
    #: The nav cursor: the paused/executing step the cursor tracks; mirrored
    #: from the status model's current_step_path by the highlight observer.
    _current_row = Any()
    #: True while the active run is a preview (no artifacts/report).
    current_run_preview_mode = Bool(False)
    #: Guards the play button between play-click and protocol_started.
    _start_pending = Bool(False)
    #: True while the pre-protocol wait loading screen is up.
    _wait_active = Bool(False)
    #: True while the run waits for the OK on its start message.
    _awaiting_start_ok = Bool(False)
    #: Asks for that OK while a joined laptop locks this window's input.
    _start_message_dialog = Instance(StartMessageDialog, ())
    #: Set by the hardware once the last run's electrodes are off; None when
    #: that run actuated nothing or no confirmation is expected.
    _electrodes_cleared = Instance(threading.Event)

    #: The AutoSave glyph, step navigator and protocol chip contributed to
    #: the app status bar; None until the pane mounts in an app.
    _status_bar_widgets = Instance(ProtocolStatusBarWidgets)

    #: The pre-flight check: its pill, its card and the run gate.
    preflight = Instance(PreflightHost)

    def _executor_default(self):
        return ProtocolExecutor(
            row_manager=self.manager,
            signals=ExecutorSignals(),
            pause_event=PauseEvent(),
            stop_event=threading.Event(),
        )

    def _experiment_manager_default(self):
        return ExperimentManager(
            self.task.window.application.current_experiment_directory
        )

    def _sticky_manager_default(self):
        return StickyWindowManager()

    def _protocol_state_tracker_default(self):
        # dock_pane=self binds the tracker's display name ("<name> -
        # <protocol> [modified]") to this pane's title.
        return PluggableProtocolStateTracker(dock_pane=self)

    def _protocol_history_default(self):
        # Flushed once the event loop regains control, so every edit one
        # user action makes settles into a single history entry.
        return ProtocolHistory(
            manager=self.manager,
            protocol_state_tracker=self.protocol_state_tracker,
            schedule_flush=GUI.invoke_later,
        )

    def _preferences_default(self):
        return ProtocolPreferences(preferences=self.task.window.application.preferences)

    def _manager_default(self):
        return RowManager(columns=list(self.columns))

    def traits_init(self):
        # In the app the plugin hands in its sync controller (and the row
        # manager it wraps), declared at plugin start so its dramatiq actor
        # exists before the device viewer publishes. A standalone pane builds
        # its own — eagerly, never via _sync_default, so the controller and
        # its actor are never created twice.
        if self.sync is None:
            self.sync = DeviceViewerSyncController(row_manager=self.manager)
        # One ack-wait grid entry per wait-capable column, user-edited
        # values persisted on the node are kept.
        self.preferences.seed_ack_times_from_columns(self.columns)
        # Handlers boot with their provider default and the observer
        # below only sees edits made from here on — push the persisted
        # grid values in once so a user-tuned wait survives a relaunch.
        self._sync_handler_ack_times()

    def create_contents(self, parent):
        self._pane = pane = ProtocolTreePane(
            self.manager,
            application=self.task.window.application,
            experiment_manager=self.experiment_manager,
            sticky_manager=self.sticky_manager,
            device_viewer_sync=self.sync,
            preferences=self.preferences,
            quick_actions=list(self.quick_actions),
            protocol_state_tracker=self.protocol_state_tracker,
            protocol_history=self.protocol_history,
            parent=parent,
        )

        # The dock pane is the composition root: it owns the executor, the
        # status controller (executor signals -> status model), the logging
        # controller, and all run control. The pane is a pure view.
        # Timeline phase-rep collapse state (set before the controller so a
        # model observer firing on assignment finds it). Collapsed by default:
        # the phase track shows one base loop and the Rep combo picks the rep.
        self._timeline_show_full = False
        self._timeline_can_collapse = False
        self._timeline_base_count = 0
        self._timeline_base_index = 0
        self._timeline_cur_rep = 1
        self._timeline_step_rows = []

        self.protocol_state_tracker.executor = self.executor
        self.status_controller = ProtocolStatusController(
            manager=self.manager,
            executor=self.executor,
        )

        # Logging controller + executor lifecycle handlers. The completion /
        # report-failure callbacks + flush scheduler live on the pane (the
        # QObject GUI-thread bridge + dialog presentation); the controller and
        # handlers that drive them are owned here.
        self.logging_controller = ProtocolLoggingController(
            completion_callback=pane._logging_complete.emit,
            report_failure_callback=pane._report_failed.emit,
            flush_scheduler=pane._schedule_flush_with_progress,
            settling_provider=lambda: float(self.preferences.logs_settling_time_s),
        )
        self.logging_controller.attach(self.executor.signals)

        # Quick-actions controller: created here, not in the tree pane, so the
        # action ctx carries THIS dock pane (composition root) — with _pane and
        # logging_controller both live. The pane built only the bar.
        pane.quick_actions_controller = QuickActionsController(
            bar=pane.quick_action_bar,
            dock_pane=self,
            actions=list(self.quick_actions),
        )

        # Execution lifecycle policy lives in handlers, not the view. Each runs
        # once per run (on_pre_protocol_start / on_post_protocol_end) at high
        # priority, trailing every column's start hooks: realtime mode is
        # enabled + settled (900), then logging starts (1000) before step one.
        self.executor.lifecycle_handlers = [
            RealtimeModeHandler(preferences=self.preferences),
            LoggingHandler(
                controller=self.logging_controller,
                experiment_dir_provider=(
                    lambda: self.experiment_manager.get_experiment_directory()
                ),
                # Scoped to the active run (issue #558) so a "Run Selected"
                # run logs the subset's step count, not the protocol's. The
                # provider is called during on_pre_protocol_start, while
                # executor.run_paths is still set.
                n_steps_provider=(
                    lambda: sum(
                        1
                        for _ in self.manager.iter_execution_frames(
                            self.executor.run_paths
                        )
                    )
                ),
            ),
        ]

        # Background poll job for the live time readouts. Started paused; the
        # running observer resumes/pauses it. It only fires time_update_event
        # from its worker thread — _update_protocol_time runs on the GUI thread
        # via dispatch="ui".
        self._protocol_poll_scheduler = BackgroundScheduler()
        self._protocol_poll_scheduler.add_job(
            self._emit_time_update_tick,
            trigger=IntervalTrigger(seconds=STATUS_POLL_INTERVAL_MS / 1000.0),
        )
        self._protocol_poll_scheduler.start(paused=True)

        # Phase trackers are always shown in the full app (issue #467); the
        # pane only auto-reveals the phase field when a phase_ack_topic is set
        # (demo path), so make it explicit here.
        pane.status_bar.lbl_phase_time.setVisible(True)

        # Every run start is gated on the pre-flight check (_start_protocol_run).
        self.preflight = PreflightHost(
            manager=self.manager,
            sync=self.sync,
            preferences=self.preferences,
            status_model=self.status_controller.model,
            window=self.task.window,
            start_run=self._start_protocol_run,
            preview_mode=pane.navigation_bar.is_preview_mode(),
        )

        if self.run_service is not None:
            self.run_service.attach(
                self.protocol_state_tracker,
                start_run=self._start_requested_run,
                run_busy=lambda: self._start_pending or self._is_protocol_active(),
                preflight_report=lambda: self.preflight.controller.report,
            )

        # initial values for status bar
        self._on_counts_changed()
        self._on_repeats_changed()
        self._on_names_changed()
        self._update_protocol_time()

        # Wire executor lifecycle signals -> dock-pane handlers (the controller
        # role). Each handler drives the model/run-state and calls thin view
        # methods on the pane.
        # These handlers touch widgets, so observe with dispatch="ui" — the
        # executor sets the events from its worker thread and Traits marshals
        # the handler onto the GUI thread.
        q = self.executor.signals
        q.observe(
            self._on_protocol_wait_started, "protocol_wait_started", dispatch="ui"
        )
        q.observe(
            self._on_protocol_wait_finished, "protocol_wait_finished", dispatch="ui"
        )
        q.observe(
            self._on_protocol_wait_elapsed, "protocol_wait_elapsed", dispatch="ui"
        )
        pane.loading_overlay.acknowledged.connect(self.executor.acknowledge_start)
        q.observe(self._on_protocol_started, "protocol_started", dispatch="ui")
        q.observe(self._on_error, "protocol_error", dispatch="ui")
        # Button state machine: running on start AND during the pre-protocol
        # wait (pause + stop stay live, everything else disabled).
        q.observe(self._set_running_button_state, "protocol_started", dispatch="ui")
        q.observe(
            self._set_running_button_state, "protocol_wait_started", dispatch="ui"
        )
        q.observe(self._on_protocol_paused, "protocol_paused", dispatch="ui")
        q.observe(self._on_protocol_resumed, "protocol_resumed", dispatch="ui")
        q.observe(self._on_protocol_finished, "protocol_finished", dispatch="ui")
        q.observe(self._on_protocol_aborted, "protocol_aborted", dispatch="ui")

        # handle the navigation bar requests
        nb = pane.navigation_bar
        nb.btn_prev.clicked.connect(self.navigate_to_previous_step)
        nb.btn_next.clicked.connect(self.navigate_to_next_step)
        nb.btn_prev_phase.clicked.connect(self._on_prev_phase)
        nb.btn_next_phase.clicked.connect(self._on_next_phase)
        nb.btn_first.clicked.connect(self.navigate_to_first_step)
        nb.btn_last.clicked.connect(self.navigate_to_last_step)
        nb.action_preview.toggled.connect(self.preflight.on_preview_toggled)

        # Timeline seek bar: clicks redirect through the status controller; the
        # model observers below push the playhead position back. Also follow
        # direct tree selection moves (clicking a row in the tree) so the
        # playhead reflects the latest selected step when idle.
        tb = pane.timeline_bar
        tb.step_seek_requested.connect(self._on_timeline_step_seek)
        tb.phase_seek_requested.connect(self._on_timeline_phase_seek)
        pane.selection_changed.connect(self._refresh_timeline_position)
        pane.timeline_step_rep_combo.currentIndexChanged.connect(
            self._on_timeline_step_rep_selected
        )
        pane.timeline_phase_rep_combo.currentIndexChanged.connect(
            self._on_timeline_phase_rep_selected
        )
        pane.timeline_show_full_check.toggled.connect(
            self._on_timeline_show_full_toggled
        )
        pane.phase_nav_check.toggled.connect(self._on_phase_nav_check_toggled)

        nb.btn_play.clicked.connect(self._on_play_clicked)
        nb.btn_resume.clicked.connect(self._toggle_pause)
        pane.run_selected_requested.connect(self._on_run_selected)

        def _conditional_stop():
            if not self._forward_run(RUN_ACTION_PAUSE):
                self.executor.pause()

            # Theirs to answer: nothing may resume the run under the dialog.
            question = "Force finish the protocol?"
            self.executor.signals.operator_wait_started = question

            try:
                result = confirm(None, "Select <b>YES</b> to force finish protocol...")
            finally:
                self.executor.signals.operator_wait_finished = question

            if result == YES and not self._forward_run(RUN_ACTION_STOP):
                self.executor.stop()

        nb.btn_stop.clicked.connect(_conditional_stop)

        nb.set_phase_navigation_enabled(False, False)
        self._set_idle_button_state()

        # Legacy protocol_grid parity: the full app opens with one default
        # step when no protocol is loaded (no-op once a protocol is loaded).
        pane._seed_default_step_if_empty()

        # Mirror to the other side of a join from here on; a joined laptop
        # then fetches the portable's protocol in place of the default.
        if self.protocol_mirror is not None:
            self.protocol_mirror.attach(
                self.protocol_state_tracker,
                self.protocol_history,
                self._tree_edit_policy,
                self.executor,
                self._run_requested_action,
            )
            self.protocol_mirror.request_protocol()
            self._apply_remote_control_state()

        # Initial timeline render (structure + position).
        self._rebuild_timeline()

        self._contribute_status_bar_widgets()

        return pane

    def _contribute_status_bar_widgets(self):
        """Put the AutoSave glyph (#966), the pre-flight pill, the step
        navigator and the protocol chip in the bar.

        The microdrop_status_bar plugin owns placement, spacing and removal;
        a contribution made before its bar exists is placed once it does."""
        plugin = self.task.window.application.get_plugin(f"{PKG}.plugin")

        if plugin is None:
            logger.warning(f"{PKG}: plugin not found; status-bar glyphs not shown")
            return

        self.preflight.contribute(plugin.status_bar_icons)
        self._status_bar_widgets = ProtocolStatusBarWidgets(
            dock_pane=self, tree_pane=self._pane
        )
        self._status_bar_widgets.contribute(plugin.status_bar_icons)

    def _withdraw_status_bar_widgets(self):
        """Take the protocol's widgets out of the status bar (which deletes
        them), stopping what drives them first."""
        plugin = self.task.window.application.get_plugin(f"{PKG}.plugin")
        icons = plugin.status_bar_icons if plugin is not None else []

        if self.preflight is not None:
            self.preflight.withdraw(icons)

        if self._status_bar_widgets is not None:
            self._status_bar_widgets.withdraw(icons)

        self._status_bar_widgets = None

    def destroy(self):
        """Tear down the background poll job before the pane goes away so its
        thread doesn't outlive the view (QTimer cleaned up with the widget;
        APScheduler needs an explicit shutdown)."""
        if self.run_service is not None:
            self.run_service.detach(self.protocol_state_tracker)

        sched = self._protocol_poll_scheduler
        if sched is not None and sched.state != STATE_STOPPED:
            try:
                sched.shutdown(wait=False)
            except Exception as e:
                logger.warning(f"poll scheduler shutdown failed: {e}")

        self._withdraw_status_bar_widgets()
        super().destroy()

    # --- runtime column hot load/unload ------------------------------
    def rebuild_columns(self, new_columns):
        """Swap the protocol tree's column set in place at runtime.

        Driven by the tree plugin when a column-contributing plugin is hot
        loaded/unloaded (the magnet column). The row-data work — diffing the
        column sets, stashing/restoring dropped columns' values, and the
        JSON round-trip that preserves the rest — lives on the manager
        (``RowManager.rebuild_columns``); this pane only brackets that call
        in the widget's full model reset and reseeds the ack-wait grid for
        any new wait-capable handlers."""
        self.columns = list(new_columns)

        result = {}

        def _mutate():
            result["added"], result["removed"] = self.manager.rebuild_columns(
                list(new_columns)
            )

        # The widget brackets the swap in a full model reset so the QTreeView
        # picks up the changed column count and re-applies header state.
        self._pane.widget.refresh_columns(_mutate)

        # The history's snapshots carry the old column set; start afresh.
        self.protocol_history.reset()

        # New columns bring their own wait-capable handlers — seed their ack
        # grid entries and push any persisted ack waits into them.
        self.preferences.seed_ack_times_from_columns(self.columns)
        self._sync_handler_ack_times()
        added, removed = result["added"], result["removed"]
        logger.debug(f"protocol columns rebuilt: +{sorted(added)} -{sorted(removed)}")

    def rebuild_quick_actions(self, actions):
        """Swap the quick-action buttons in place when a contributing plugin
        is loaded or unloaded at runtime."""
        self.quick_actions = list(actions)

        # Contents not built yet: create_contents reads quick_actions.
        if self._pane is None:
            return

        self._pane.quick_action_bar.set_actions(self.quick_actions)
        self._pane.quick_actions_controller.set_actions(self.quick_actions)

    # --- step-cursor navigation -------------------------------------
    @attempt_func_execution_with_error_dialog
    def navigate_to_first_step(self):
        steps = self._pane.navigable_steps()
        if steps:
            logger.info(f"Nav: first step [{steps[0].dotted_path()}]")
            self._select_step(steps[0])

    @attempt_func_execution_with_error_dialog
    def navigate_to_last_step(self):
        steps = self._pane.navigable_steps()
        if steps:
            logger.info(f"Nav: last step [{steps[-1].dotted_path()}]")
            self._select_step(steps[-1])

    @attempt_func_execution_with_error_dialog
    def navigate_to_previous_step(self):
        steps = self._pane.navigable_steps()
        if not steps:
            return
        cur = self.current_step_in(steps)
        if cur is None:
            logger.info(f"Nav: previous (no current) --> [{steps[0].dotted_path()}]")
            self._select_step(steps[0])
            return
        if cur > 0:
            logger.info(f"Nav: previous step --> [{steps[cur - 1].dotted_path()}]")
            self._select_step(steps[cur - 1])

    @attempt_func_execution_with_error_dialog
    def navigate_to_next_step(self):
        steps = self._pane.navigable_steps()
        if not steps:
            return
        cur = self.current_step_in(steps)
        if cur is None:
            logger.info(f"Nav: next (no current) --> [{steps[0].dotted_path()}]")
            self._select_step(steps[0])
            return
        if cur < len(steps) - 1:
            logger.info(f"Nav: next step --> [{steps[cur + 1].dotted_path()}]")
            self._select_step(steps[cur + 1])
            return
        if self.status_controller is not None and self.status_controller.model.paused:
            return
        logger.info(f"Nav: next at end — duplicating [{steps[cur].dotted_path()}]")
        self._duplicate_step_after(steps[cur])

    # --- pause-time phase navigation ---------------------------------

    def _on_prev_phase(self):
        if self._idle_nav_active():
            self._publish_phase_nav_request({"action": "prev"})
            return
        self._seek_relative_phase(-1)

    def _on_next_phase(self):
        if self._idle_nav_active():
            self._publish_phase_nav_request({"action": "next"})
            return
        self._seek_relative_phase(+1)

    def _seek_to_phase(self, target0):
        """Seek the current step to absolute 0-based phase ``target0`` and
        preview it. Shared by the nav-bar prev/next-phase buttons and the
        timeline's phase track."""
        sc = self.status_controller
        if sc is None or self._current_row is None:
            return
        idle_cell = sc.model.phase_total - 1
        if sc.model.dyn_idle and target0 != idle_cell:
            if (
                confirm(
                    None,
                    "The protocol is paused in the idle phase.\n"
                    "Seeking to a non-idle phase will leave the idle phase.\n\n"
                    "Continue?",
                    title="Leave idle phase?",
                    cancel=False,
                )
                != YES
            ):
                return
        path = tuple(self._current_row.path)
        sc.seek_to(path, target0)
        sc.preview_phase(path, target0, self.current_run_preview_mode)
        self._update_phase_nav_buttons()

    def _seek_relative_phase(self, delta):
        sc = self.status_controller
        if sc is None:
            return
        # model phase_index is 1-based; convert to a 0-based absolute target.
        self._seek_to_phase((sc.model.phase_index - 1) + delta)

    # --- timeline seek bar (view -> controller) ----------------------

    def _on_timeline_step_seek(self, step_index):
        rows = self._timeline_step_rows or self._pane.navigable_steps()
        if not (0 <= step_index < len(rows)):
            return
        row = rows[step_index]
        sc = self.status_controller
        if self._timeline_show_full and sc is not None:
            # Frames view: the cell index IS the execution-frame index, so seek
            # to that exact repetition frame (not just its path).
            self._pane.select_row(row)
            self._current_row = row
            path = tuple(row.path)
            sc.seek_to_frame(path, step_index)
            sc.preview_phase(path, 0, self.current_run_preview_mode)
            self._refresh_timeline_position()
        elif sc is not None and sc.model.running and not sc.model.paused:
            # B1: preview-only while actively running. Move the selection and
            # preview the target; the executor reasserts at the next boundary.
            self._seek_and_preview_step(row)
            self._refresh_timeline_position()
        else:
            # Paused -> real seek; idle -> selection only (matches nav buttons).
            self._select_step(row)

    def _on_timeline_phase_seek(self, phase_index):
        # The bar emits a 0-based phase index within whatever it is showing.
        # When collapsed, that is an index into the base loop -> map it into the
        # current repetition; otherwise it is already the absolute phase.
        if self._timeline_can_collapse and not self._timeline_show_full:
            phase_index = (
                self._timeline_cur_rep - 1
            ) * self._timeline_base_count + phase_index
        if self._idle_nav_active():
            self._publish_phase_nav_request(
                {"action": "goto", "index": int(phase_index)}
            )
            return
        self._seek_to_phase(phase_index)

    # --- timeline seek bar (model -> view) ---------------------------

    def _current_step_row(self):
        """The distinct current step (drives phase collapse + the rep combo),
        independent of whether the step track is showing frames."""
        steps = self._pane.navigable_steps()
        cur = self.current_step_in(steps)
        return steps[cur] if cur is not None else None

    def _refresh_timeline_position(self):
        tb = getattr(self._pane, "timeline_bar", None)
        if tb is None:
            return
        rows = self._timeline_step_rows or self._pane.navigable_steps()
        sc = self.status_controller
        model = sc.model if sc else None
        running = bool(model.running) if model else False
        # Step playhead: the exact execution frame when fully expanded mid-run,
        # otherwise the step's position in whatever the track is showing.
        if self._timeline_show_full and running and model and model.frame_index > 0:
            cur = model.frame_index - 1
        else:
            cur = self.current_step_in(rows)
        # Phase collapse + rep combo are driven by the distinct current step.
        current_row = self._current_step_row()
        if self._idle_nav_active():
            # Idle phase navigation (#493): the DV engine owns the position,
            # scoped to the current step's own plan (rebuilt on selection, so
            # phase_nav_index/total are already the step's full materialized
            # phase count -- same shape as the running path's full_count /
            # full_index). Collapse math (base loop + rep count) still comes
            # from the step model, exactly as it does mid-run.
            full_count = int(self.sync.phase_nav_total)
            full_index = int(self.sync.phase_nav_index)
            rep_count = 1
            base_count = full_count
            if current_row is not None and sc is not None:
                rep_count = max(
                    1, int(getattr(current_row, "route_repetitions", 1) or 1)
                )
                base_count = (
                    sc._base_phase_total_for(current_row)
                    if rep_count > 1
                    else full_count
                )
            view = collapse_phase_view(
                full_count, full_index, base_count, rep_count, self._timeline_show_full
            )
            self._timeline_can_collapse = view["can_collapse"]
            self._timeline_base_count = view["base_count"]
            self._timeline_base_index = view["base_index"]
            self._timeline_cur_rep = view["cur_rep"]
            tb.set_position(
                cur if cur is not None else -1,
                len(rows),
                view["phase_index"],
                view["phase_total"] if view["phase_total"] > 1 else 0,
            )
            tb.set_idle_cell(None)
            self._update_timeline_controls(current_row, view)
            return
        full_count = 0
        full_index = 0
        rep_count = 1
        base_count = 0
        if current_row is not None and model is not None:
            on_current = model.current_step_path is not None and tuple(
                model.current_step_path
            ) == tuple(current_row.path)
            if on_current and model.phase_total > 0:
                full_count = model.phase_total
                full_index = max(0, model.phase_index - 1)
            else:
                full_count = sc._phase_total_for(current_row)
            rep_count = max(1, int(getattr(current_row, "route_repetitions", 1) or 1))
            base_count = (
                sc._base_phase_total_for(current_row) if rep_count > 1 else full_count
            )
        view = collapse_phase_view(
            full_count, full_index, base_count, rep_count, self._timeline_show_full
        )
        self._timeline_can_collapse = view["can_collapse"]
        self._timeline_base_count = view["base_count"]
        self._timeline_base_index = view["base_index"]
        self._timeline_cur_rep = view["cur_rep"]
        # Show the phase track while running, or idle on a collapsible repeat
        # step so its base loop + rep controls are visible without running.
        show_phase = running or view["can_collapse"]
        phase_total = view["phase_total"] if show_phase else 0
        tb.set_position(
            cur if cur is not None else -1, len(rows), view["phase_index"], phase_total
        )
        # Dynamic duration step (#477): the last phase cell is the idle phase.
        # Paint it dark yellow so the user can see the parking cell at a glance.
        # Gate on the live dyn_loop_active flag (not repeat_duration_controls) so
        # a STATIC duration step — which has no real idle cell — isn't mislabeled.
        if (
            running
            and model is not None
            and model.dyn_loop_active
            and model.phase_total > 1
            and self._current_row is not None
        ):
            tb.set_idle_cell(model.phase_total - 1)
        else:
            tb.set_idle_cell(None)
        self._update_timeline_controls(current_row, view)

    def _update_timeline_controls(self, current_row, view):
        # Two independent selectors, side by side: step reps and phase reps.
        # Each shows when its dimension applies (a step may have both); the row
        # is visible if either does. Both hide when the full timeline is shown.
        pane = self._pane
        controls = getattr(pane, "timeline_controls", None)
        check = getattr(pane, "timeline_show_full_check", None)
        if controls is None or check is None:
            return
        model = self.status_controller.model if self.status_controller else None
        phase_possible = view["can_collapse"]
        self._fill_rep_combo(
            pane.timeline_phase_rep_combo,
            pane.timeline_phase_rep_label,
            phase_possible,
            view["rep_count"],
            view["cur_rep"],
        )
        step_reps_attr = (
            max(1, int(getattr(current_row, "repetitions", 1) or 1))
            if current_row is not None
            else 1
        )
        # The running rep count comes from the executor's rep_chain (covers a
        # repeated GROUP, whose step's own ``repetitions`` is 1); the trait is
        # the idle fallback for a directly-repeated step.
        model_total = model.step_rep_total if model else 0
        step_total = max(step_reps_attr, model_total)
        step_cur = model.step_rep_index if (model and model.step_rep_index > 0) else 1
        step_possible = step_total > 1
        self._fill_rep_combo(
            pane.timeline_step_rep_combo,
            pane.timeline_step_rep_label,
            step_possible,
            step_total,
            step_cur,
        )
        nav_available = not bool(model.running) if model else True
        self._pane.phase_nav_check.setVisible(nav_available)
        controls.setVisible(phase_possible or step_possible or nav_available)
        check.blockSignals(True)
        check.setChecked(self._timeline_show_full)
        check.blockSignals(False)

    def _fill_rep_combo(self, combo, label, possible, rep_count, cur_rep):
        show = possible and not self._timeline_show_full
        combo.setVisible(show)
        label.setVisible(show)
        if not show:
            return
        combo.blockSignals(True)
        if combo.count() != rep_count:
            combo.clear()
            combo.addItems([f"{i}/{rep_count}" for i in range(1, rep_count + 1)])
        combo.setCurrentIndex(max(0, min(rep_count - 1, cur_rep - 1)))
        combo.blockSignals(False)

    def _on_timeline_phase_rep_selected(self, index):
        # Keep the position within the base loop: index*base + base_index is the
        # absolute phase to seek.
        if not self._timeline_can_collapse or self._timeline_base_count <= 0:
            return
        target = index * self._timeline_base_count + self._timeline_base_index
        if self._idle_nav_active():
            self._publish_phase_nav_request({"action": "goto", "index": int(target)})
            return
        self._seek_to_phase(target)
        # Refresh the status bar's phase readout now, not on the next play.
        self._update_protocol_time()

    def _on_timeline_step_rep_selected(self, index):
        row = self._current_step_row()
        sc = self.status_controller
        if row is None or sc is None:
            return
        # Cover a repeated group (the step's own ``repetitions`` is 1) by using
        # the running rep total too -- same source the combo was filled from.
        rep_total = max(
            int(getattr(row, "repetitions", 1) or 1), int(sc.model.step_rep_total or 0)
        )
        sc.seek_to_step_rep(tuple(row.path), index + 1, rep_total)
        # The Step Rep status label follows rep_chain_label (set by the seek);
        # refresh the time readouts now too rather than waiting for play.
        self._update_protocol_time()

    def _on_timeline_show_full_toggled(self, checked):
        # The step track layout (distinct vs per-frame) changes, so rebuild.
        self._timeline_show_full = bool(checked)
        self._rebuild_timeline()

    def _rebuild_timeline(self, event=None):
        tb = getattr(self._pane, "timeline_bar", None)
        if tb is None:
            return
        if self._timeline_show_full:
            # "Show full timeline": one cell per execution frame (every rep of
            # every step), so step repetitions are visible end to end.
            rows = [row for row, _chain in self.manager.iter_execution_frames()]
        else:
            rows = self._pane.navigable_steps()
        self._timeline_step_rows = rows
        labels = [(row.name or row.dotted_path()) for row in rows]
        group_keys = [self._group_key_for(row) for row in rows]
        tb.rebuild(labels, group_keys)
        self._refresh_timeline_position()

    @staticmethod
    def _group_key_for(row):
        """Identity of the step's containing group for timeline tinting: the
        parent group's path, or None for a top-level step (parent is the root
        group, whose path is empty)."""
        parent = getattr(row, "parent", None)
        if parent is None:
            return None
        parent_path = tuple(parent.path)
        return parent_path or None

    def _update_phase_nav_buttons(self):
        m = self.status_controller.model if self.status_controller else None
        if m is None:
            self._pane.navigation_bar.set_phase_navigation_enabled(False, False)
            return
        # The idle cell is the last phase: index phase_total (1-based) / 0-based
        # index phase_total-1. next_enabled becomes False at idle (phase_index ==
        # phase_total), so the user can land on it via next and leave via prev.
        prev_enabled = m.phase_index > 1
        next_enabled = 0 < m.phase_index < m.phase_total
        self._pane.navigation_bar.set_phase_navigation_enabled(
            prev_enabled, next_enabled
        )

    # --- step-cursor selection (drives the view + a paused seek) ------
    def _seek_and_preview_step(self, row):
        """Move the selection/cursor to ``row`` and preview its first phase
        (DeviceViewer overlay + hardware unless preview mode). Shared by the
        timeline's running-preview branch and _select_step's paused branch.
        seek_to's executor side is paused-guarded, so while actively running
        this only updates the model + preview and the executor reasserts at
        the next boundary."""
        self._pane.select_row(row)
        self._current_row = row
        path = tuple(row.path)
        sc = self.status_controller
        sc.seek_to(path, 0)
        sc.preview_phase(path, 0, self.current_run_preview_mode)

    @attempt_func_execution_with_error_dialog
    def _select_step(self, row):
        # Move the tree selection (view), then — only while paused — re-seat
        # the model + DV preview to the chosen step. Nav buttons call this; the
        # user expects the DV to follow just as on a direct row click.
        sc = self.status_controller
        if sc is not None and sc.model.paused:
            self._seek_and_preview_step(row)
            self._update_phase_nav_buttons()
        else:
            self._pane.select_row(row)
        # Idle/paused selection isn't a model run-state change, so the model
        # observers won't fire — move the timeline playhead to match here.
        self._refresh_timeline_position()

    def current_step_in(self, steps):
        # During a run the nav cursor follows the model's current step (the
        # paused/executing step, synced into _current_row by the highlight
        # observer) -- NOT the tree's stale selection, which is what made
        # navigation jump to the first step after a pause (issue #471). Only
        # when editing do we fall back to the tree selection.
        sc = self.status_controller
        if sc is not None and sc.model.running and self._current_row is not None:
            cur_path = tuple(self._current_row.path)
            for i, row in enumerate(steps):
                if tuple(row.path) == cur_path:
                    return i
            return None
        idx = self._pane.widget.tree.currentIndex()
        if not idx.isValid():
            return None
        path = self._pane.widget.index_to_path(idx)
        for i, row in enumerate(steps):
            if tuple(row.path) == path:
                return i
        return None

    def _duplicate_step_after(self, row):
        path = tuple(row.path)
        parent_path = path[:-1]
        insert_idx = path[-1] + 1
        values = {}
        for col in self.manager.columns:
            cid = col.model.col_id
            if hasattr(row, cid):
                values[cid] = getattr(row, cid)
        with self.manager.named_edit("Duplicate Step"):
            new_path = self.manager.add_step(
                parent_path=parent_path,
                index=insert_idx,
                values=values,
            )

        new_row = self.manager.get_row(new_path)
        self._select_step(new_row)

    # --- run control -------------------------------------------------
    def _publish_protocol_running(self, value: str) -> None:
        if self._follows_remote_run():
            return

        logger.info("Protocol Tree: Publishing Protocol Running")
        publish_message(topic=PROTOCOL_RUNNING, message=value)

    def _follows_remote_run(self):
        """True on a joined laptop: its run events are the portable's,
        replayed, and the run's side effects (hardware clear, PROTOCOL_RUNNING,
        report, end-of-run dialogs) belong to the portable."""
        return self.protocol_mirror is not None and is_joined_remote()

    def _is_protocol_active(self):
        # One source of truth shared with non-view collaborators — kept in
        # lockstep with the button state machine, which sets it.
        return self.protocol_state_tracker.is_active

    def _idle_nav_active(self):
        """Idle phase navigation drives the phase controls: mode checkbox on
        and no run in progress (a paused run keeps the #471 seek stack)."""
        return bool(self.sync.phase_nav_mode) and not self._is_protocol_active()

    def _on_phase_nav_check_toggled(self, checked):
        # Broadcast only — the checkbox state itself follows the topic echo
        # (single source of truth), same as the DV sidebar checkbox.
        publish_message(topic=PHASE_NAVIGATION_MODE, message=str(bool(checked)))

    def _publish_phase_nav_request(self, request):
        try:
            publish_message(topic=PHASE_NAVIGATION_REQUEST, message=json.dumps(request))
        except Exception as e:
            logger.warning(f"phase-navigation request publish failed: {e}")

    def _on_play_clicked(self):
        if self._start_pending:
            # Realtime-mode settling window — the run is already on its way.
            return
        if self._is_protocol_active():
            self._toggle_pause()
            return
        self._start_protocol_run(
            preview_mode=self._pane.navigation_bar.is_preview_mode(),
        )

    def _on_run_selected(self, paths):
        """Run only the rows the user selected in the tree (issue #558).

        The tree gates its own menu entry and shortcut on the structural-edit
        lock, but that is a view-layer flag; the executor state is the
        authority, so re-check it here before starting."""
        if self._start_pending or self._is_protocol_active():
            logger.info("Run Selected ignored — a run is already in progress")
            return
        if not paths:
            return
        self._start_protocol_run(
            preview_mode=self._pane.navigation_bar.is_preview_mode(),
            run_paths=[tuple(p) for p in paths],
        )

    def _start_requested_run(self, preview_mode, anyway):
        """Start a run asked for from outside the pane, through Play's own
        path; return whether it started. ``preview_mode`` None follows the
        operator's Preview Mode checkbox."""
        operator_preview = self._pane.navigation_bar.is_preview_mode()

        if preview_mode is None:
            preview_mode = operator_preview

        started = self._start_protocol_run(preview_mode, anyway=anyway)

        # The pre-flight card's Run must keep to the operator's Preview Mode,
        # not to what this request asked for.
        if self.preflight.preview_mode != operator_preview:
            self.preflight.preview_mode = operator_preview

            if not started:
                self.preflight.invalidate()

        return started

    def _start_protocol_run(self, preview_mode, run_paths=None, anyway=False):
        """Start a run once the pre-flight check lets it through; return
        whether it started (on a joined laptop: was forwarded)."""
        # Play-from-selected and Run Selected read one selection exclusively:
        # a scoped run starts at its first frame, so it skips to no step.
        start_path = None if run_paths else self._pane.selected_step_path()
        # Rechecked for the pre-flight card's Run, which starts on its own.
        busy = self._start_pending or self._is_protocol_active()

        if busy or not self.preflight.gate(preview_mode, run_paths, start_path, anyway):
            return False

        repeats = self._pane.status_bar.edit_repeat_protocol.value()
        self.current_run_preview_mode = preview_mode

        # A joined laptop ran its own pre-flight; the portable runs the run.
        forwarded = self._forward_run(
            RUN_ACTION_START,
            start_step_path=None if start_path is None else list(start_path),
            run_paths=None if run_paths is None else [list(p) for p in run_paths],
            repeats=repeats,
            preview_mode=preview_mode,
        )

        if not forwarded:
            self._execute_run(preview_mode, start_path, run_paths, repeats)

        return True

    def _execute_run(self, preview_mode, start_path, run_paths, repeats):
        """Start the executor, the pre-flight check already passed."""
        self.current_run_preview_mode = preview_mode
        advanced_mode = is_advanced_mode()
        logger.info(
            f"Protocol run starting: {repeats} rep(s), "
            f"preview={preview_mode}, advanced={advanced_mode}, "
            f"start_step={start_path}, run_paths={run_paths}"
        )
        # Realtime-mode prep + settle and logging start are once-per-run
        # executor lifecycle hooks (RealtimeModeHandler / LoggingHandler, wired
        # in create_contents); the executor owns the repeat loop, so the whole
        # run (all repetitions) is a single start() call. _start_pending guards
        # the play button until protocol_started fires (after the realtime
        # settle, which runs on the worker).
        self._start_pending = True
        self.executor.start(
            start_step_path=start_path,
            preview_mode=preview_mode,
            advanced_mode=advanced_mode,
            repeats=repeats,
            run_paths=run_paths,
            start_message=self._protocol_message(PROTOCOL_START_MESSAGE_KEY),
        )

    def _protocol_message(self, key):
        return protocol_messages(self.manager.protocol_metadata).get(key, "")

    def _toggle_pause(self):
        if self._forward_run(RUN_ACTION_TOGGLE_PAUSE):
            return

        if self.executor.pause_event.is_set():
            self.executor.resume()
        else:
            self.executor.pause()

    def _forward_run(self, action, **params):
        """On a joined laptop, send ``action`` to the portable instead of
        running it here; return whether this is such a laptop."""

        if not self._follows_remote_run():
            return False

        self.protocol_mirror.forward_run_action(action, **params)

        return True

    def _run_requested_action(self, request):
        """Run the joined laptop's run control here, as if pressed here; a
        start skips this side's pre-flight (the laptop ran its own)."""
        action = request.action

        if action == RUN_ACTION_START:
            if (
                self._start_pending
                or self._is_protocol_active()
                or self.protocol_state_tracker.is_finishing
            ):
                logger.info("Laptop's run request ignored: a run is in progress")

                return

            logger.info(
                "Starting the joined laptop's run; prompts during it show here, "
                "on the portable"
            )
            self._execute_run(
                request.preview_mode,
                None
                if request.start_step_path is None
                else tuple(request.start_step_path),
                None
                if request.run_paths is None
                else [tuple(p) for p in request.run_paths],
                request.repeats,
            )

        elif action == RUN_ACTION_TOGGLE_PAUSE and self._is_protocol_active():
            self._toggle_pause()

        elif action == RUN_ACTION_PAUSE and self._is_protocol_active():
            self.executor.pause()

        elif action == RUN_ACTION_STOP:
            self.executor.stop()

        else:
            logger.info(f"Laptop's run request '{action}' ignored: no run here")

    # --- button state machine ----------------------------------------
    def _set_idle_button_state(self):
        self.protocol_state_tracker.is_active = False
        self._pane.enter_idle_buttons()

    def _set_running_button_state(self, event=None):
        self.protocol_state_tracker.is_active = True
        self._pane.enter_running_buttons()

    # --- executor lifecycle handlers ---------------------------------
    def _on_protocol_started(self, event=None):
        self._start_pending = False
        self._pane.protocol_running_changed.emit(True)
        self._publish_protocol_running("True")
        logger.info("Protocol started")

    @_marks_run_finishing
    def _on_error(self, event=None):
        msg = event.new
        logger.error(f"Protocol error: {msg}", extra=LOG_RECORDED_EXTRA)
        self._publish_protocol_running("False")
        # Immediate teardown only; the completion flow is deferred so the
        # error dialog is shown before the "Generate Run Summary?" prompt.
        self._on_protocol_terminated(RUN_OUTCOME_ERROR)
        # Present a nicely-formatted HTML body (rendered via the dialog's
        # `informative` slot) built from the structured StepExecutionError
        # fields, with the full traceback as collapsible detail. `message`
        # stays the plain summary as a fallback.
        exc = getattr(self.executor, "_error", None)
        informative = self._format_error_html(exc, str(msg))
        detail = format_traceback_detail(exc) if exc is not None else None
        error_dialog(
            parent=None,
            title="Protocol error",
            message=str(msg),
            informative=informative,
            detail=detail,
        )
        # Now prompt for a run summary (error is treated like a force-stop).
        if not self._follows_remote_run():
            self._run_completion_flow(RUN_OUTCOME_ERROR)

    @staticmethod
    def _format_error_html(exc, fallback_msg: str) -> str:
        """Build the HTML body shown in the protocol-error dialog. Uses the
        structured StepExecutionError fields (step / column / hook / cause)
        when available, else falls back to the plain message text."""
        red = DIALOG_ERROR_TEXT_COLOR
        if isinstance(exc, StepExecutionError):
            row = exc.row
            if row is not None:
                dotted = row.dotted_path()
                name = getattr(row, "name", "") or ""
                where = f"Step {dotted}"
                if name:
                    where += f" &mdash; &ldquo;{_html.escape(name)}&rdquo;"
            else:
                where = "Protocol"
            col_label = exc.col_label
            cause = escape_html_multiline(str(exc.cause))
            return (
                f"<p style='margin:0 0 6px 0;'><b>{where}</b></p>"
                f"<p style='margin:0 0 10px 0;color:#555;'>The "
                f"<b>{_html.escape(col_label)}</b> column failed during "
                f"<code>{_html.escape(exc.hook_name)}</code>.</p>"
                f"<p style='margin:0;color:{red};'>{cause}</p>"
            )
        # Generic fallback (non-annotated errors, or signal emitted directly).
        safe = escape_html_multiline(fallback_msg)
        return f"<p style='margin:0;color:{red};'>{safe}</p>"

    def _on_protocol_wait_started(self, event=None):
        # The run is on its way; clear the start guard and show the loading
        # screen countdown over the tree. The executor dismisses it via
        # protocol_wait_finished (it owns the wait clock).
        total_ms = event.new
        self._start_pending = False
        self._wait_active = True
        self._recompute_tree_editable()
        # The portable asks for the OK, not the laptop following its run.
        message = "" if self._follows_remote_run() else self.executor.start_message
        self._pane.show_loading("Preparing protocol run…", total_ms, message)

    def _on_protocol_wait_elapsed(self, event=None):
        if self._follows_remote_run():
            self._pane.loading_overlay.allow_acknowledgement(
                "Waiting for OK on the portable"
            )

            return

        self._awaiting_start_ok = True
        self._pane.loading_overlay.allow_acknowledgement()
        self._ask_start_while_input_locked()

    @observe("protocol_mirror:lock_watch:lock_host", dispatch="ui", post_init=True)
    def _ask_start_while_input_locked(self, event=None):
        """Portable, its input locked by a laptop: ask for the start message's
        OK in a dialog, the lock leaving the overlay's button dead."""
        mirror = self.protocol_mirror
        locked = mirror is not None and bool(mirror.lock_watch.lock_host)

        if self._awaiting_start_ok and locked:
            self._start_message_dialog.ask(
                self.executor.start_message, self.executor.acknowledge_start
            )

    def _end_start_wait(self):
        """Take the warm-up screen down, its OK given or the run over."""
        self._wait_active = False
        self._awaiting_start_ok = False
        self._start_message_dialog.dismiss()
        self._pane.stop_loading()
        self._recompute_tree_editable()

    def _on_protocol_wait_finished(self, event=None):
        self._end_start_wait()

    def _on_protocol_paused(self, event=None):
        logger.info("Protocol paused")
        self._pane.enter_paused_buttons()
        if self._wait_active:
            # Freeze the loading-screen countdown in lockstep with the
            # executor's frozen pre-protocol wait.
            self._pane.freeze_loading()
        if self._current_row is not None:
            self._pane.split_to_phase_controls()
            self._update_phase_nav_buttons()

    def _on_protocol_resumed(self, event=None):
        logger.info("Protocol resumed")
        if self._wait_active:
            self._pane.resume_loading()
        self._pane.enter_resumed_buttons()

    @_marks_run_finishing
    def _on_protocol_finished(self, event=None):
        # The executor owns the repeat loop now, so protocol_finished fires
        # once at the end of the whole run; the per-rep label is updated by
        # the repetition-finished signal during the run.
        self._publish_protocol_running("False")
        logger.info("Protocol finished")
        self._on_protocol_terminated(RUN_OUTCOME_FINISHED)

    @_marks_run_finishing
    def _on_protocol_aborted(self, event=None):
        logger.info("Protocol aborted by user")
        self._publish_protocol_running("False")
        self._on_protocol_terminated(RUN_OUTCOME_ABORTED)

    def _on_protocol_terminated(self, outcome=RUN_OUTCOME_FINISHED):
        self._pane.protocol_running_changed.emit(False)
        logger.info("Protocol terminated --> free mode")
        # Defensive: the executor normally dismisses the loading screen via
        # protocol_wait_finished, but make sure it's never left up. Also clear
        # the start guard + nav cursor in case the run was stopped before
        # protocol_started fired (which is what normally clears them).
        self._start_pending = False
        self._end_start_wait()
        self._pane.clear_highlights()
        self._current_row = None
        self._set_idle_button_state()
        self._pane.navigation_bar.merge_phase_controls_to_play_button()

        if self._follows_remote_run():
            return

        # Clear hardware actuation: independent of the DV's free-mode publish
        # below, which can race with PROTOCOL_RUNNING and leave the last step's
        # channels energized after abort/error. Sent whenever a device is
        # connected, whatever the realtime mode, and after any run that
        # actuated hardware; only a preview run with nothing connected has
        # nothing to clear.
        device_connected = self.sync is None or self.sync.connected

        self._electrodes_cleared = None

        if self.current_run_preview_mode and not device_connected:
            logger.info(
                "Protocol terminated: electrode clear not sent; reasons: "
                "Preview run; Device not connected;"
            )
        else:
            # The backend answers with the number of channels left on.
            if self._electrode_ack_time_s() > 0:
                self._electrodes_cleared = next_message_event(
                    ELECTRODES_STATE_APPLIED, "0"
                )

            try:
                publish_message(
                    topic=ELECTRODES_STATE_CHANGE,
                    message=json.dumps({"electrodes": [], "channels": []}),
                )
            except Exception as e:
                logger.warning(f"protocol-terminated electrode clear failed: {e}")

        # Realtime-mode restore is owned by RealtimeModeHandler's
        # on_post_protocol_end hook (runs once per run on the executor).
        # Push free-mode payload to DV: clear_highlights cleared the tree
        # selection but did so with _suppress_publish active, so the
        # controller's currentChanged slot was gated. Explicit publish here
        # puts the DV back in free mode after the run.
        if self.sync is not None:
            try:
                self.sync._publish_for_row(None)
            except Exception as e:
                logger.warning(f"protocol-terminated DV publish failed: {e}")
        # Logging stop + end-of-run dialogs run last, after immediate teardown
        # (hardware clear / idle UI) so electrodes de-energize before any modal
        # dialog blocks. For "error", the caller (_on_error) runs the flow after
        # showing the error dialog, so we skip it here.
        if outcome != RUN_OUTCOME_ERROR:
            self._run_completion_flow(outcome)

    def _electrode_ack_time_s(self):
        """Seconds the hardware gets to confirm an electrode change, from
        Column Ack Wait Times; 0 where no confirmation is expected."""
        return max(
            (
                column.handler.ack_time_s
                for column in self.manager.columns
                if ELECTRODES_STATE_APPLIED in (column.handler.wait_for_topics or [])
            ),
            default=0,
        )

    def _show_end_message(self):
        """Show the protocol's end message, if it has one, once the hardware
        confirms the electrodes are off: it may say to remove the chip. The
        dialog says so when they could not be confirmed off."""
        message = self._protocol_message(PROTOCOL_END_MESSAGE_KEY)

        if not message:
            return

        cleared = self._electrodes_cleared
        connected = self.sync is None or self.sync.connected

        try:
            show_end_message(
                message,
                electrodes_off=cleared is None
                or (
                    connected
                    and wait_for_electrode_clear(cleared, self._electrode_ack_time_s())
                ),
            )
        except Exception as e:
            logger.warning(f"protocol end-message dialog failed: {e}")

    def _run_completion_flow(self, outcome):
        """End-of-run UX: auto-save the protocol, prompt per outcome, and stop
        logging (which schedules the deferred flush). ``outcome`` is one of
        "finished", "aborted", "error". Every dialog is best-effort — failures
        are logged, never raised, so terminal cleanup is unaffected."""
        # Preview runs produce no artifacts; just confirm completion.
        if self.current_run_preview_mode:
            try:
                self.logging_controller.stop_logging()
            except Exception as e:
                logger.warning(f"stop_logging (preview) failed: {e}")

            if outcome == RUN_OUTCOME_FINISHED:
                self._show_end_message()

            try:
                information(
                    parent=None,
                    message="Preview run completed successfully.",
                    title="Preview Complete",
                    timeout=PREVIEW_COMPLETE_TOAST_MS,
                )
            except Exception as e:
                logger.warning(f"preview-complete dialog failed: {e}")
            return

        have_exp = (
            self.experiment_manager is not None
            and self.task.window.application is not None
        )

        # Auto-save the protocol + record its path into the report metadata,
        # before stop_logging so the metadata is present when _flush builds
        # the report.
        if have_exp:
            try:
                saved = self.experiment_manager.auto_save_protocol(
                    self.manager.to_json()
                )
                if saved:
                    self.logging_controller.log_metadata({"Protocol Path": str(saved)})
            except Exception as e:
                logger.warning(f"protocol auto-save failed: {e}")

        # After the protocol is saved, should nobody be there to answer.
        if outcome == RUN_OUTCOME_FINISHED:
            self._show_end_message()

        # Only offer / build a report if the run actually logged step data.
        # A run stopped before any step ran (e.g. Stop on the loading screen)
        # has nothing meaningful — skip the prompt and generate no report.
        generate_report = self.logging_controller.has_data()
        if (
            generate_report
            and outcome in (RUN_OUTCOME_ABORTED, RUN_OUTCOME_ERROR)
            and have_exp
        ):
            try:
                if (
                    confirm(
                        parent=None,
                        message=(
                            "Protocol was stopped before completion."
                            "<br><br>Press <b>YES</b> to create run "
                            "summary."
                        ),
                        title="Generate Run Summary?",
                        cancel=False,
                    )
                    == NO
                ):
                    generate_report = False
            except Exception as e:
                logger.warning(f"run-summary confirm failed: {e}")
        elif outcome == RUN_OUTCOME_FINISHED and have_exp:
            try:
                if (
                    confirm(
                        parent=None,
                        message="Would you like to start a new experiment?",
                        title="Create New Experiment?",
                        cancel=False,
                    )
                    == YES
                ):
                    self._pane._on_new_experiment()
            except Exception as e:
                logger.warning(f"new-experiment confirm failed: {e}")

        try:
            self.logging_controller.stop_logging(generate_report=generate_report)
        except Exception as e:
            logger.warning(f"stop_logging failed: {e}")

    # --- &Protocol menu action delegates ----------------------------

    def new_protocol(self):
        self._pane.new_protocol()

    def load_protocol_dialog(self):
        self._pane.load_protocol_dialog()

    def import_legacy_protocol_dialog(self):
        self._pane.import_legacy_protocol_dialog()

    def save_protocol_dialog(self):
        self._pane.save_protocol_dialog()

    def save_as_protocol_dialog(self):
        self._pane.save_as_protocol_dialog()

    def setup_new_experiment(self):
        # Reuses the same handler the experiment-bar button drives so
        # the menu and the toolbutton stay consistent.
        self._pane._on_new_experiment()

    ### Trait observers ###########################
    @observe("preferences.protocol_tree_ack_times.items", post_init=True)
    def _sync_handler_ack_times(self, event=None):
        """Push the Protocol Settings ack-wait grid into the column
        handlers — the only bridge from the preference to the running
        columns (handlers read their own ``ack_time_s`` at wait time).
        Idempotent: equal values are skipped, so re-running on every
        grid event is free; the event payload is never inspected (the
        ``.items`` pattern fires for whole-dict reassignment — what grid
        edits and node syncs do — as well as in-place mutation). A
        compound's field cells share one handler, so its push lands
        exactly once.
        post_init: an immediate observer would materialize
        _preferences_default mid-construction (to compute event.old)
        before ``task`` exists; traits_init covers the initial sync."""
        ack_times = self.preferences.protocol_tree_ack_times
        for col in self.columns:
            if col.id not in ack_times:
                continue
            seconds = ack_times[col.id]
            ack_time_s = float("inf") if seconds == ACK_WAIT_FOREVER else float(seconds)
            if col.handler.ack_time_s != ack_time_s:
                logger.info(
                    f"Protocol Tree: ack wait changed for {col.id} column: "
                    f"{col.handler.ack_time_s}s --> {ack_time_s}s"
                )
                col.handler.ack_time_s = ack_time_s

    @observe("manager.rows_changed")
    def _on_manager_rows_changed(self, event):
        """Structural mutation — re-check the baseline path set."""
        self.protocol_state_tracker.on_structure_changed(self.manager)

    @observe("manager.rows_changed", dispatch="ui", post_init=True)
    def _on_rows_changed_rebuild_timeline(self, event=None):
        self._rebuild_timeline()

    @observe("manager.cell_changed", dispatch="ui")
    def _on_manager_cell_changed(self, event):
        """Cell value edit — incremental dirty update for the one cell."""
        payload = event.new

        if not isinstance(payload, dict):
            return

        path = payload.get("path")
        col_id = payload.get("col_id")

        if path is None or col_id is None:
            return

        self.protocol_state_tracker.on_cell_changed(
            path,
            col_id,
            self.manager,
        )

        clamp_trail_overlay_for_row(self.manager, path, col_id)
        reconcile_repeat_duration_for_row(
            self.manager, path, col_id, self.protocol_state_tracker.is_active
        )
        self._maybe_live_reapply(path, col_id)

        # Cell values feed the timeline too (step labels, the Step Rep and
        # Phase Rep combos, the full view's frame list); rows_changed does
        # not fire for a cell edit.
        self._rebuild_timeline()

    @observe("protocol_history:undo_manager:stack_updated", post_init=True)
    def _on_protocol_history_changed(self, event):
        """Undo/redo availability and names moved: refresh the quick-action
        buttons' enabled state and tooltips."""
        controller = (
            self._pane.quick_actions_controller if self._pane is not None else None
        )

        if controller is not None:
            controller.refresh_enabled()

    @observe("task.window.application.experiment_changed", dispatch="ui")
    def _on_experiment_changed(self, event):
        # The application can switch experiments before this pane is
        # mounted; the view reads the current experiment when it is built.
        if self._pane is not None:
            self._pane._on_experiment_changed()
            self.preflight.invalidate()

    @observe("task.window.closing", dispatch="ui")
    def _on_window_closing(self, event):
        """Veto the window close (title-bar X or File->Exit) when the
        protocol is dirty and the user elects to keep it open.

        The window's ``closing`` event is the only vetoable point:
        TasksApplication.exit() fires it per window and aborts when
        vetoed, and the title-bar X routes through the same event.
        (``application_exiting`` is NOT vetoable — it fires from
        _prepare_exit AFTER every closing veto has already passed, so
        vetoing there let the app quit anyway.) ``event.new`` carries
        the Vetoable.
        """
        # With AutoSave on, edits still inside the debounce window are
        # written before the unsaved-changes check, so closing keeps them.
        if self._pane is not None:
            self._pane.autosave_controller.flush()

        if not self.protocol_state_tracker.is_modified:
            return

        global _EXITED

        if not _EXITED:
            user_choice = confirm(
                None,  # the dock pane is not a QWidget — no dialog parent
                "Current protocol has unsaved changes.\nExit without saving?",
                title="Unsaved Protocol Changes",
                cancel=False,
            )
            # Veto only an explicit "No" — dismissing the dialog via the
            # window X maps to CANCEL and lets the exit proceed, matching
            # the original pane behaviour.
            if user_choice == NO:
                event.new.veto = True
            else:
                _EXITED = True

    # Wire the pane to the status model — the single source of truth for
    # the current step (issue #471). The tree's active-step highlight and the
    # nav cursor (_current_row) follow ``model.current_step_path``; tree
    # editability follows ``model.running``. Called by the composition root
    # after the controller is built.
    @observe("status_controller:model:current_step_path", dispatch="ui")
    def _on_current_step_path_changed(self, event):
        path = event.new
        row = None
        if path is not None:
            try:
                row = self._pane.manager.get_row(tuple(path))
            except (IndexError, KeyError):
                row = None
        self._current_row = row
        self._pane.widget.highlight_active_row(row)
        self._refresh_timeline_position()

    ## Observe status bar model changes and modify view accordingly
    @observe(
        "status_controller:model:[step_index, step_total, phase_index, phase_total]",
        dispatch="ui",
        post_init=True,
    )
    def _on_counts_changed(self, event=None):
        model = self.status_controller.model
        self._pane.status_bar._refresh_counts(
            current=model.step_index, total=model.step_total
        )
        self._refresh_timeline_position()

    @observe(
        "status_controller:model:[frame_index, step_rep_index]",
        dispatch="ui",
        post_init=True,
    )
    def _on_timeline_frame_changed(self, event=None):
        # A step's repetitions advance the execution frame / step-rep without
        # changing the distinct step or phase counters, so _on_counts_changed
        # never fires for them. Refresh here so the Step Rep combo and the
        # full-view playhead track the running repetition.
        self._refresh_timeline_position()

    @observe(
        "status_controller:model:[repeats_completed, repeats_total]",
        dispatch="ui",
        post_init=True,
    )
    def _on_repeats_changed(self, event=None):
        self._pane.status_bar._refresh_repeats(
            self.status_controller.model.repeats_completed
        )

    @observe(
        "status_controller:model:[recent_step_name, next_step_name, rep_chain_label]",
        dispatch="ui",
        post_init=True,
    )
    def _on_names_changed(self, event=None):
        model = self.status_controller.model
        self._pane.status_bar._refresh_names(
            model.recent_step_name, model.next_step_name, model.rep_chain_label
        )
        # rep_chain_label changes on every repetition (step or group), so this
        # reliably advances the Step Rep combo even when no step/phase counter
        # moved (a no-phase repeated step).
        self._refresh_timeline_position()

    @observe("status_controller:model:running", dispatch="ui", post_init=True)
    def _on_protocol_running_changed(self, event):
        # Lock the tree while a run is in progress (issue #471) and drive the
        # live time-readout poll job off the same running flag. Advanced Mode
        # reopens cell-value editing mid-run (#434) — see _recompute_tree_editable.
        self._recompute_tree_editable()
        tb = getattr(self._pane, "timeline_bar", None)
        if tb is not None:
            tb.set_running(bool(event.new))
            self._refresh_timeline_position()  # show/hide rep controls
        # Idle phase-nav buttons follow the run state directly: the DV's
        # force-exit echo (PHASE_NAVIGATION_MODE "False") arrives over Redis
        # a beat later, and the buttons must not stay up during a run (#493).
        nb = getattr(self._pane, "navigation_bar", None)
        if nb is not None:
            nb.show_idle_phase_controls(self._idle_nav_active())
        sched = self._protocol_poll_scheduler
        if sched is None:
            return
        if event.new:
            if sched.state == STATE_PAUSED:
                sched.resume()
            elif sched.state == STATE_STOPPED:
                sched.start()
        else:
            self._update_protocol_time()  # final freeze-frame (GUI thread)
            if sched.state == STATE_RUNNING:
                sched.pause()

    @observe("sync:advanced_mode", dispatch="ui", post_init=True)
    def _on_advanced_mode_changed(self, event):
        """Operator toggled Advanced Mode (ADVANCED_MODE_CHANGE). Keep the
        live run's context in step so RoutesHandler stamps the right
        editability into its per-step display message, and re-evaluate the
        tree's editability so a mid-run toggle takes effect at once (#434)."""
        ctx = self.executor._active_proto_ctx
        if ctx is not None:
            ctx.advanced_mode = bool(event.new)
        self._recompute_tree_editable()

    @observe(
        "protocol_mirror:in_charge, sync:_protocol_running",
        dispatch="ui",
        post_init=True,
    )
    def _on_remote_control_changed(self, event):
        self._apply_remote_control_state()

    def _apply_remote_control_state(self):
        """On a joined laptop: read-only, run controls off, while the portable
        is in charge; while the laptop holds the lock, editable as the
        portable is (locked while it runs) with its run controls forwarded."""

        if self.status_controller is None or not self._follows_remote_run():
            return

        in_charge = self.protocol_mirror.in_charge
        tooltip = "" if in_charge else PORTABLE_IN_CONTROL_TOOLTIP

        self._recompute_tree_editable()

        for widget in (
            self._pane.navigation_bar.nav_container,
            self._pane.quick_action_bar,
        ):
            widget.setEnabled(in_charge)
            widget.setToolTip(tooltip)

    @observe("protocol_mirror:run_refused", dispatch="ui")
    def _on_remote_run_refused(self, event):
        """Joined laptop: say why the portable did not run this side's Run,
        in a notice that closes itself and leaves the window usable."""
        information(
            self.control,
            event.new,
            title="Run Not Started",
            cancel=False,
            modal=False,
            timeout=RUN_REFUSED_NOTICE_MS,
        )

    @observe("sync:phase_nav_mode", dispatch="ui", post_init=True)
    def _on_phase_nav_mode_changed(self, event):
        """Mode checkbox toggled anywhere (DV sidebar, this pane, force-exit
        on run start): sync the checkbox, the nav-bar phase buttons and the
        timeline."""
        active = self._idle_nav_active()
        check = getattr(self._pane, "phase_nav_check", None)
        if check is not None:
            check.blockSignals(True)
            check.setChecked(bool(self.sync.phase_nav_mode))
            check.blockSignals(False)
        self._pane.navigation_bar.show_idle_phase_controls(active)
        if active:
            self._update_idle_phase_nav_buttons()
        self._refresh_timeline_position()

    @observe("sync:[phase_nav_index, phase_nav_total]", dispatch="ui", post_init=True)
    def _on_phase_nav_state_changed(self, event):
        if not self._idle_nav_active():
            return
        self._update_idle_phase_nav_buttons()
        self._refresh_timeline_position()

    def _update_idle_phase_nav_buttons(self):
        total = int(self.sync.phase_nav_total)
        index = int(self.sync.phase_nav_index)
        self._pane.navigation_bar.set_phase_navigation_enabled(
            total > 0 and index > 0,
            total > 0 and index < total - 1,
        )

    ######### Helpers ###################
    def _tree_edit_policy(self):
        """Return (editable, structural) from (running, advanced_mode). Idle:
        fully editable. Running: cell-value editing only when Advanced Mode
        is on, and structural edits (Add/Delete/Paste) locked regardless
        (#434/#471). A joined laptop counts the portable's run as running,
        and edits nothing while the portable is in charge."""

        if self._follows_remote_run() and not self.protocol_mirror.in_charge:
            return False, False

        running = bool(self.status_controller.model.running) or (
            is_joined_remote() and self.sync._protocol_running
        )
        ctx = self.executor._active_proto_ctx
        advanced = (
            bool(ctx.advanced_mode)
            if ctx is not None
            else bool(self.sync.advanced_mode)
        )

        return (not running) or advanced, not running

    def _recompute_tree_editable(self):
        """Set the tree's editability from ``_tree_edit_policy``."""
        editable, structural = self._tree_edit_policy()
        self._pane.widget.set_editable(editable=editable, structural=structural)
        # Protocol-wide, so locked for a run like the structure, and already
        # while its start message is on the warm-up screen.
        self._pane.protocol_messages_controller.editable = (
            structural and not self._wait_active
        )

    def _column_by_id(self, col_id):
        for col in self.manager.columns:
            if col.model.col_id == col_id:
                return col
        return None

    def _maybe_live_reapply(self, path, col_id):
        """Advanced-mode edit to the running step's cell: re-apply it to
        hardware now via the column's on_live_edit hook (#434). No-op unless a
        run is active in Advanced Mode and the edited row is the current step."""
        ctx = self.executor._active_proto_ctx
        if ctx is None or not bool(ctx.advanced_mode):
            return
        current = self.status_controller.model.current_step_path
        if current is None or tuple(path) != tuple(current):
            return
        col = self._column_by_id(col_id)
        row = self._current_row
        if col is None or row is None:
            return
        try:
            col.handler.on_live_edit(row, ctx)
        except Exception:
            logger.exception(f"live re-apply of {col_id!r} on the running step failed")

    def _emit_time_update_tick(self):
        # Runs on the scheduler's background thread. Setting the Traits event
        # hands the GUI-thread refresh off to _update_protocol_time via its
        # dispatch="ui" observer — no widget access happens here.
        self.protocol_time_update_event = time.monotonic()

    @observe("protocol_time_update_event", dispatch="ui")
    def _update_protocol_time(self, event=None):
        model = self.status_controller.model
        status_view = self._pane.status_bar

        # event.new is the tick's monotonic timestamp; direct calls (initial
        # paint, freeze-frame on stop) pass no event and read the clock here.`
        now = event.new if event is not None else time.monotonic()
        self.preflight.follow_clock(now)

        status_view.update_total_time(
            elapsed=model.protocol_clock.elapsed(now),
            active=model.protocol_clock.active(now),
        )

        status_view.update_step_time(
            elapsed=model.step_clock.elapsed(now),
            active=model.step_clock.active(now),
        )

        status_view.update_phase_status(
            elapsed=model.phase_clock.elapsed(now),
            active=model.phase_clock.active(now),
            target=model.phase_target_s,
            current_phase_idx=model.phase_index,
            total_phases=model.phase_total,
        )
