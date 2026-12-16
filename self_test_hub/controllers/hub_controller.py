# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A hub panel's controller: buttons to the provider's request topics, the
history actions, and the preflight polling while the
pre-flight check shows. The replies come back through the plugin's message
handler into the same model.

A plugin keeps ONE controller for its lifetime and reopens the panel
through it, so the model's buttons have exactly one set of observers: a
controller per open would outlive its closed panel (the UIInfo cycle) and
fire every button twice after a reopen."""

# Standard library imports.
import time
from pathlib import Path

# Enthought library imports.
from envisage.api import IApplication
from pyface.api import GUI, YES
from pyface.qt import QtCore, QtGui, QtWidgets
from pyface.timer.api import CallbackTimer
from traits.api import Float, Instance, Union, observe
from traitsui.api import Controller, View

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import confirm, error

# Microdrop style imports.
from microdrop_style.colors import ACCENT_COLOR, SECONDARY_COLOR

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message
from microdrop_utils.environment_update_dialog import (
    offer_environment_update,
    report_package_still_missing,
)
from microdrop_utils.window_placement import fit_window_on_screen

# Local imports.
from ..consts import (
    HISTORY_REPORT_STEM,
    HISTORY_TRASH_FEATURE,
    HISTORY_TRASH_PACKAGE,
)
from ..models.run_history import is_run_folder, trash_run

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Board-state refresh period (s) while the pre-flight check shows; a read
#: goes out only once the previous one was answered, or after
#: PREFLIGHT_REPLY_TIMEOUT_S without a reply.
PREFLIGHT_POLL_S = 2.0
PREFLIGHT_REPLY_TIMEOUT_S = 5.0

#: Delay (s) of the state read after abandoning an unacknowledged run.
ABANDON_RESYNC_DELAY_S = 1.5

#: The largest part of the screen's width and height a first opening takes.
PANEL_MAX_SCREEN_FRACTION = 0.85

#: The least height or width (px) a divider leaves a pane.
PANE_MIN_EXTENT_PX = 72

#: Divider thickness (px). TraitsUI restores it with a saved position, so a
#: new value needs new split ids.
SPLITTER_HANDLE_WIDTH_PX = 6
SPLITTER_STYLE = f"""
QSplitter::handle {{ background-color: {SECONDARY_COLOR}; }}
QSplitter::handle:hover {{ background-color: {ACCENT_COLOR}; }}
"""


class BaseSelfTestHubController(Controller):
    """Buttons -> request topics, for a BaseSelfTestHubModel. Opening the
    panel asks the backend for its state, so a reopened panel resyncs to a
    run in progress."""

    #: The hub panel ``open_panel`` shows; a device supplies it. The shared
    #: default view stands in while it is None.
    panel_view = Instance(View)

    #: Provides installed plugin information if the environment needs send2trash.
    application = Instance(IApplication)

    #: Polls the board state while the pre-flight check shows.
    preflight_timer = Instance(CallbackTimer)

    #: When the unanswered preflight read went out (time.monotonic());
    #: None once it was answered.
    preflight_read_sent_at = Union(None, Float)

    # ------------------------------------------------------------------ #
    # Panel                                                                #
    # ------------------------------------------------------------------ #

    def is_panel_open(self):
        return (
            self.info is not None
            and self.info.ui is not None
            and self.info.ui.control is not None
        )

    def open_panel(self, parent=None):
        """Open the hub panel, non-modal, or bring the open one to the
        front."""

        if self.is_panel_open():
            # TraitsUI's UI has no raise / activate call, nor has pyface for a
            # TraitsUI window: the Qt widget is the only handle.
            self.info.ui.control.raise_()
            self.info.ui.control.activateWindow()

            return

        view = self.panel_view

        if view is None:
            # Imported here: only an opened panel needs the view's editors.
            from ..views.hub_view import build_self_tests_view

            logger.warning(
                f"{type(self).__name__} has no panel_view; opening the shared view"
            )
            view = build_self_tests_view()

        self.edit_traits(view=view, parent=parent)

    def close_panel(self):
        if self.is_panel_open():
            self.info.ui.dispose()

    def position(self, info):
        """Open the panel at its view's size, less on a small display."""
        super().position(info)
        fit_window_on_screen(info.ui.control, max_fraction=PANEL_MAX_SCREEN_FRACTION)

        # TraitsUI restores a remembered geometry after this last hook, exactly
        # as it was saved, though the display may have changed since.
        GUI.invoke_later(self._keep_panel_on_screen, info.ui)

    def _keep_panel_on_screen(self, ui):
        if ui.control is not None:
            fit_window_on_screen(ui.control, keep_position=True)

    def init(self, info):
        self._configure_splitters(info)
        self._tighten_sections(info)
        self.model.history.refresh()
        self._read_preflight()
        self._poll_while_preflight_pending()

        return True

    def _configure_splitters(self, info):
        """Enable live resizing and leave room to move each hub divider."""
        from ..views.hub_view import SPLIT_IDS, TESTS_CONTROLS_SPLIT_ID

        for split_id in SPLIT_IDS:
            editor = getattr(info, split_id, None)

            if editor is None:
                continue

            splitter = editor.splitter
            splitter.setOpaqueResize(True)
            splitter.setChildrenCollapsible(False)
            splitter.setHandleWidth(SPLITTER_HANDLE_WIDTH_PX)
            splitter.setStyleSheet(SPLITTER_STYLE)
            horizontal = splitter.orientation() == QtCore.Qt.Orientation.Horizontal

            for index in range(splitter.count()):
                pane = splitter.widget(index)

                if horizontal:
                    pane.setMinimumWidth(PANE_MIN_EXTENT_PX)
                else:
                    pane.setMinimumHeight(PANE_MIN_EXTENT_PX)

            if split_id == TESTS_CONTROLS_SPLIT_ID:
                splitter.setStretchFactor(0, 1)
                splitter.setStretchFactor(1, 0)

    def _tighten_sections(self, info):
        """Align the pane contents and wrap the static Instructions label."""
        from ..views.hub_view import (
            RESULTS_SPLIT_ID,
            SECTION_ID_SUFFIX,
            TESTS_CONTROLS_SPLIT_ID,
        )

        results_split = getattr(info, RESULTS_SPLIT_ID, None)
        split = getattr(info, TESTS_CONTROLS_SPLIT_ID, None)

        if results_split is not None:
            panel = results_split.splitter.parentWidget().layout()
            inset = panel.spacing()
            panel.setContentsMargins(inset, inset, inset, inset)
            info.showing_run.control.setIndent(inset)

        if split is not None:
            controls = split.splitter.widget(1).widget().layout()
            margins = controls.contentsMargins()
            margins.setLeft(0)
            controls.setContentsMargins(margins)

            glyphs = info.select_all_button.control.parentWidget().layout()
            glyphs.setContentsMargins(0, 0, 0, 0)

        for name, editor in info.trait_get().items():
            if not name.endswith(SECTION_ID_SUFFIX):
                continue

            layout = editor.control.layout()

            # A device's own view may give such an id to a bare widget.
            if layout is None:
                continue

            margins = layout.contentsMargins()
            margins.setLeft(0)
            margins.setTop(0)
            layout.setContentsMargins(margins)

            if name == f"show_instructions{SECTION_ID_SUFFIX}":
                instructions = editor.control.findChild(QtWidgets.QLabel)

                if instructions is not None:
                    instructions.setWordWrap(True)
                    # The default left alignment constrains the label to its size hint.
                    layout.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)

    def closed(self, info, is_ok):
        self._stop_polling()

    # ------------------------------------------------------------------ #
    # Run                                                                  #
    # ------------------------------------------------------------------ #

    def request_run(self, tests, run_all=False):
        """Begin the pre-flight of ``tests``, once the device's own confirm
        allows it. Refused while a run or a pre-flight is in progress: not
        every caller is a button the panel disables."""

        if not self.model.idle:
            logger.info(
                f"Self-test request refused, the hub is busy: {', '.join(tests)}"
            )

            return

        if self._confirm_run(tests):
            self.model.request_preflight(tests, run_all=run_all)

    def _confirm_run(self, tests):
        """Whether a run of ``tests`` may go to its pre-flight. A device
        that asks the operator first says in the model's summary why a
        refused run did not start."""
        return True

    @observe("model:run_selected_button")
    def _run_selected(self, event):
        self.request_run(self.model.selected_test_names())

    @observe("model:run_all_button")
    def _run_all(self, event):
        self.request_run(self.model.all_test_names(), run_all=True)

    @observe("model:abort_button")
    def _abort(self, event):
        # An empty run_id stops whatever runs: the board's run is what the
        # operator sees, whichever run_id it carries.
        self.model.provider.abort_publisher.publish({"run_id": ""})

        if self.model.mark_aborting():
            CallbackTimer.single_shot(
                interval=ABANDON_RESYNC_DELAY_S, callback=self._read_preflight
            )

    # ------------------------------------------------------------------ #
    # Pre-flight                                                           #
    # ------------------------------------------------------------------ #

    @observe("model:preflight_pending")
    def _on_preflight_pending_changed(self, event):
        self._poll_while_preflight_pending()

    @observe("model:preflight:replied")
    def _on_preflight_replied(self, event):
        self.preflight_read_sent_at = None

    @observe("model:preflight:refresh_button")
    def _refresh(self, event):
        self._read_preflight()

    @observe("model:preflight:start_button")
    def _start(self, event):
        if not self.model.preflight.can_start:
            return

        request = self.model.start_run()

        if request is not None:
            self.model.provider.run_publisher.publish(request)

    @observe("model:preflight:cancel_button")
    def _cancel(self, event):
        self.model.cancel_preflight()

    # ------------------------------------------------------------------ #
    # History                                                              #
    # ------------------------------------------------------------------ #

    @observe("model:history:report_button")
    def _open_history_report(self, event):
        history = self.model.history

        if not self.model.idle or not history.has_single_selection:
            return

        folder = history.selected[0].folder
        outputs = self.model.shown_outputs
        formats = self.model.provider.report_formats

        try:
            if not is_run_folder(history.root(), folder):
                raise ValueError(f"Invalid self-test run folder: {folder}")

            if not outputs.results or not formats:
                raise ValueError("No report is available for the selected run")

            suffix = Path(formats[0][1]).suffix
            path = folder / f"{HISTORY_REPORT_STEM}{suffix}"

            if path.is_symlink():
                raise ValueError(f"Invalid self-test report path: {path}")

            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)

            try:
                target = outputs.save_report(path)

            finally:
                QtWidgets.QApplication.restoreOverrideCursor()

            if target is None:
                raise OSError(outputs.report_status)

            if not QtGui.QDesktopServices.openUrl(
                QtCore.QUrl.fromLocalFile(str(target))
            ):
                raise OSError(f"Could not open {target}")

        except (OSError, ValueError, RuntimeError) as exc:
            logger.error(f"Could not open the self-test report for {folder}: {exc}")
            error(self._parent_control(), str(exc), title="Self-test report")

    @observe("model:history:open_button")
    def _open_history_folder(self, event):
        if not self.model.idle:
            return

        try:
            root = self.model.history.root()
            root.mkdir(parents=True, exist_ok=True)

            if not QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(root))):
                raise OSError(f"Could not open {root}")

        except OSError as exc:
            logger.error(f"Could not open the self-test history folder: {exc}")
            error(self._parent_control(), str(exc), title="Self-test history")

    @observe("model:history:delete_button")
    def _delete_history(self, event):
        history = self.model.history
        folders = [row.folder for row in history.selected]

        if not self.model.idle or not folders:
            return

        count = len(folders)
        noun = "run" if count == 1 else "runs"

        if (
            confirm(
                self._parent_control(),
                f"Move {count} self-test {noun} to the trash?",
                title=HISTORY_TRASH_FEATURE,
            )
            == YES
            and self.model.idle
        ):
            self._trash_history(folders)

    def _trash_history(self, folders, retry=True):
        try:
            from send2trash import send2trash

        except ImportError:
            if not retry:
                report_package_still_missing(HISTORY_TRASH_PACKAGE)

            elif (
                offer_environment_update(
                    HISTORY_TRASH_FEATURE,
                    HISTORY_TRASH_PACKAGE,
                    application=self.application,
                )
                and self.model.idle
            ):
                self._trash_history(folders, retry=False)

            return

        history = self.model.history
        failures = []

        for folder in folders:
            try:
                trash_run(history.root(), folder, send2trash)

            except (OSError, ValueError, RuntimeError) as exc:
                logger.error(f"Could not trash self-test folder {folder}: {exc}")
                failures.append(f"{folder.name} — {exc}")

        history.refresh()

        if failures:
            error(
                self._parent_control(),
                f"Could not delete {len(failures)} of {len(folders)} selected runs.",
                detail="\n".join(failures),
                title=HISTORY_TRASH_FEATURE,
            )

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _read_preflight(self):
        self.preflight_read_sent_at = time.monotonic()
        publish_message(topic=self.model.provider.preflight_read_topic, message="")

    def _poll_preflight(self):
        """One poll tick: read again unless the last read is unanswered
        (and not yet timed out), or the board is disconnected."""

        if not self.is_panel_open() or not self.model.preflight_pending:
            self._stop_polling()

            return

        sent_at = self.preflight_read_sent_at
        waiting = (
            sent_at is not None
            and time.monotonic() - sent_at < PREFLIGHT_REPLY_TIMEOUT_S
        )

        if not waiting and self.model.preflight.board_connected:
            self._read_preflight()

    def _poll_while_preflight_pending(self):
        if not self.is_panel_open() or not self.model.preflight_pending:
            self._stop_polling()

            return

        if self.preflight_timer is None:
            self.preflight_timer = CallbackTimer(
                interval=PREFLIGHT_POLL_S, callback=self._poll_preflight
            )
            self.preflight_timer.start()

    def _stop_polling(self):
        if self.preflight_timer is not None:
            self.preflight_timer.stop()
            self.preflight_timer = None

    def _parent_control(self):
        return self.info.ui.control if self.info is not None and self.info.ui else None
