# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Reusable host widget for the pluggable protocol tree's full UX.

Owns the RowManager + ProtocolTreeWidget + ProtocolExecutor + the
NavigationBar / StatusBar / experiment-bar trio. Mounted by both the
demo window (BasePluggableProtocolDemoWindow) and the full-app dock
pane (PluggableProtocolDockPane).

Service injection (``application``, ``experiment_manager``,
``sticky_manager``) is optional. When None, the corresponding
experiment-bar buttons stay log-only stubs (matches today's demo UX).
When supplied, the pane connects the real handlers — see Task 6 of
PPT-10.1 for the full wiring rules.
"""

from __future__ import annotations

# Standard library imports.
import filecmp
import json
from pathlib import Path

# Enthought library imports.
from pyface.api import GUI
from pyface.qt.QtCore import (
    QEventLoop,
    QModelIndex,
    Qt,
    QThread,
    QTimer,
    QUrl,
    Signal,
)
from pyface.qt.QtGui import QFont, QKeySequence, QShortcut
from pyface.qt.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QProgressDialog,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

# Microdrop package imports.
from device_viewer.consts import (
    DEVICE_REPO_DIR_KEY,
    DEVICE_SVG_PATH_KEY,
    DEVICE_VIEWER_LOAD_SVG_REQUEST,
)
from microdrop_application.dialogs.pyface_wrapper import (
    NO,
    YES,
    choose,
    confirm,
    success,
)
from microdrop_application.dialogs.pyface_wrapper import (
    error as error_dialog,
)
from microdrop_application.dialogs.pyface_wrapper import (
    information as information_dialog,
)
from microdrop_application.helpers import get_microdrop_redis_globals_manager
from pluggable_protocol_tree.consts import (
    ELECTRODES_STATE_APPLIED,
    PKG,
    PROTOCOL_FILE_DIALOG_FILTER,
    PROTOCOL_REDO_SHORTCUTS,
    PROTOCOL_UNDO_SHORTCUT,
)
from pluggable_protocol_tree.models.protocol_autosave import ProtocolAutosaveModel
from pluggable_protocol_tree.models.protocol_messages import record_message_timings
from pluggable_protocol_tree.models.row import GroupRow
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.legacy_protocol_import import (
    build_protocol_payload,
    convert_legacy_protocol,
    legacy_device_display_name,
    read_device_svg_channel_map,
    read_legacy_protocol,
)
from pluggable_protocol_tree.services.persistence import (
    _RESERVED_ROW_METADATA_FIELDS,
    read_valid_protocol_file,
    repeat_duration_controls_in,
    validate_protocol_schema,
    write_protocol_file,
)
from pluggable_protocol_tree.services.preferences import ProtocolPreferences
from pluggable_protocol_tree.services.protocol_autosave_controller import (
    ProtocolAutosaveController,
)
from pluggable_protocol_tree.services.protocol_history import ProtocolHistory
from pluggable_protocol_tree.services.protocol_messages_controller import (
    ProtocolMessagesController,
)
from pluggable_protocol_tree.services.protocol_run_settings_controller import (
    ProtocolRunSettingsController,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)
from pluggable_protocol_tree.services.protocol_validator import validate_protocol
from pluggable_protocol_tree.views.autosave_checkbox import AutosaveCheckbox
from pluggable_protocol_tree.views.experiment_label import ExperimentLabel
from pluggable_protocol_tree.views.legacy_import_dialog import LegacyImportDialog
from pluggable_protocol_tree.views.navigation_bar import (
    NavigationBar,
    StatusBar,
    make_separator,
)
from pluggable_protocol_tree.views.protocol_messages_view import (
    ProtocolMessagesButton,
)
from pluggable_protocol_tree.views.protocol_run_settings_view import (
    ProtocolRunSettingsButton,
)
from pluggable_protocol_tree.views.protocol_validator_presenter import (
    confirm_report,
)
from pluggable_protocol_tree.views.quick_action_bar import QuickActionBar
from pluggable_protocol_tree.views.run_start_overlay import RunStartOverlay
from pluggable_protocol_tree.views.timeline_bar import TimelineBar
from pluggable_protocol_tree.views.touch_tree_tools import TouchTreeTools
from pluggable_protocol_tree.views.tree_widget import ProtocolTreeWidget

# Microdrop style imports.
from microdrop_style.button_styles import ICON_FONT_FAMILY
from microdrop_style.icons.icons import ICON_FOLDER_OPEN

# Microdrop utils imports.
from microdrop_utils.decorators import attempt_func_execution_with_error_dialog
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.file_drop_filter import FileDropFilter
from microdrop_utils.file_handler import next_free_numbered_path, safe_copy_file

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# Shared Redis-backed state (device SVG path published by the device viewer,
# realtime mode mirrored by the status panel). The proxy connects lazily;
# reads are wrapped in try/except where no-Redis must be tolerated.
app_globals = get_microdrop_redis_globals_manager()

# Auto-dismiss timeout for the preview-complete toast.
PREVIEW_COMPLETE_TOAST_MS = 3000
# app_globals value used when no device SVG path has been published
# (legacy protocol_grid sentinel — saves then land in a "Null" subfolder).
NO_DEVICE_SVG_SENTINEL = "Null"
# Run-outcome sentinels threaded from the terminal handlers through
# _on_protocol_terminated into _run_completion_flow.
RUN_OUTCOME_FINISHED = "finished"
RUN_OUTCOME_ABORTED = "aborted"
RUN_OUTCOME_ERROR = "error"


class ProtocolTreePane(QWidget):
    """Hosts the pluggable protocol tree with full UX scaffolding.

    Layered top-to-bottom:
      NavigationBar  (playback + step nav + experiment bar in left slot)
      StatusBar      (step/phase elapsed, repetition counter, recent/next labels)
      separator
      ProtocolTreeWidget
    """

    phase_acked = Signal()
    # Emitted by the logging controller from a worker thread when the
    # deferred flush completes; QueuedConnection in __init__ marshals it
    # back to the GUI thread so the success dialog runs there.
    _logging_complete = Signal(object)
    # Emitted (from the flush worker thread) with the error message and
    # whether the data files were saved, when they or a requested report could
    # not be written; QueuedConnection marshals it to the GUI thread.
    _report_failed = Signal(str, bool)
    # Quick-actions toolbar feed: emit True/False on protocol start/end,
    # parameterless selection_changed on each tree selection move.
    # QuickActionsController listens to both to drive button enabled state.
    protocol_running_changed = Signal(bool)
    selection_changed = Signal()
    # Relayed from the tree widget: the user asked to run only the selected
    # rows (issue #558). Carries the normalized selection roots. The dock
    # pane owns run control and connects to this.
    run_selected_requested = Signal(list)

    def __init__(
        self,
        columns_or_manager,
        *,
        application=None,
        experiment_manager=None,
        sticky_manager=None,
        device_viewer_sync=None,
        phase_ack_topic=ELECTRODES_STATE_APPLIED,
        preferences=None,
        quick_actions=None,
        protocol_state_tracker=None,
        protocol_history=None,
        parent=None,
    ):
        super().__init__(parent)

        if isinstance(columns_or_manager, RowManager):
            self.manager = columns_or_manager
        else:
            self.manager = RowManager(columns=list(columns_or_manager))

        self.application = application
        self.experiment_manager = experiment_manager
        self.sticky_manager = sticky_manager
        self.phase_ack_topic = phase_ack_topic
        # Protocol preferences model, passed down from the dock pane in the
        # full app (bound to the application's preferences there). Demos and
        # headless tests get a standalone instance against the global default
        # preferences node, so every consumer can rely on it being present.
        self.preferences = preferences or ProtocolPreferences()

        self.protocol_state_tracker = (
            protocol_state_tracker or PluggableProtocolStateTracker()
        )

        # Undo/redo of protocol edits (#967). The dock pane hands in the one it
        # owns; standalone panes get their own.
        self.protocol_history = protocol_history or ProtocolHistory(
            manager=self.manager,
            protocol_state_tracker=self.protocol_state_tracker,
            schedule_flush=GUI.invoke_later,
        )

        self.protocol_history.before_record = lambda: record_message_timings(
            self.manager,
            self.preferences.step_message_timing,
            self.preferences.group_message_timing,
        )

        self.widget = ProtocolTreeWidget(
            self.manager, preferences=self.preferences, parent=self
        )

        # Loading screen shown over the tree during the executor's pre-protocol
        # wait (realtime settle, etc.). Same widget the old protocol_grid used.
        # It also carries the protocol's start message and the operator's OK.
        self.loading_overlay = RunStartOverlay(self.widget.tree)

        self.device_viewer_sync = device_viewer_sync
        if self.device_viewer_sync is not None:
            self.device_viewer_sync.attach(self.widget)

        # Re-emit the tree's selectionChanged as a parameterless signal so
        # the QuickActionsController doesn't have to know about Qt selection
        # models. The pane already constructed self.widget above.
        self.widget.tree.selectionModel().selectionChanged.connect(
            lambda *_: self.selection_changed.emit()
        )

        # Relay the tree's run-selected request up to whoever owns the
        # executor (the dock pane in the full app; nothing in the demos,
        # where the signal simply goes unconnected).
        self.widget.run_selected_requested.connect(self.run_selected_requested)

        self._build_status_bar()
        self.btn_protocol_messages = ProtocolMessagesButton()
        self.protocol_messages_controller = ProtocolMessagesController(
            manager=self.manager,
            button=self.btn_protocol_messages,
            pane=self,
        )
        self.btn_protocol_run_settings = ProtocolRunSettingsButton()
        self.protocol_run_settings_controller = ProtocolRunSettingsController(
            manager=self.manager,
            preferences=self.preferences,
            button=self.btn_protocol_run_settings,
            pane=self,
        )
        self._build_navigation_bar()
        self._install_navigation_shortcuts()
        self._install_history_shortcuts()
        self._build_autosave()
        self.timeline_bar = TimelineBar()
        self.timeline_controls = self._build_timeline_controls()
        self._build_experiment_bar()

        # Quick-actions toolbar. The BAR is a layout element built here (so
        # _build_layout can insert it under the tree); its CONTROLLER is
        # created by the dock pane — the composition root — once it exists,
        # so the action ctx can carry the dock pane (ctx.dock_pane.*). Hidden
        # while empty, so a plugin loaded later can still fill it.
        self.quick_action_bar = QuickActionBar(list(quick_actions or []), self)
        self.quick_actions_controller = None

        # Touch Select / More for the tree: empty unless Touch mode is on.
        self.touch_tree_tools = TouchTreeTools(self.widget, parent=self)

        self._build_layout()

        self._file_drop_filter = FileDropFilter(
            self,
            prepare_file=read_valid_protocol_file,
            can_accept=self.widget.can_show_row_menu,
            on_drop=lambda path, data: self.load_protocol_from_path(
                path, preloaded_data=data
            ),
            extra_targets=(self.widget.tree, self.widget.tree.viewport()),
            drop_title="Drop to Open Protocol",
            loading_title="Checking Protocol…",
            icon=ICON_FOLDER_OPEN,
        )

        # The flush_scheduler shows a "Generating Run Report..." progress
        # dialog around the report build (legacy parity, mirrors
        # protocol_grid's with_loading_screen("Generating Run Report...")).
        # The flush runs in a QThread to keep the GUI responsive while
        # plotly renders charts; the completion_callback is routed through a
        # Qt signal so the success dialog ends up back on the GUI thread.
        # The logging controller + executor lifecycle handlers that drive
        # these signals are owned by the composition root (the dock pane),
        # which constructs the ProtocolLoggingController pointing at the
        # _logging_complete / _report_failed / _schedule_flush_with_progress /
        # _logs_settling_time_s members below — those stay here because they
        # are the GUI-thread bridge + dialog presentation (pure view).
        self._logging_complete.connect(self._on_logging_complete, Qt.QueuedConnection)
        self._report_failed.connect(self._on_report_failed, Qt.QueuedConnection)

        # The nav cursor (_current_row), preview-mode flag, and run guards
        # now live on the composition root (the dock pane), which owns the
        # executor and all run control. The pane is a pure view.

        # The active-step highlight + the nav cursor follow the status model
        # (current_step_path / running) via observers wired by the dock pane;
        # button state + executor signals are wired there too.

        # Set the initial experiment label (application is None in
        # standalone demos/tests — the label just stays blank there).
        if self.application is not None:
            cur = self.application.current_experiment_directory
            if cur is not None:
                self.experiment_label.update_experiment_id(cur.stem)

    def _build_status_bar(self):
        self.status_bar = StatusBar()
        phase_enabled = self.phase_ack_topic is not None
        self.status_bar.lbl_phase_time.setVisible(phase_enabled)

    def _build_navigation_bar(self):
        self.navigation_bar = NavigationBar()

    def _install_navigation_shortcuts(self):
        """Keyboard shortcuts for the navigation-bar buttons, active whenever
        the protocol pane (the tree included) has focus (#517).

        Each shortcut fires its button's ``click()``, which is a no-op on a
        disabled button — so the shortcuts inherit the buttons' run-state
        enablement and existing wiring without re-deriving handlers. Hidden
        buttons are skipped too (the phase cluster is hidden outside
        phase-by-phase mode). Ctrl-modified keys avoid clashing with the
        tree's own bare-arrow navigation and Space checkbox toggle; Esc is
        deliberately left to the tree's clear-selection (#519)."""
        nb = self.navigation_bar
        # Play/Pause/Resume is special — the visible one of play/resume is
        # clicked (see _activate_play).
        bindings = [
            ("W", nb.btn_prev),
            ("S", nb.btn_next),
            ("A", nb.btn_first),
            ("D", nb.btn_last),
            ("Ctrl+Left", nb.btn_prev_phase),
            ("Ctrl+Right", nb.btn_next_phase),
            ("Ctrl+.", nb.btn_stop),
        ]
        self._nav_shortcuts = []  # keep refs (PySide6 GCs stray QShortcuts)
        for seq, btn in bindings:
            self._add_shortcut(seq, lambda b=btn: self._click_if_active(b))
            self._append_shortcut_to_tooltip(btn, seq)
        # Play / Pause / Resume: whichever of play / resume is currently shown.
        self._add_shortcut("Ctrl+R", self._activate_play)
        for btn in (nb.btn_play, nb.btn_resume):
            self._append_shortcut_to_tooltip(btn, "Ctrl+R")

    def _install_history_shortcuts(self):
        """Undo/redo protocol edits from anywhere in the protocol pane (#967).

        Bound once, here, never also on the tree: a key bound by two
        shortcuts whose contexts overlap is ambiguous and fires neither
        (#961). Pane-scoped, so the device viewer keeps its own Ctrl+Z, and
        an open cell editor keeps Ctrl+Z for its text (see ``undo``)."""
        bindings = [(PROTOCOL_UNDO_SHORTCUT, self.undo)]
        bindings += [(seq, self.redo) for seq in PROTOCOL_REDO_SHORTCUTS]
        self._history_shortcuts = []  # keep refs (PySide6 GCs stray QShortcuts)

        for seq, slot in bindings:
            shortcut = QShortcut(QKeySequence(seq), self)
            shortcut.setContext(Qt.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
            self._history_shortcuts.append(shortcut)

    def _add_shortcut(self, seq, slot):
        sc = QShortcut(QKeySequence(seq), self)
        sc.setContext(Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(slot)
        self._nav_shortcuts.append(sc)

    def _activate_play(self):
        """Trigger the visible play-or-resume control (btn_play in normal
        mode, btn_resume in phase-by-phase mode)."""
        nb = self.navigation_bar
        for btn in (nb.btn_resume, nb.btn_play):
            if self._click_if_active(btn):
                return

    @staticmethod
    def _click_if_active(btn) -> bool:
        """Click ``btn`` only when it is visible and enabled; returns whether
        it was clicked. Visibility matters because the phase cluster stays in
        the layout (hidden) outside phase mode."""
        if btn.isVisible() and btn.isEnabled():
            btn.click()
            return True
        return False

    @staticmethod
    def _append_shortcut_to_tooltip(btn, seq):
        """Surface the shortcut in the button's tooltip, e.g.
        'Next Step (Ctrl+Right)'."""
        base = btn.toolTip()
        hint = QKeySequence(seq).toString(QKeySequence.NativeText)
        # Check for the parenthesised form, not a bare substring: a
        # single-letter hint like "S" is otherwise "found" inside words
        # like "Step" and the append is wrongly skipped.
        if base and hint and f"({hint})" not in base:
            btn.setToolTip(f"{base} ({hint})")

    def _build_timeline_controls(self):
        """Step-rep and phase-rep selectors (side by side) + the 'show full
        timeline', 'phase navigation' and AutoSave toggles and the protocol
        messages and run settings buttons, shown beneath the
        timeline when the current step has repetitions or the protocol is
        idle. The dock-pane controller populates, shows/hides, wires."""
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 0, 8, 0)
        layout.setSpacing(6)
        self.timeline_step_rep_label = QLabel("Step Rep")
        self.timeline_step_rep_combo = QComboBox()
        self.timeline_step_rep_combo.setToolTip("Jump to a step repetition")
        self.timeline_phase_rep_label = QLabel("Phase Rep")
        self.timeline_phase_rep_combo = QComboBox()
        self.timeline_phase_rep_combo.setToolTip("Jump to a phase repetition")
        self.timeline_show_full_check = QCheckBox("Show full timeline")
        self.timeline_show_full_check.setToolTip(
            "Show every phase/step across all repetitions instead of a "
            "collapsed base loop"
        )
        layout.addWidget(self.timeline_step_rep_label)
        layout.addWidget(self.timeline_step_rep_combo)
        layout.addWidget(self.timeline_phase_rep_label)
        layout.addWidget(self.timeline_phase_rep_combo)
        layout.addWidget(self.timeline_show_full_check)
        self.phase_nav_check = QCheckBox("Phase navigation")
        self.phase_nav_check.setToolTip(
            "Step through the selected step's route phases without running "
            "the protocol (synced with the device viewer sidebar)"
        )
        layout.addWidget(self.phase_nav_check)
        layout.addWidget(self.autosave_checkbox.control)
        layout.addSpacing(6)
        layout.addWidget(self.btn_protocol_messages)
        layout.addWidget(self.btn_protocol_run_settings)
        layout.addStretch()
        row.setVisible(False)
        return row

    def _build_experiment_bar(self):
        icon_font = QFont(ICON_FONT_FAMILY)
        icon_font.setPixelSize(20)

        self.btn_new_exp = QToolButton()
        self.btn_new_exp.setText("note_add")
        self.btn_new_exp.setFont(icon_font)
        self.btn_new_exp.setToolTip("New Experiment")
        self.btn_new_exp.setCursor(Qt.PointingHandCursor)
        self.btn_new_exp.clicked.connect(self._on_new_experiment)

        self.experiment_label = ExperimentLabel()

        self.btn_new_note = QToolButton()
        self.btn_new_note.setText("sticky_note")
        self.btn_new_note.setFont(icon_font)
        self.btn_new_note.setToolTip("New Note")
        self.btn_new_note.setCursor(Qt.PointingHandCursor)
        self.btn_new_note.clicked.connect(self._on_new_note)

        self.experiment_label.clicked.connect(self._on_experiment_label_clicked)

        self.navigation_bar.add_widget_to_left_slot(self.btn_new_exp)
        self.navigation_bar.add_widget_to_left_slot(self.experiment_label)
        self.navigation_bar.add_widget_to_left_slot(self.btn_new_note)

    def _build_autosave(self):
        """AutoSave (#966): the controller writes debounced changes through
        ``autosave_protocol``. Its checkbox sits right of "Phase navigation"
        in the timeline controls row; the dock pane adds the app status-bar
        glyph, which follows the same model."""
        self.autosave_controller = ProtocolAutosaveController(
            model=ProtocolAutosaveModel(tracker=self.protocol_state_tracker),
            manager=self.manager,
            preferences=self.preferences,
            write_protocol=self.autosave_protocol,
        )
        self.autosave_checkbox = AutosaveCheckbox(model=self.autosave_controller.model)

    def _build_layout(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.navigation_bar)
        layout.addWidget(self.timeline_bar)
        layout.addWidget(self.timeline_controls)
        layout.addWidget(self.status_bar)
        layout.addWidget(make_separator())
        layout.addWidget(self.widget)

        # The touch tools sit beside the quick actions, outside their
        # scrolling row, so they never scroll out of reach.
        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(0)

        actions_row.addWidget(self.quick_action_bar, 1)
        actions_row.addWidget(self.touch_tree_tools)
        layout.addLayout(actions_row)

    # --- thin view ops (driven by the dock-pane controller) ----------
    # The dock pane owns the executor, the status controller, and all run
    # control (issue #471). It drives these pure-view methods; the pane never
    # touches the executor or status controller itself.

    def select_row(self, row):
        """Move the tree's current selection to ``row`` (pure view)."""
        self.widget.set_current_row(row)

    def selected_step_path(self):
        """Path tuple of the tree's currently-selected execution step, or
        None when the selection isn't a step."""
        idx = self.widget.tree.currentIndex()
        if not idx.isValid():
            return None
        path = self.widget.index_to_path(idx)
        for row in self.manager.iter_execution_steps():
            if tuple(row.path) == path:
                return path
        return None

    # --- button state (view) -----------------------------------------

    def enter_idle_buttons(self):
        nb = self.navigation_bar
        nb.btn_play.setEnabled(True)
        nb.show_play_state()
        nb.btn_stop.setEnabled(False)
        for btn in (nb.btn_first, nb.btn_prev, nb.btn_next, nb.btn_last):
            btn.setEnabled(True)
        nb.action_preview.setEnabled(True)

    def enter_running_buttons(self):
        nb = self.navigation_bar
        nb.btn_play.setEnabled(True)
        nb.show_pause_state()
        nb.btn_stop.setEnabled(True)
        for btn in (nb.btn_first, nb.btn_prev, nb.btn_next, nb.btn_last):
            btn.setEnabled(False)
        nb.action_preview.setEnabled(False)

    def enter_paused_buttons(self):
        nb = self.navigation_bar
        nb.show_resume_state()
        for btn in (nb.btn_first, nb.btn_prev, nb.btn_next, nb.btn_last):
            btn.setEnabled(True)

    def enter_resumed_buttons(self):
        nb = self.navigation_bar
        nb.show_pause_state()
        for btn in (nb.btn_first, nb.btn_prev, nb.btn_next, nb.btn_last):
            btn.setEnabled(False)
        nb.merge_phase_controls_to_play_button()

    def split_to_phase_controls(self):
        self.navigation_bar.split_play_button_to_phase_controls()

    # --- loading overlay (view) --------------------------------------

    def show_loading(self, msg, ms, start_message=""):
        self.loading_overlay.show_run_start(msg, ms, start_message)

    def stop_loading(self):
        self.loading_overlay.stop_loading()

    def freeze_loading(self):
        self.loading_overlay.pause()

    def resume_loading(self):
        self.loading_overlay.resume()

    def show_protocol_error_dialog(self, message: str) -> None:
        """Pure view: present the protocol-error dialog (the pane already
        owns dialog presentation for save/load/import errors above; the
        composition root decides WHEN a run has errored, this just shows
        it)."""
        error_dialog(parent=None, title="Protocol error", message=str(message))

    def navigable_steps(self):
        """Distinct steps in execution order for the step cursor.

        iter_execution_steps() expands repetitions — a Reps=N step (or a
        step nested under a Reps=N group) is yielded N times as the *same*
        row. The cursor navigates structural steps, so collapse those
        repeats to one entry per row; otherwise next/prev would re-select
        the same row and the cursor would never advance past a repeated step.
        """
        seen = set()
        steps = []
        for row in self.manager.iter_execution_steps():
            if row.uuid in seen:
                continue
            seen.add(row.uuid)
            steps.append(row)
        return steps

    def _suppress_sync_publish(self):
        """Context manager wrapping a programmatic selection move so the
        sync controller's currentChanged slot does not trigger a publish."""
        pane = self

        class _Guard:
            def __enter__(self_):
                if pane.device_viewer_sync is not None:
                    pane.device_viewer_sync._suppress_publish = True

            def __exit__(self_, *exc):
                if pane.device_viewer_sync is not None:
                    pane.device_viewer_sync._suppress_publish = False

        return _Guard()

    @attempt_func_execution_with_error_dialog
    def clear_highlights(self):
        """Reset the tree's selection + active-row highlight to the idle
        visual state. Status-bar fields are owned by ProtocolStatusModel and
        reset on the next run (on_protocol_start). The nav cursor
        (_current_row) lives on the dock pane, which resets it alongside."""
        with self._suppress_sync_publish():
            self.widget.highlight_active_row(None)
            self.widget.tree.clearSelection()
            self.widget.tree.setCurrentIndex(QModelIndex())

    def _logs_settling_time_s(self) -> float:
        """Settling provider injected into the logging controller. Reads
        the preference at flush-schedule time, so live preference edits
        take effect on the next run without re-wiring."""
        return float(self.preferences.logs_settling_time_s)

    # --- undo / redo -----------------------------------------------
    def _is_editing_cell(self):
        """True while a cell editor is open in the tree; it owns Ctrl+Z/Y
        then, for its own text."""
        return self.widget.tree.state() == QAbstractItemView.State.EditingState

    def undo(self):
        """Undo the newest protocol edit (ignored mid-run and while a cell
        is being edited)."""
        if not self._is_editing_cell():
            self.protocol_history.undo()

    def redo(self):
        """Redo the newest undone protocol edit (ignored mid-run and while a
        cell is being edited)."""
        if not self._is_editing_cell():
            self.protocol_history.redo()

    # --- save / load -----------------------------------------------
    def _default_protocol_dir(self) -> str:
        """Default directory for the protocol save AND load/import dialogs:
        PROTOCOL_REPO_DIR with a per-device subfolder named after the active
        SVG's stem ("Null" when no device), created if missing (legacy
        protocol_grid parity). Best-effort — falls back to "" (last-used dir)
        when prefs/app_globals are unavailable (headless, no Redis)."""
        try:
            device = Path(
                app_globals.get(DEVICE_SVG_PATH_KEY, NO_DEVICE_SVG_SENTINEL)
            ).stem
            default_dir = Path(self.preferences.PROTOCOL_REPO_DIR) / device
            default_dir.mkdir(parents=True, exist_ok=True)
            return str(default_dir)
        except Exception as e:
            logger.debug(f"default protocol save dir unavailable: {e}")
            return ""

    def _dump_protocol_json(self, path):
        """Write the manager's JSON state to ``path``; raise on failure."""
        write_protocol_file(path, self.manager.to_json())

    def _write_protocol_json(self, path, parent=None) -> bool:
        """Persist the manager's JSON state to ``path``. Returns True on
        success; shows the save-error dialog and returns False on failure."""
        try:
            self._dump_protocol_json(path)
        except Exception as e:
            error_dialog(parent=parent or self, title="Save error", message=str(e))
            return False
        return True

    @attempt_func_execution_with_error_dialog
    def save_to_dialog(self, parent=None):
        """Open a file dialog and persist the manager's JSON state.

        Returns the saved path on success, ``None`` if the user cancels
        or the write fails.
        """
        path, _ = QFileDialog.getSaveFileName(
            parent or self,
            "Save Protocol",
            self._default_protocol_dir(),
            PROTOCOL_FILE_DIALOG_FILTER,
        )
        if not path:
            return None
        if not self._write_protocol_json(path, parent=parent):
            return None
        return path

    def _show_load_progress(self, path, status: str) -> None:
        """Display the pane's loading overlay and flush one paint cycle."""
        self._file_drop_filter.show_loading(path, status=status)
        QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)

    def _read_protocol_json(self, path, parent=None):
        """Read and schema-validate a protocol JSON file; show Load error on failure."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            validate_protocol_schema(data)
        except Exception as e:
            error_dialog(parent=parent or self, title="Load error", message=str(e))

            return None

        return data

    def _apply_protocol_data(self, data, columns_factory, path="", parent=None) -> bool:
        """Validate against live columns/device and replace the manager state."""
        try:
            columns = columns_factory()
            # Device's current electrode->channel map (from
            # DEVICE_VIEWER_GEOMETRY_CHANGED); None when no device/sync is
            # wired -> validator skips device-dependent checks.
            device_map = None

            if self.device_viewer_sync is not None:
                device_map = dict(self.device_viewer_sync.electrode_ids_channels_map)

            report = validate_protocol(data, columns, device_map)

            if not report.is_empty:
                self._show_load_progress(path, "Waiting for Confirmation…")

                if confirm_report(report, parent=parent or self) != YES:
                    return False

            self._show_load_progress(path, "Loading Protocol…")
            # report already shown in the dialog -> don't re-log it
            self.manager.set_state_from_json(
                data,
                columns=columns,
                report_findings=False,
            )
        except Exception as e:
            error_dialog(parent=parent or self, title="Load error", message=str(e))

            return False

        return True

    @attempt_func_execution_with_error_dialog
    def load_from_dialog(self, columns_factory, parent=None):
        """Open a file dialog and replace the manager's state from JSON.

        ``columns_factory`` rebuilds the column list (consumed by
        ``set_state_from_json``); the dock pane and demo window each
        own a different source of truth for it. Returns the loaded path
        on success, ``None`` otherwise.
        """
        path, _ = QFileDialog.getOpenFileName(
            parent or self,
            "Load Protocol",
            self._default_protocol_dir(),
            PROTOCOL_FILE_DIALOG_FILTER,
        )

        if not path:
            return None

        try:
            self._show_load_progress(path, "Checking Protocol…")
            data = self._read_protocol_json(path, parent=parent)

            if data is None:
                return None

            if not self._apply_protocol_data(
                data, columns_factory, path=path, parent=parent
            ):
                return None

            return path
        finally:
            self._file_drop_filter.hide_overlay()

    @attempt_func_execution_with_error_dialog
    def load_protocol_from_path(self, path, columns_factory=None, preloaded_data=None):
        """Load a protocol JSON file at ``path``, respecting locks and dirty state."""
        if not self.widget.can_show_row_menu():
            return None

        try:
            self._show_load_progress(path, "Checking Protocol…")
            # A dialog centres on its parent's geometry: global for windows only.
            parent = self.window()
            data = (
                preloaded_data
                if preloaded_data is not None
                else self._read_protocol_json(path, parent=parent)
            )

            if data is None:
                return None

            if not self._confirm_proceed_or_abort():
                return None

            factory = (
                columns_factory
                if columns_factory is not None
                else (lambda: list(self.manager.columns))
            )

            if not self._apply_protocol_data(data, factory, path=path, parent=parent):
                return None

            self.protocol_state_tracker.set_loaded(path)
            self.protocol_state_tracker.reseed_baseline(self.manager)
            self.protocol_history.reset()

            return path
        finally:
            self._file_drop_filter.hide_overlay()

    # --- file menu actions ------------------------------------------
    def _confirm_proceed_or_abort(self) -> bool:
        """Returns True if the action should proceed.

        Shows a confirm dialog when the protocol is dirty, or when the
        loaded file no longer exists on disk. Returns False if the user
        picks NO.
        """
        # With AutoSave on, edits still inside the debounce window are
        # written first rather than prompted about.
        self.autosave_controller.flush()

        tracker = self.protocol_state_tracker
        if tracker.is_modified:
            logger.warning("Attempting to overwrite unsaved protocol.")
            user_choice = confirm(
                self.window(),
                "Current protocol has unsaved changes.\nProceed without saving?",
                title="Unsaved Protocol Changes",
                cancel=False,
            )
            if user_choice == NO:
                logger.info("Action cancelled due to unsaved changes.")
                return False
        elif (
            tracker.loaded_protocol_path
            and not Path(tracker.loaded_protocol_path).exists()
        ):
            logger.warning("Loaded protocol file no longer exists on disk.")
            user_choice = confirm(
                self.window(),
                "Current protocol file has been deleted.\nProceed without saving?",
                title="Protocol File Not Found",
                cancel=False,
            )
            if user_choice == NO:
                logger.info("Action cancelled due to missing protocol file.")
                return False
        return True

    @attempt_func_execution_with_error_dialog
    def new_protocol(self):
        if not self._confirm_proceed_or_abort():
            return
        self.manager.root = GroupRow(name="Root")
        self.manager.protocol_metadata = {}
        self.manager.selection = []
        self.manager.rows_changed = True
        self.protocol_state_tracker.reset()
        # Legacy protocol_grid parity: a new protocol starts with one
        # default step. Seed before reseeding so it's the clean baseline.
        self.manager.seed_default_step_if_empty()
        self.protocol_state_tracker.reseed_baseline(self.manager)
        self.protocol_history.reset()

    def _seed_default_step_if_empty(self) -> None:
        """When no protocol is loaded, start with one default step (legacy
        protocol_grid parity) and treat it as the clean baseline so it
        isn't flagged as unsaved. No-op if the tree already has rows.
        Used by the full-app dock pane on startup."""
        if self.manager.seed_default_step_if_empty():
            self.protocol_state_tracker.reseed_baseline(self.manager)
            self.protocol_history.reset()

    @attempt_func_execution_with_error_dialog
    def save_protocol_dialog(self):
        known_path = self.protocol_state_tracker.loaded_protocol_path
        if not known_path:
            self.save_as_protocol_dialog()
            return
        if not self._write_protocol_json(known_path):
            return
        self.protocol_state_tracker.set_saved(known_path)
        self.protocol_state_tracker.reseed_baseline(self.manager)

    def autosave_protocol(self):
        """Save to the current protocol file without prompting; raise on
        failure (the AutoSave controller reports it)."""
        path = self.protocol_state_tracker.loaded_protocol_path

        self._dump_protocol_json(path)
        self.protocol_state_tracker.set_saved(path)
        self.protocol_state_tracker.reseed_baseline(self.manager)

    @attempt_func_execution_with_error_dialog
    def save_as_protocol_dialog(self):
        path = self.save_to_dialog(parent=self)
        if path:
            self.protocol_state_tracker.set_saved(path)
            self.protocol_state_tracker.reseed_baseline(self.manager)

    @attempt_func_execution_with_error_dialog
    def load_protocol_dialog(self, columns_factory=None):
        if not self._confirm_proceed_or_abort():
            return
        factory = (
            columns_factory
            if columns_factory is not None
            else (lambda: list(self.manager.columns))
        )
        path = self.load_from_dialog(factory, parent=self.window())
        if path:
            self.protocol_state_tracker.set_loaded(path)
            self.protocol_state_tracker.reseed_baseline(self.manager)
            self.protocol_history.reset()

    @attempt_func_execution_with_error_dialog
    def import_legacy_protocol_dialog(self):
        """Convert a Python 2 MicroDrop protocol into this tree.

        The converted protocol is saved into the protocol repo under the
        legacy device's name, and that device's SVG is copied into the
        device repo when absent, so both are findable through the normal
        Load menus afterwards."""
        if not self._confirm_proceed_or_abort():
            return
        dialog = LegacyImportDialog(
            parent=self,
            initial_root_path=self.preferences.legacy_import_root_path,
            initial_device_svg_path=(self.preferences.legacy_import_device_svg_path),
            initial_protocol_path=self.preferences.legacy_import_protocol_path,
        )
        if dialog.exec() != QDialog.Accepted:
            dialog.deleteLater()
            return
        device_svg_path, protocol_path = dialog.selected_paths()
        # Remember the confirmed selection for the next open -- on accept,
        # not on a successful import, so a conversion that fails still
        # reopens where the user left off.
        self.preferences.legacy_import_root_path = dialog.model.root_path
        self.preferences.legacy_import_device_svg_path = device_svg_path
        self.preferences.legacy_import_protocol_path = protocol_path
        dialog.deleteLater()
        if not device_svg_path or not protocol_path:
            error_dialog(
                parent=self,
                title="Import error",
                message="Select both a device SVG and a protocol file.",
                record=False,  # feedback on the import form, not an event
            )
            return

        try:
            electrode_to_channel = read_device_svg_channel_map(device_svg_path)
        except Exception as e:
            error_dialog(
                parent=self,
                title="Import error",
                message=f"Could not read {device_svg_path}:\n{e}",
            )
            return
        if not electrode_to_channel:
            error_dialog(
                parent=self,
                title="Import error",
                message=f"{device_svg_path} contains no electrodes "
                f"with channel assignments.",
            )
            return

        device_name = legacy_device_display_name(device_svg_path)
        # Prefer the repo copy from here on: the mismatch dialog's YES then
        # loads the same file Device > Load would offer later. Re-derive the
        # name from the result -- a collision rename (e.g. "Name (2).svg")
        # must also rename the protocol folder, which the save/load dialogs
        # later locate by the active SVG's stem.
        device_svg_path = self._import_device_into_repo(device_svg_path, device_name)
        device_name = legacy_device_display_name(device_svg_path)

        self._offer_switch_to_matching_device(device_svg_path, device_name)

        try:
            legacy_protocol = read_legacy_protocol(protocol_path)
        except Exception as e:
            error_dialog(
                parent=self,
                title="Import error",
                message=f"Could not read {protocol_path}:\n{e}",
            )
            return

        converted = convert_legacy_protocol(legacy_protocol, electrode_to_channel)
        columns = list(self.manager.columns)
        payload = build_protocol_payload(converted, columns)

        # The legacy device's own map is authoritative for this protocol,
        # and a device load requested above has not landed yet.
        report = validate_protocol(payload, columns, electrode_to_channel)
        if not report.is_empty:
            if confirm_report(report, parent=self) != YES:
                return
        self.manager.set_state_from_json(
            payload, columns=columns, report_findings=False
        )
        self.protocol_history.reset()

        saved_path = self._save_imported_protocol(protocol_path, device_name)
        if saved_path:
            self.protocol_state_tracker.set_loaded(saved_path)
            self.protocol_state_tracker.reseed_baseline(self.manager)
            saved_note = f"Saved to: {saved_path}"
        else:
            # Fall back to the unsaved state, clearing the tracker so a
            # plain Save cannot overwrite whatever file was open before
            # the import.
            self.protocol_state_tracker.reset()
            saved_note = (
                "Could not save into the protocol repo -- "
                "use Save As to keep this protocol."
            )

        information_dialog(
            parent=self,
            title="Legacy protocol imported",
            cancel=False,
            message=f"Imported {len(converted.step_values)} steps.",
            detail=f"{saved_note}\n\n{converted.report.render()}",
        )

    def _import_device_into_repo(self, device_svg_path: str, device_name: str) -> str:
        """Copy the legacy device SVG into the device repo as
        ``<device_name>.svg`` so Device > Load can find it later.

        Returns the repo copy's path when one exists or was created, else
        the original path. When the repo already holds a *different*
        device under the same name, the user chooses between saving under
        a numbered rename and not saving this device at all -- two
        genuinely different physical devices can share a Device Folder
        name, and clobbering the repo copy would corrupt the other one.
        Best-effort otherwise: no Redis (headless) or no published repo
        dir leaves the original path in use rather than failing the
        import."""
        try:
            repo_dir = app_globals.get(DEVICE_REPO_DIR_KEY)
        except Exception as e:
            logger.debug(f"device repo dir unavailable: {e}")
            return device_svg_path
        if not repo_dir:
            return device_svg_path
        source = Path(device_svg_path)
        destination = Path(repo_dir) / f"{device_name}.svg"
        try:
            if destination.exists():
                if filecmp.cmp(destination, source, shallow=False):
                    return str(destination)
                destination = self._choose_device_collision_rename(source, destination)
                if destination is None:
                    return device_svg_path
            destination.parent.mkdir(parents=True, exist_ok=True)
            safe_copy_file(source, destination)
            logger.info(f"imported legacy device into repo: {destination}")
            return str(destination)
        except Exception as e:
            logger.warning(f"could not import device into repo: {e}", exc_info=True)
            return device_svg_path

    @staticmethod
    def _choose_device_collision_rename(source: Path, destination: Path):
        """Ask how to handle a repo entry of the same name but different
        content. Returns the numbered rename to save under, or None to
        skip saving this device (Cancel and closing the dialog also
        skip)."""
        renamed = next_free_numbered_path(destination)

        save_choice = "Save Copy"
        skip_choice = "Don't Save"

        choice = choose(
            parent=None,
            title="Device Name Conflict",
            message=(
                f"A different device named <b>{destination.name}</b> already "
                f"exists in the device repository.<br><br>"
                f"Overwriting it could break existing protocols. To safely "
                f"save your "
                f"<a href='{source.as_uri()}' style='color: #0078d7;'>"
                f"{source}</a>, we can save a renamed copy "
                f"<b>{renamed.name}</b>."
            ),
            choices=(save_choice, skip_choice),
        )

        return renamed if choice == save_choice else None

    def _save_imported_protocol(self, legacy_protocol_path: str, device_name: str):
        """Write the just-imported tree to
        ``PROTOCOL_REPO_DIR/<device_name>/<legacy name>.json``.

        Existing files are never overwritten -- a numeric suffix is added
        instead, since re-importing must not clobber an earlier import the
        user may have edited. Returns the saved path, or None when the
        repo dir is unavailable or the write fails (the caller falls back
        to the unsaved state)."""
        try:
            target_dir = Path(self.preferences.PROTOCOL_REPO_DIR) / device_name
            target_dir.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            logger.warning(f"protocol repo dir unavailable: {e}")
            return None
        stem = Path(legacy_protocol_path).stem or "Imported protocol"
        path = next_free_numbered_path(target_dir / f"{stem}.json")
        if not self._write_protocol_json(str(path), parent=self):
            return None
        return str(path)

    def _offer_switch_to_matching_device(
        self, device_svg_path: str, device_name: str
    ) -> None:
        """Offer to load the imported protocol's device when the Device
        viewer currently shows a different one (or none).

        A legacy protocol stores electrode ids that only mean anything on
        the device it was authored for, so a mismatch actuates the wrong
        physical electrodes. Compares against the active SVG path the
        device viewer publishes to app_globals -- durable state, unlike
        the geometry-sync electrode map, which stays empty until a
        geometry message happens to arrive after this pane attaches (the
        reason an earlier map-based check could skip this prompt
        entirely). YES loads the matched device over pub/sub; NO keeps
        the current one."""
        try:
            active_svg = str(
                app_globals.get(DEVICE_SVG_PATH_KEY, NO_DEVICE_SVG_SENTINEL)
            )
        except Exception as e:
            logger.debug(f"active device svg unavailable: {e}")
            return
        device_loaded = active_svg not in ("", "None", NO_DEVICE_SVG_SENTINEL)
        new_device_html = (
            f"<a href='{Path(device_svg_path).as_uri()}' "
            f"style='color: #0078d7;'>{device_name}</a>"
        )
        if device_loaded:
            try:
                if filecmp.cmp(active_svg, device_svg_path, shallow=False):
                    return
            except OSError as e:
                logger.debug(f"could not compare device SVGs: {e}")

            active_svg = Path(active_svg)

            question = (
                f"This protocol was authored for device {new_device_html}, "
                f"but the loaded device is "
                f"<a href='{active_svg.as_uri()}' style='color: #0078d7;'>"
                f"{active_svg.stem}</a> <br><br>"
                f"Switch to {new_device_html}? Choosing No keeps the loaded "
                f"device, whose channel wiring may not match this "
                f"protocol's electrodes."
            )
        else:
            question = (
                f"This protocol was authored for device {new_device_html}, "
                f"and no device is currently loaded.<br><br>"
                f"Load {new_device_html} into the Device viewer?"
            )
        if (
            confirm(
                parent=None, message=question, title="Device mismatch", cancel=False
            )
            == YES
        ):
            publish_message(
                topic=DEVICE_VIEWER_LOAD_SVG_REQUEST, message=device_svg_path
            )

    # --- experiment-bar handlers ------------------------------------
    # No error dialog wrapper: stop_logging must see a failure, to write the
    # run at once.
    def _schedule_flush_with_progress(self, run):
        """Custom flush scheduler: pop the "Generating Run Report..." dialog
        immediately, then sit through the settling delay (so late messages
        are captured) before running the StoppedRun's ``flush()`` in
        a background QThread. Legacy parity with protocol_grid's
        ``@with_loading_screen("Generating Run Report...")``.

        Showing the dialog *before* the settling timer (not after) is the
        UX point: ``stop_logging`` is called the moment the user dismisses
        the new-experiment / summary confirm, so any latency between that
        click and the dialog reads as the GUI freezing. With this order
        the user sees feedback instantly, the settling delay (and the
        plotly chart build) happens under the dialog, and the worker
        thread keeps the GUI responsive while charts render.

        When the run skipped the report (force-stop -> NO), the flush is
        just a quick data-file write — no dialog, no worker thread, fast
        path mirrors the original ``QTimer.singleShot`` scheduler.
        """
        settling_ms = int(run.settling_time_s * 1000)

        if not run.generate_report:
            QTimer.singleShot(settling_ms, run.flush)
            return

        progress = QProgressDialog("Generating Run Report...", None, 0, 0, self)
        progress.setWindowTitle("Please Wait")
        progress.setWindowModality(Qt.WindowModal)
        progress.setCancelButton(None)
        progress.show()
        QApplication.processEvents()

        def _start_worker():
            worker_holder = {}

            class _FlushWorker(QThread):
                def run(self_inner):
                    try:
                        run.flush()
                    except Exception as e:
                        logger.warning(f"deferred flush failed: {e}")

            worker = _FlushWorker(self)
            worker_holder["w"] = worker  # keep reference alive
            loop = QEventLoop()
            worker.finished.connect(loop.quit)
            worker.finished.connect(progress.close)
            worker.start()
            loop.exec()

        try:
            QTimer.singleShot(settling_ms, _start_worker)
        except Exception:
            # Nothing else would close it, and it blocks the window.
            progress.close()
            raise

    @attempt_func_execution_with_error_dialog
    def _on_logging_complete(self, report_path):
        """Controller completion callback (runs on the GUI thread via the
        QTimer-scheduled flush). Shows the report-link success dialog when a
        report was generated; silent when it was skipped (a requested report
        that fails is reported separately via _on_report_failed)."""
        if report_path is None:
            return
        try:
            file_url = QUrl.fromLocalFile(str(report_path)).toString(QUrl.FullyEncoded)
            success(
                parent=None,
                message=(
                    f"Report file saved to:<br>"
                    f"<a href='{file_url}'>{Path(report_path).name}</a>"
                ),
                title="Run Summary Generated",
            )
        except Exception as e:
            logger.warning(f"run-summary success dialog failed: {e}")

    @attempt_func_execution_with_error_dialog
    def _on_report_failed(self, message, data_saved):
        """Surface a run whose data files, or requested summary, could not be
        written, so the user isn't left with the same silence as an
        intentional skip."""
        if data_saved:
            title = "Run Summary Failed"
            text = (
                "The run summary could not be generated.<br><br>"
                "The run's data files were still saved to the experiment "
                "directory."
            )
        else:
            title = "Run Data Not Saved"
            text = (
                "The run's data files could not be saved to the experiment "
                "directory, so <b>this run's data is missing or incomplete</b>."
                "<br><br>No run summary was generated. Check that the disk is "
                "not full and the folder can be written to before the next run."
            )

        error_dialog(
            parent=None,
            message=text,
            title=title,
            detail=message,
            source=PKG,
        )

    @attempt_func_execution_with_error_dialog
    def _on_new_experiment(self):
        if self.experiment_manager is None or self.application is None:
            logger.info("New Experiment requested (stub: no services injected)")
            return
        new_dir = self.experiment_manager.initialize_new_experiment()
        if new_dir is None:
            logger.warning("initialize_new_experiment returned None; label unchanged")
            return
        # The setter fires application.experiment_changed; the
        # _on_experiment_changed observer updates the label.
        self.application.current_experiment_directory = new_dir
        logger.info(f"Started new experiment: {new_dir.stem}")

    @attempt_func_execution_with_error_dialog
    def _on_new_note(self):
        if self.sticky_manager is None or self.experiment_manager is None:
            logger.info("New Note requested (stub: no services injected)")
            return
        base_dir = self.experiment_manager.get_experiment_directory()
        experiment_name = base_dir.stem
        self.sticky_manager.request_new_note(base_dir, experiment_name)

    @attempt_func_execution_with_error_dialog
    def _on_experiment_label_clicked(self):
        if self.experiment_manager is None:
            logger.info("Experiment label clicked (stub: no service injected)")
            return
        self.experiment_manager.open_experiment_directory()

    @attempt_func_execution_with_error_dialog
    def _on_experiment_changed(self):
        if self.experiment_label is None:
            return
        try:
            cur = self.application.current_experiment_directory
        except Exception as e:
            logger.warning(f"experiment_changed: failed to read dir: {e}")
            return
        if cur is None:
            return
        self.experiment_label.update_experiment_id(cur.stem)

    # --- quick-actions helpers --------------------------------------
    @attempt_func_execution_with_error_dialog
    def _insert_position_after_selection(self):
        """Return ``(parent_path, index)`` for "insert after current
        selection". Rules:

        * No selection  -> ``((), None)``  (append at root).
        * Single GroupRow selected  -> ``(group_path, None)``  (append
          INSIDE the group as its last child).
        * Single step (or last of multi-selection)  -> ``(parent_path,
          step_index + 1)``  (insert immediately after).
        """
        sel = list(self.manager.selection or [])
        if not sel:
            return ((), None)
        last = tuple(sel[-1])
        # Single-group selection -> append inside the group.
        if len(sel) == 1:
            try:
                row = self.manager.get_row(last)
            except (IndexError, AttributeError):
                row = None
            if isinstance(row, GroupRow):
                return (last, None)
        # Step (or fallback for multi-selection): insert after at parent.
        return (last[:-1], last[-1] + 1)

    @attempt_func_execution_with_error_dialog
    def add_step_after_selection(self):
        parent_path, index = self._insert_position_after_selection()
        self.manager.add_step(parent_path=parent_path, index=index)

    @attempt_func_execution_with_error_dialog
    def add_group_after_selection(self):
        parent_path, index = self._insert_position_after_selection()
        self.manager.add_group(parent_path=parent_path, index=index)

    @attempt_func_execution_with_error_dialog
    def fill_pattern(self):
        self.widget.fill_pattern()

    @attempt_func_execution_with_error_dialog
    def delete_selected_rows(self):
        sel = list(self.manager.selection or [])
        if not sel:
            return
        self.manager.remove(sel)

    @attempt_func_execution_with_error_dialog
    def delete_last_step(self):
        """Delete the last meaningful element at the end of the protocol.

        Walks down the rightmost path through groups:
          * Empty trailing group  -> delete the group.
          * Non-empty group       -> descend, then re-check.
          * Step                  -> delete the step.

        No-op when the tree is empty. The primary case (the user's
        common click) is "delete the deepest-rightmost step"; the
        empty-trailing-group case keeps the action from silently
        no-op'ing when the user has lingering empty groups."""
        parent = self.manager.root
        if not parent.children:
            return
        while True:
            last = parent.children[-1]
            if isinstance(last, GroupRow):
                if not last.children:
                    self.manager.remove([tuple(last.path)])
                    return
                parent = last
                continue
            self.manager.remove([tuple(last.path)])
            return

    @attempt_func_execution_with_error_dialog
    def import_into_selected_group(self):
        """Open a file picker, load the JSON protocol, and merge every
        top-level row from the loaded protocol under the selected group.

        No-op when the selection isn't exactly one row OR the selected
        row isn't a GroupRow.
        """
        sel = list(self.manager.selection or [])
        if len(sel) != 1:
            return
        target_path = tuple(sel[0])
        try:
            target = self.manager.get_row(target_path)
        except (IndexError, AttributeError):
            return
        if not isinstance(target, GroupRow):
            return
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Protocol",
            self._default_protocol_dir(),
            PROTOCOL_FILE_DIALOG_FILTER,
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)

            fields = data.get("fields") if isinstance(data, dict) else None

            has_fixed_fields = isinstance(fields, list) and all(
                name in fields for name in _RESERVED_ROW_METADATA_FIELDS
            )

            if not has_fixed_fields:
                raise ValueError("Not a MicroDrop protocol file.")
        except (OSError, ValueError) as e:
            logger.warning(f"import_into_selected_group: read failed: {e}")
            error_dialog(parent=self, title="Import error", message=str(e))

            return

        # Look up positions by name so we stay correct if the
        # persistence schema reorders or adds fixed metadata.
        depth_idx = fields.index("depth")
        uuid_idx = fields.index("uuid")
        type_idx = fields.index("type")
        name_idx = fields.index("name")
        # (index, col_id) pairs for the column-value positions:
        # everything except the reserved row-metadata fields.
        col_field_positions = [
            (i, fid)
            for i, fid in enumerate(fields)
            if fid not in _RESERVED_ROW_METADATA_FIELDS
        ]
        # Build once — same across all rows; keyed by col_id for O(1)
        # lookup inside the loop.
        live_by_col_id = {c.model.col_id: c for c in self.manager.columns}

        for row in data.get("rows") or []:
            # Top-level only — nested rows are not recursively
            # imported (deep-import out of scope; legacy parity).
            if int(row[depth_idx]) != 0:
                continue
            if row[type_idx] == "group":
                self.manager.add_group(parent_path=target_path, name=row[name_idx])
            else:
                # Resolve each saved column id against the LIVE column
                # set. Skip:
                #   * column ids unknown to this tree (different plugin
                #     set) — would otherwise set orphan attributes.
                #   * None saved values — strict-typed traits (Float,
                #     Int, ...) reject None; skipping lets the trait's
                #     default apply.
                # Use the live column's model.deserialize so custom
                # serializations round-trip correctly (matches
                # services/persistence.deserialize_tree).
                values = {}
                for i, fid in col_field_positions:
                    live = live_by_col_id.get(fid)
                    if live is None:
                        continue
                    raw = row[i]
                    if raw is None:
                        continue
                    values[fid] = live.model.deserialize(raw)
                # Name was filtered from col_field_positions by the
                # persistence dedup — inject it explicitly from the
                # fixed metadata position.
                values["name"] = row[name_idx]
                values["repeat_duration_controls"] = repeat_duration_controls_in(
                    data, row[uuid_idx]
                )
                self.manager.add_step(
                    parent_path=target_path,
                    values=values,
                )
