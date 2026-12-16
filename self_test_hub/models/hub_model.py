# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A self-test hub's state: the test table and its parameters, the run being
tracked and its outputs. Plugin-lifetime, so a reopened panel shows it all."""

# Standard library imports.
import uuid

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Enum,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Str,
    observe,
)

# Local imports.
from ..consts import (
    OUTCOME_NOT_RUN,
    OUTCOME_QUEUED,
    OUTCOME_RUNNING,
    OUTPUT_VIEW_BOTH,
    OUTPUT_VIEW_PLOTS,
    OUTPUT_VIEW_REPORT,
    BaseSelfTestFinished,
)
from ..interfaces.i_self_test_provider import ISelfTestProvider
from .history_model import SelfTestHistory
from .preflight_model import BasePreflightModel
from .run_history import comparison_markdown, load_run, run_date
from .run_outputs import BaseSelfTestRunOutputs
from .self_test_parameters import BaseSelfTestParameters
from .self_test_row import BaseSelfTestRow

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class BaseSelfTestHubModel(HasTraits):
    """Qt-free hub state, mutated on the GUI thread only. Messages of any
    run but the tracked ``run_id`` are ignored.

    A device supplies its provider and, where it has more to show, its own
    preflight, parameters and outputs. It keeps the state it adds current in
    ``_take_device_state`` and ``_reset_for_run``."""

    #: The device's tests, figures, reports and request topics.
    provider = Instance(ISelfTestProvider)

    #: One row per test, in the provider's order.
    rows = List(Instance(BaseSelfTestRow))

    #: The test parameters of the next run.
    parameters = Instance(BaseSelfTestParameters, ())

    select_all_button = Button("Select all")
    deselect_all_button = Button("Deselect all")
    run_selected_button = Button("Run selected")
    run_all_button = Button("Run all")
    abort_button = Button("Abort self-test")

    #: Tests waiting on the pre-flight check; empty when none is pending.
    pending_tests = List(Str)

    #: The pending tests came from Run all.
    pending_run_all = Bool(False)

    #: The pre-run checklist of the pending tests.
    preflight = Instance(BasePreflightModel, ())

    #: The tracked run. Kept after the run ends, so its late messages still
    #: apply; replaced by the next run.
    run_id = Str()

    #: The tracked run is in progress.
    running = Bool(False)

    #: The backend has acknowledged the tracked run (a message of it came,
    #: or a preflight reply named it). Until then an idle preflight reply
    #: may predate the run request.
    run_acknowledged = Bool(False)

    #: An abort of the tracked run was requested.
    aborting = Bool(False)

    #: Run progress, percent over the whole run.
    progress = Int(0)

    #: The running test and step, or the between-test step being done.
    step_text = Str()

    #: The outcome line of the last run, refusal or request.
    summary = Str()

    #: The summary while an acknowledged run is stopping.
    stopping_text = Str("Stopping: the current step finishes first")

    #: What the restore did, when the finished message does not say.
    default_restore_note = Str("device restored")

    #: The results, report and figures of the tracked run.
    outputs = Instance(BaseSelfTestRunOutputs)

    #: Expose status changes to the hub view's visibility conditions.
    has_report_status = Property(Bool, observe="outputs.report_status")

    #: The output view shown; a run brings the Report into view.
    output_view = Enum(
        OUTPUT_VIEW_BOTH, (OUTPUT_VIEW_REPORT, OUTPUT_VIEW_PLOTS, OUTPUT_VIEW_BOTH)
    )

    #: View state: the Instructions section is unfolded.
    show_instructions = Bool(False)

    #: View state: the Parameters section is unfolded.
    show_parameters = Bool(False)

    #: View state: the Run section is unfolded; a run unfolds it, so Abort
    #: is in reach.
    show_run_controls = Bool(True)

    #: View state: the device's setup section is unfolded.
    show_setup = Bool(True)

    #: View state: the device's footer section is unfolded.
    show_footer = Bool(True)

    #: View state: the results options are unfolded.
    show_results_options = Bool(True)

    #: No run and no pre-flight in progress: the table and buttons are live.
    idle = Property(Bool, observe="running, pending_tests.items")

    #: The pre-flight check is showing.
    preflight_pending = Property(Bool, observe="pending_tests.items")

    #: Saved run folders and their selection, independent of device state.
    history = Instance(SelfTestHistory)

    #: Report and plots currently shown, live when there is no history selection.
    shown_outputs = Instance(BaseSelfTestRunOutputs)

    showing_run = Str()
    showing_comparison = Bool()
    show_history = Bool(False)

    def traits_init(self):
        """Refuse a device that supplies no provider."""
        super().traits_init()

        if self.provider is None:
            raise ValueError(f"{type(self).__name__} must set provider")

    # ------------------------------------------------------------------ #
    # Defaults and properties                                              #
    # ------------------------------------------------------------------ #

    def _rows_default(self):
        return self.provider.make_rows()

    def _outputs_default(self):
        return BaseSelfTestRunOutputs(provider=self.provider)

    def _history_default(self):
        return SelfTestHistory(device_folder=self.provider.history_device_folder)

    def _shown_outputs_default(self):
        return self.outputs

    @observe("history:selected.items")
    def _show_selected_runs(self, event):
        if not self.idle:
            return

        self._reset_shown_outputs()
        selected = self.history.selected

        if not selected:
            return

        try:
            runs = [load_run(row.folder) for row in selected]
            preview = type(self.outputs)(provider=self.provider)

            if len(runs) == 1:
                run = runs[0]
                partial = " (partial)" if run.partial else ""

                if run.run_id == self.run_id:
                    # The live outputs: a later calibration save updates them.
                    preview = self.outputs

                else:
                    preview.load_results(run.results)
                    preview.restore_archive_state(run.device_state)

                self.showing_run = f"Showing the run of {run_date(run)}{partial}"

            else:
                titles = {row.name: row.title for row in self.rows}
                preview.report_markdown = comparison_markdown(runs, titles)
                self.showing_run = f"Comparing {len(runs)} runs"
                self.showing_comparison = True

            self.shown_outputs = preview

        except Exception as exc:
            logger.warning(f"Could not open self-test history selection: {exc}")
            self.shown_outputs = type(self.outputs)(provider=self.provider)
            self.showing_run = f"Could not open the selected run: {exc}"

    @observe("outputs:amended")
    def _archive_amended_outputs(self, event):
        if not self.running:
            self.history.amend(self.outputs)

    def _reset_shown_outputs(self):
        self.shown_outputs = self.outputs
        self.showing_run = ""
        self.showing_comparison = False

    def _show_live_run(self):
        self.history.selected = []
        self._reset_shown_outputs()

    @observe("running")
    def _unfold_run_controls(self, event):
        if event.new:
            self.show_run_controls = True

    def _get_idle(self):
        return not self.running and not self.pending_tests

    def _get_preflight_pending(self):
        return bool(self.pending_tests)

    def _get_has_report_status(self):
        return bool(self.outputs.report_status)

    # ------------------------------------------------------------------ #
    # Requests                                                             #
    # ------------------------------------------------------------------ #

    def show_report(self):
        """Bring the report into view; Both already shows it."""

        if self.output_view == OUTPUT_VIEW_PLOTS:
            self.output_view = OUTPUT_VIEW_REPORT

    @observe("select_all_button")
    def _select_all(self, event):
        self._set_all_selected(True)

    @observe("deselect_all_button")
    def _deselect_all(self, event):
        self._set_all_selected(False)

    def _set_all_selected(self, selected):
        for row in self.rows:
            row.selected = selected

    def selected_test_names(self):
        return [row.name for row in self.rows if row.selected]

    def all_test_names(self):
        return [row.name for row in self.rows]

    def request_preflight(self, tests, run_all=False):
        """Hold ``tests`` behind the pre-flight check; ``run_all`` marks a
        Run all."""

        if not tests:
            self.summary = "Self-test: select at least one test"

            return

        self.pending_tests = tests
        self.pending_run_all = run_all
        self.preflight.reset_for_run([self._row(name) for name in tests], run_all)
        self.summary = "Pre-flight: check the board, then Start."

    def cancel_preflight(self):
        self.pending_tests = []
        self.summary = "Self-test not started (pre-flight cancelled)"

    def start_run(self):
        """Start tracking a run of the pending tests under a new run_id and
        return the fields of the device's run request; None when no tests
        are pending (a repeated Start must never replace the tracked run)."""
        tests = list(self.pending_tests)

        if not tests:
            return None

        request = {
            "run_id": uuid.uuid4().hex,
            "tests": tests,
            "test_kwargs": self.parameters.test_kwargs(tests),
            "run_all": self.pending_run_all,
            **self.preflight.run_request_fields(),
        }

        self._show_live_run()
        self.history.begin(request)
        self.run_id = request["run_id"]
        self.running = True
        self.run_acknowledged = False
        self.aborting = False
        self.pending_tests = []

        self.outputs.clear()
        self.show_report()
        self._reset_for_run()
        self.progress = 0
        self.step_text = ""
        self.summary = f"Self-test running ({len(tests)} test(s))..."

        for name in tests:
            self._row(name).show_outcome(OUTCOME_QUEUED)

        logger.info(f"Self-test run {self.run_id} requested: {', '.join(tests)}")

        return request

    def mark_aborting(self):
        """Note an abort request. A run the backend never acknowledged is
        dropped at once, since no finished message may ever come; returns
        True then, so the caller can ask the backend whether it runs after
        all (a preflight reply naming the run re-adopts it)."""

        if not self.run_acknowledged:
            self.running = False
            self.summary = "Self-test abandoned: the backend never acknowledged the run"
            self._mark_unfinished_rows()

            return True

        self.aborting = True
        self.summary = self.stopping_text

        return False

    # ------------------------------------------------------------------ #
    # Backend messages                                                     #
    # ------------------------------------------------------------------ #

    def apply_progress(self, progress):
        """Show a SelfTestProgress of the tracked run."""

        if not self.running or progress.run_id != self.run_id:
            return

        self.run_acknowledged = True

        if progress.phase == "choreography":
            self.step_text = progress.text

            return

        self.progress, self.step_text = _progress_percent_and_text(progress)

        if progress.phase == "start" and self._row(progress.name) is not None:
            self._row(progress.name).show_outcome(OUTCOME_RUNNING)

    def apply_result(self, result):
        """Keep a SelfTestResult of the tracked run: its row and outputs."""

        if not self.run_id or result.run_id != self.run_id:
            return

        self.run_acknowledged = True

        if self._row(result.name) is not None:
            self._row(result.name).show_result(result)

        self.history.add_result(result)
        self.outputs.add_result(result)

    def apply_finished(self, finished):
        """End the tracked run with the device's finished message."""

        if not self.run_id or finished.run_id != self.run_id:
            return

        self.running = False
        self.aborting = False
        self._take_device_state(finished)
        self._mark_unfinished_rows()

        if finished.refused_reason:
            self.summary = f"Self-test not started: {finished.refused_reason}"
            self.step_text = ""
            self.history.complete(finished, self.summary, self.outputs)

            return

        ran = [row for row in self.rows if row.name in self.outputs.results]
        outcomes = "; ".join(f"{row.title}: {row.outcome}" for row in ran)

        if finished.error:
            head = f"Self-test ABORTED ({finished.error})"

        elif finished.cancelled:
            head = "Self-test STOPPED"

        elif any(row.outcome_is_bad for row in ran):
            head = "Self-test FAILED"

        else:
            head = "Self-test done"
            self.progress = 100

        restore = finished.restore_note or self.default_restore_note
        self.summary = f"{head} -- {outcomes} ({restore})" if outcomes else head
        self.step_text = f"Finished: {restore}"
        logger.info(f"Self-test run {finished.run_id}: {self.summary}")
        self.history.complete(finished, self.summary, self.outputs)

    def apply_preflight(self, reply):
        """Take the device's preflight reply: the checklist, the device's
        own state, and a resync of the run state for a panel reopened
        mid-run."""
        self.preflight.apply_reply(reply)
        self._take_device_state(reply)

        if reply.running and reply.run_id:
            if reply.run_id != self.run_id or not self.running:
                self._adopt_run(reply.run_id)

            self.run_acknowledged = True

            return

        if self.running and self.run_acknowledged:
            # The backend is idle, yet the finished message never came.
            self.running = False
            self.aborting = False
            self.summary = "Self-test ended without its final report (see the log)"
            self._mark_unfinished_rows()
            lost = BaseSelfTestFinished(run_id=self.run_id, error="No final report")
            self.history.complete(lost, self.summary, self.outputs)

    def _take_device_state(self, message):
        """Take the hub state a device adds to its preflight and finished
        messages; none by default."""

    def _reset_for_run(self):
        """Clear what a device shows of the last run; nothing by default."""

    def _row(self, name):
        return next((row for row in self.rows if row.name == name), None)

    def _adopt_run(self, run_id):
        """Track a run this model did not start, or lost track of."""
        logger.info(f"Self-test hub resynced to the backend's run {run_id}")
        self._show_live_run()

        if self.run_id != run_id:
            self.history.begin()
            self.outputs.clear()
            self._reset_for_run()
            self._mark_unfinished_rows()

        self.run_id = run_id
        self.running = True
        self.aborting = False
        self.summary = "Self-test running (resynced with the backend)"

    def _mark_unfinished_rows(self):
        for row in self.rows:
            if row.outcome in (OUTCOME_QUEUED, OUTCOME_RUNNING):
                row.show_outcome(OUTCOME_NOT_RUN)


def _progress_percent_and_text(progress):
    """(percent, "Test 2 of 7: boards (step 3 of 10)") of a test event."""
    total = max(1, progress.total)
    fraction = 0.0

    if progress.phase == "done":
        fraction = 1.0

    elif progress.phase == "step" and progress.steps:
        fraction = min(1.0, max(0.0, (progress.step or 0) / progress.steps))

    percent = round(100.0 * (progress.index + fraction) / total)
    text = f"Test {progress.index + 1} of {total}: {progress.name.replace('test_', '')}"

    if progress.phase == "step" and progress.steps:
        text += f" (step {(progress.step or 0) + 1} of {progress.steps})"

    elif progress.phase == "done":
        if progress.cancelled:
            text += " -- stopped"

        else:
            text += " -- ERROR" if progress.error else " -- done"

    return percent, text
