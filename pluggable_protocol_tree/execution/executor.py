# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Protocol executor — runs a RowManager's rows on a worker thread.

Responsibilities:
  * Walk row_manager.iter_execution_steps() in order.
  * For each row, fan the five hooks across priority buckets (sequential
    between buckets, parallel within).
  * Distinguish protocol_finished / protocol_aborted / protocol_error in
    one place (_emit_terminal_signal).
  * Cooperate with stop/pause/error: stop_event short-circuits the loop
    and propagates into ctx.wait_for; pause_event blocks at step
    boundaries only; first hook exception aborts the step and routes to
    protocol_error.

The worker thread is a plain ``threading.Thread``, not ``QThread``. The
executor and ExecutorSignals are both HasTraits, not QObjects. Lifecycle
"signals" are Traits ``Event`` traits: the executor SETS them from the
worker thread and consumers OBSERVE them. Consumers that touch widgets
observe with ``dispatch="ui"`` so Traits marshals their handler onto the
GUI thread; Qt-free consumers (the status model adapter) observe with the
default dispatch and run on the worker thread.
"""

# Standard library imports.
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Optional

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    HasTraits,
    Instance,
    Int,
    List,
    Str,
    Tuple,
    Union,
)
from traits.api import (
    Callable as CallableTrait,
)

# Microdrop package imports.
from notifications.consts import LOG_RECORDED_EXTRA
from pluggable_protocol_tree.execution.events import PauseEvent
from pluggable_protocol_tree.execution.exceptions import (
    AbortError,
    StepExecutionError,
)
from pluggable_protocol_tree.execution.group_boundaries import group_boundaries
from pluggable_protocol_tree.execution.listener import (
    clear_active_step,
    set_active_step,
    warm_broker_connection,
)
from pluggable_protocol_tree.execution.signals import ExecutorSignals
from pluggable_protocol_tree.execution.step_context import (
    ProtocolContext,
    StepContext,
    wait_first,
)
from pluggable_protocol_tree.interfaces.i_column import IColumnHandler
from pluggable_protocol_tree.models._compound_adapters import (
    _CompoundFieldHandlerAdapter,
)
from pluggable_protocol_tree.models.column import BaseColumnHandler
from pluggable_protocol_tree.models.compound_column import BaseCompoundColumnHandler
from pluggable_protocol_tree.models.row_manager import RowManager

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# Brief pause between whole-protocol repetitions so the UI repaint/clear
# between reps lands before the next one starts (was the view's
# NEXT_REP_RESTART_DELAY_MS before repeats moved into the executor).
INTER_REP_DELAY_S = 0.05

# Run-level hooks skipped for an unused column that implements any of them
# (ProtocolContext.skipped_column_ids). Per-step and phase hooks are never
# skipped, and neither are lifecycle handlers.
UNUSED_COLUMN_SKIPPED_HOOKS = (
    "on_pre_protocol_start",
    "on_protocol_start",
    "on_protocol_end",
    "on_post_protocol_end",
)


def has_protocol_level_hooks(handler):
    """Return whether ``handler`` overrides any UNUSED_COLUMN_SKIPPED_HOOKS.

    Only such a column is worth skipping, logging, or naming to the operator;
    the rest inherit no-ops. A compound field shim always overrides the hooks
    to forward them, so look through it to the compound handler.
    """
    base = BaseColumnHandler

    if isinstance(handler, _CompoundFieldHandlerAdapter):
        handler, base = handler.compound_handler, BaseCompoundColumnHandler

    return any(
        getattr(type(handler), hook) is not getattr(base, hook)
        for hook in UNUSED_COLUMN_SKIPPED_HOOKS
    )


class ProtocolExecutor(HasTraits):
    """One executor per RowManager. Reused across runs."""

    row_manager = Instance(RowManager)
    signals = Instance(ExecutorSignals)

    # Execution-only handlers (no column/view) whose hooks run alongside the
    # column handlers, ordered by the same priority buckets. Used for
    # once-per-run lifecycle policy (realtime-mode prep, logging start/stop)
    # via the on_pre_protocol_start / on_post_protocol_end hooks. The
    # composition root assigns these; the executor stays generic.
    lifecycle_handlers = List(Instance(IColumnHandler))

    pause_event = Instance(PauseEvent)
    stop_event = Instance(threading.Event)

    # Internal — reset by start(); _thread liveness gates re-entry
    # (is_alive()), _error routes _emit_terminal_signal. _error stays Any
    # on purpose: it holds an arbitrary exception instance.
    _thread = Instance(threading.Thread)
    _error = Any
    # Optional row.path tuple — when set, run() skips frames until it
    # encounters this path, then proceeds normally. Cleared on every
    # start() so a previous "play from selected" doesn't carry over.
    _start_step_path = Union(None, Tuple)
    # Selection scope for the current run (issue #558). None runs the whole
    # protocol; a list of row paths runs only those subtrees. Public so the
    # status controller can scope its step counts off a single source of
    # truth rather than keeping its own copy. Set by start(), cleared once
    # the run terminates.
    run_paths = Union(None, List)
    #: Id of the current run, or of the last one between runs; new on every
    #: start(), set before the run's first event.
    run_id = Str()
    # Live ProtocolContext for the current run; seek() drives its cursor.
    # None between runs.
    _active_proto_ctx = Any
    # When True, the next run() builds the ProtocolContext with
    # preview_mode=True so hardware-publishing hooks skip their
    # broker writes (legacy protocol_grid "Preview Mode" semantics).
    _preview_mode = Bool(False)
    # When True, the next run() builds the ProtocolContext with
    # advanced_mode=True, keeping the tree + device viewer editable during
    # the run (issue #434). Snapshotted at start(); the dock pane updates the
    # live ctx on ADVANCED_MODE_CHANGE so mid-run toggles take effect.
    _advanced_mode = Bool(False)
    # Whole-protocol repetitions for the next run. The executor owns the
    # repeat loop: on_pre_protocol_start / on_post_protocol_end bracket all
    # repetitions, while on_protocol_start / on_protocol_end fire per rep.
    _repeats = Int(1)
    #: The protocol's message for the operator before the current run's first
    #: step; empty for none. The run holds until acknowledge_start().
    start_message = Str()
    _start_acknowledged = Instance(threading.Event, ())
    # Injectable for tests (e.g. a synchronous executor for determinism).
    bucket_pool_factory = CallableTrait

    # ------- defaults so headless callers can ProtocolExecutor(row_manager=rm) -------

    def _signals_default(self):
        return ExecutorSignals()

    def _pause_event_default(self):
        return PauseEvent()

    def _stop_event_default(self):
        return threading.Event()

    def _bucket_pool_factory_default(self):
        return ThreadPoolExecutor

    # ------- one-shot convenience for headless / scripting callers -------

    @classmethod
    def execute(
        cls, row_manager, blocking: bool = True, timeout: float = None
    ) -> "ProtocolExecutor":
        """Construct an executor with sensible defaults, start it, and
        optionally block until done. Returns the executor so the caller
        can pause/resume/stop or inspect signals afterwards.

        Headless usage:
            ex = ProtocolExecutor.execute(rm, blocking=False)
            ex.pause()
            time.sleep(2)
            ex.resume()
            ex.wait()
        """
        ex = cls(row_manager=row_manager)
        ex.start()
        if blocking:
            ex.wait(timeout=timeout)
        return ex

    # ------- public control API (called from the GUI thread) -------

    def start(
        self,
        start_step_path: Optional[tuple] = None,
        preview_mode: bool = False,
        advanced_mode: bool = False,
        repeats: int = 1,
        run_paths: Optional[list] = None,
        start_message: str = "",
    ) -> None:
        """Spawn a worker thread and call run() on it. Idempotent —
        a second call while already running is ignored.

        If ``start_step_path`` is given, run() skips frames in execution
        order until it encounters a row whose ``path`` equals it, then
        proceeds normally. Useful for "play from currently-selected step".

        If ``preview_mode`` is True, the ProtocolContext built by run()
        carries ``preview_mode=True``; hardware-publishing hooks (e.g.
        the routes column's electrode-state publishes) check this flag
        and skip their broker writes. Step iteration, dwells, signals
        and column logic all run normally — only the hardware-touching
        side effects are gated. Mirrors the legacy protocol_grid
        "Preview Mode" checkbox semantics.

        ``advanced_mode`` snapshots the operator's Advanced Mode toggle into
        the ProtocolContext (issue #434); hooks that stamp editability into
        per-step messages (RoutesHandler's display state) read it so the
        device viewer / tree stay editable during the run.

        ``repeats`` is the number of whole-protocol repetitions; the run
        loops the step sequence that many times inside a single run(),
        firing on_pre_protocol_start / on_post_protocol_end once around
        the whole thing.

        ``run_paths`` narrows the run to a selection of rows (issue #558):
        only those subtrees execute, each as an independent execution root
        (see ``RowManager.iter_execution_frames``). ``repeats`` still loops
        the whole scoped sequence. None runs the entire protocol.

        A ``start_message`` holds the run after the pre-protocol wait until
        ``acknowledge_start()``, so pass one only where an operator can give
        that OK.
        """
        if self._thread is not None and self._thread.is_alive():
            return
        self.pause_event.clear()
        self.stop_event.clear()
        self._error = None
        self._start_step_path = (
            tuple(start_step_path) if start_step_path is not None else None
        )
        self.run_paths = (
            [tuple(p) for p in run_paths] if run_paths is not None else None
        )
        self._preview_mode = bool(preview_mode)
        self._advanced_mode = bool(advanced_mode)
        self._repeats = max(1, int(repeats))
        self.start_message = start_message
        self._start_acknowledged.clear()
        self.run_id = uuid.uuid4().hex
        self._thread = threading.Thread(
            target=self.run,
            name="pluggable_protocol_tree_executor",
            daemon=True,
        )
        self._thread.start()

    def wait(self, timeout: float = None) -> bool:
        """Block until the executor's worker thread finishes (or the
        timeout elapses). Returns True if the thread is no longer
        running, False if it's still going (timeout case). Returns True
        immediately if start() was never called."""
        if self._thread is None:
            return True
        self._thread.join(timeout=timeout)
        return not self._thread.is_alive()

    def pause(self) -> None:
        """Set pause_event. Effective at the next step boundary."""
        self.pause_event.set()
        self.signals.protocol_paused = True

    def resume(self) -> None:
        """Clear pause_event so the main loop unblocks."""
        self.pause_event.clear()
        self.signals.protocol_resumed = True

    def acknowledge_start(self) -> None:
        """Release a run held on its ``start_message``."""
        self._start_acknowledged.set()

    def seek(self, step_path, phase_index, frame_index=None) -> None:
        """Record a mid-run resume target (issue #471). Only meaningful while
        paused; ignored otherwise. Qt-free: delegates to the live run's
        ExecutionCursor. ``frame_index`` targets a specific repetition frame."""
        if not self.pause_event.is_set():
            return
        if self._active_proto_ctx is not None:
            self._active_proto_ctx.cursor.request_seek(
                step_path, phase_index, frame_index=frame_index
            )

    def stop(self) -> None:
        """Set stop_event AND clear pause_event so a Stop-while-paused
        doesn't deadlock the main loop in pause_event.wait_cleared()."""
        self.stop_event.set()
        self.pause_event.clear()

    # ------- main loop -------

    def run(self) -> None:
        """Main loop. Runs synchronously when called directly (tests),
        or on its worker thread when entered via start()."""
        cols = list(self.row_manager.columns)
        # Column handlers + execution-only lifecycle handlers, ordered
        # together by priority in _run_hooks. _build_step_ctx stays
        # column-only (lifecycle handlers declare no wait_for_topics).
        handlers = [c.handler for c in cols] + list(self.lifecycle_handlers)
        proto_ctx = ProtocolContext(
            columns=cols,
            stop_event=self.stop_event,
            pause_event=self.pause_event,
            signals=self.signals,
            preview_mode=self._preview_mode,
            advanced_mode=self._advanced_mode,
        )
        self._active_proto_ctx = proto_ctx
        # PPT-3: hydrate per-protocol metadata (e.g. electrode_to_channel)
        # into the context's scratch so handlers can reach it without
        # holding a reference to the RowManager.
        proto_ctx.scratch.update(self.row_manager.protocol_metadata)
        proto_started_at = time.monotonic()
        try:
            # Unused columns that have protocol-level hooks. Decided once per
            # run, so the end hooks skip exactly the columns the start hooks
            # skipped even if the protocol is edited mid-run.
            hooked_ids = {
                column.id for column in cols if has_protocol_level_hooks(column.handler)
            }
            proto_ctx.skipped_column_ids = [
                col_id
                for col_id in self.row_manager.unused_column_ids(self.run_paths)
                if col_id in hooked_ids
            ]

            for col_id in proto_ctx.skipped_column_ids:
                logger.info(
                    f"Skipping {col_id} protocol hooks: no step in this run "
                    f"uses the column"
                )

            # Hide first-publish latency (Redis connect ~2s) from step 1's
            # observed duration by warming the broker connection upfront.
            warm_broker_connection()
            # Once per run, before any repetition (realtime-mode prep,
            # logging start, ...) — fires before the per-rep on_protocol_start.
            self._run_hooks("on_pre_protocol_start", handlers, proto_ctx, row=None)

            # Pre-protocol wait: hooks contributed settle seconds via
            # ctx.add_pre_protocol_wait(); wait the total once here (shown as a
            # loading screen), pausable and stop-aware, before the first step.
            # A start message shares that screen and holds the run on it until
            # the operator's OK.
            total_wait = proto_ctx.pre_protocol_wait_s
            holds_start = total_wait > 0 or bool(self.start_message)

            if holds_start and not self.stop_event.is_set():
                self.signals.protocol_wait_started = int(total_wait * 1000)
                self._wait_pre_protocol(total_wait)

                if self.start_message and not self.stop_event.is_set():
                    self.signals.operator_wait_started = self.start_message
                    self.signals.protocol_wait_elapsed = True
                    wait_first(
                        [self._start_acknowledged, self.stop_event],
                        timeout=float("inf"),
                    )
                    self.signals.operator_wait_finished = self.start_message

                self.signals.protocol_wait_finished = True

            # Don't announce "started" if the run was already stopped during
            # the pre-protocol phase (e.g. Stop pressed on the loading screen):
            # that would publish PROTOCOL_RUNNING True for a run that never ran
            # and race the terminal's False. The terminal signal still fires.
            if not self.stop_event.is_set():
                self.signals.protocol_started = True
                logger.info("Protocol started")

            for rep in range(self._repeats):
                if self.stop_event.is_set():
                    break
                if self._repeats > 1:
                    logger.info(f"Protocol repetition {rep + 1}/{self._repeats}")
                # Per repetition. on_protocol_start / on_protocol_end keep
                # their per-rep semantics; on_protocol_end runs even on stop
                # as best-effort cleanup.
                self._run_hooks("on_protocol_start", handlers, proto_ctx, row=None)
                # "Play from selected step" applies to the first repetition
                # only; later reps run the full sequence.
                skip_until = self._start_step_path if rep == 0 else None
                self._run_steps(handlers, cols, proto_ctx, skip_until)
                self._run_hooks("on_protocol_end", handlers, proto_ctx, row=None)
                self.signals.protocol_repetition_finished = (rep + 1, self._repeats)
                if rep + 1 < self._repeats and not self.stop_event.is_set():
                    self._interruptible_delay(INTER_REP_DELAY_S)

            # Once per run, after the last repetition (realtime-mode restore,
            # logging stop, ...).
            self._run_hooks("on_post_protocol_end", handlers, proto_ctx, row=None)

        except AbortError:
            # A Stop that surfaced as AbortError — e.g. the operator pressed
            # Stop while a worker-thread hook was blocked in ctx.wait_for /
            # ctx.prompt_gui (the pre-protocol recording / keep-realtime
            # dialogs). This is a clean cancellation, NOT a failure: leave
            # _error unset so _emit_terminal_signal routes to protocol_aborted
            # rather than protocol_error.
            logger.info("Protocol aborted (stop during a hook)")
            self.stop_event.set()
            try:
                self._run_hooks("on_protocol_end", handlers, proto_ctx, row=None)
                self._run_hooks("on_post_protocol_end", handlers, proto_ctx, row=None)
            except Exception:
                logger.exception("protocol-end hooks raised during abort cleanup")
        except Exception as e:
            self._error = e
            # The Protocol error dialog lists it, traceback included.
            logger.exception("Protocol error", extra=LOG_RECORDED_EXTRA)
            try:
                # Best-effort teardown for the current repetition and the run.
                self._run_hooks("on_protocol_end", handlers, proto_ctx, row=None)
                self._run_hooks("on_post_protocol_end", handlers, proto_ctx, row=None)
            except Exception:
                logger.exception("protocol-end hooks raised during error cleanup")

        finally:
            self._emit_terminal_signal()
            outcome = (
                "errored"
                if self._error is not None
                else "aborted"
                if self.stop_event.is_set()
                else "finished"
            )
            logger.info(
                f"Protocol {outcome} in {time.monotonic() - proto_started_at:.2f}s"
            )
            self._active_proto_ctx = None
            # Back to whole-protocol scope so idle-state consumers (status
            # counts, step navigation) don't keep answering against the
            # selection a finished run used. Cleared AFTER the terminal
            # signal: the status controller observes it with the default
            # dispatch, so its handler has already run on this thread.
            self.run_paths = None
            # threading.Thread terminates naturally when run() returns;
            # nothing to quit() here. start() checks is_alive() to make
            # sure a previous run has completed before starting a new one.

    # ------- helpers -------

    def _run_steps(self, handlers, cols, proto_ctx, skip_until) -> None:
        """Run one repetition. Honors stop_event, pause_event (step + phase
        checkpoints), skip_until (start-of-run), and the cursor's resume target
        (#471 mid-run seek)."""
        frames = list(self.row_manager.iter_execution_frames(self.run_paths))
        frame_paths = [tuple(row.path) for row, _ in frames]
        cursor = proto_ctx.cursor
        group_starts, group_ends = group_boundaries(self.row_manager, self.run_paths)

        i = 0
        step_index = 0
        start_phase_index = 0
        if skip_until is not None:
            for j, p in enumerate(frame_paths):
                if p == skip_until:
                    i = j
                    break
            else:
                return  # skip target absent -> nothing to run

        # (first frame, path) of each group begun and not ended yet: a seek
        # back to its first step is no new start, one to before it is.
        begun_groups = set()

        while i < len(frames):
            if self.stop_event.is_set():
                break
            row, rep_chain = frames[i]
            begun_groups = {begun for begun in begun_groups if begun[0] <= i}

            if self.pause_event.is_set():
                logger.info(f"Protocol paused at step {step_index + 1}")
                # Emitted here so a hook setting pause_event still surfaces to
                # the UI. Slots that toggle UI state on each signal must be
                # idempotent (executor.pause() also emits).
                self.signals.protocol_paused = True
                self.pause_event.wait_cleared()
                if self.stop_event.is_set():
                    break
                self.signals.protocol_resumed = True
                logger.info("Protocol resumed")
                redirect = self._boundary_redirect(cursor, frame_paths, i)

                if redirect is not None:
                    i, start_phase_index = redirect
                    cursor.clear_seek()
                    step_index = i
                    continue

            if i in group_starts:
                for group in group_starts[i]:
                    begun = (i, group.path)

                    if begun not in begun_groups:
                        begun_groups.add(begun)
                        self._run_hooks("on_group_start", handlers, proto_ctx, group)

                if self.stop_event.is_set():
                    break

                # A hook that pauses the run (the Message column) gives the
                # operator the chance to seek before the group's first step.
                redirect = self._boundary_redirect(cursor, frame_paths, i)

                if redirect is not None:
                    i, start_phase_index = redirect
                    cursor.clear_seek()
                    step_index = i
                    continue

            step_index += 1
            cursor.enter_step(row.path, start_phase_index, frame_index=i)
            self._run_one_frame(
                handlers, cols, proto_ctx, row, rep_chain, step_index, len(frames)
            )
            start_phase_index = 0

            # A seek raised during the step (different step aborted the phase
            # loop) -> redirect from here.
            resolved = cursor.frame_for_seek(frame_paths)

            if resolved is None and i in group_ends and not self.stop_event.is_set():
                for group in group_ends[i]:
                    begun_groups = {
                        begun for begun in begun_groups if begun[1] != group.path
                    }
                    self._run_hooks("on_group_end", handlers, proto_ctx, group)

                resolved = cursor.frame_for_seek(frame_paths)

            if resolved is not None:
                i, start_phase_index = resolved
                cursor.clear_seek()
                step_index = i
                continue
            i += 1

    @staticmethod
    def _boundary_redirect(cursor, frame_paths, frame_index):
        """Return the ``(frame, phase)`` a pending seek redirects to from the
        boundary before ``frame_index``, or None.

        A step-rep seek (resume_frame set) redirects to a different frame even
        within the same path; a path seek redirects only to a different step.
        Same-step seeks are handled inside the routes phase loop."""
        resolved = cursor.frame_for_seek(frame_paths)

        if resolved is None:
            return None

        if cursor.resume_frame is not None:
            return resolved if resolved[0] != frame_index else None

        same_step = tuple(cursor.resume_target[0]) == frame_paths[frame_index]

        return None if same_step else resolved

    def _run_one_frame(
        self, handlers, cols, proto_ctx, row, rep_chain, step_index, step_total
    ) -> None:
        step_started_at = time.monotonic()
        rep_str = (
            " | " + ", ".join(f"rep {i}/{n} of {name!r}" for name, i, n in rep_chain)
            if rep_chain
            else ""
        )
        logger.info(
            f"Step {step_index} started: {row.name!r} "
            f"(path {row.dotted_path()}, "
            f"duration_s={getattr(row, 'duration_s', None)}){rep_str}"
        )
        step_ctx = self._build_step_ctx(row, cols, proto_ctx)
        set_active_step(step_ctx)
        try:
            # Rep info first so UI labels are populated before the
            # row-highlight fires from step_started.
            self.signals.step_repetition = rep_chain
            self.signals.step_started = (row, step_index, step_total)
            self._run_hooks("on_pre_step", handlers, step_ctx, row)
            self._run_hooks("on_step", handlers, step_ctx, row)
            self._run_hooks("on_post_step", handlers, step_ctx, row)
            self.signals.step_finished = row
        finally:
            clear_active_step()
        logger.info(
            f"Step {step_index} finished: {row.name!r} in "
            f"{time.monotonic() - step_started_at:.2f}s"
        )

    def _interruptible_delay(self, seconds: float) -> None:
        """Sleep up to ``seconds``, returning early if stop_event fires."""
        deadline = time.monotonic() + seconds
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or self.stop_event.is_set():
                return
            time.sleep(min(0.02, remaining))

    def _wait_pre_protocol(self, seconds: float) -> None:
        """Block for ``seconds`` before the first step — pause- and stop-aware.

        While ``pause_event`` is set, the remaining time is frozen (the
        deadline is rebased on resume so paused time doesn't count), keeping
        the wait in lockstep with the paused loading screen. Returns early on
        ``stop_event`` (no raise — the rep loop then aborts cleanly via its
        own stop check)."""
        deadline = time.monotonic() + seconds
        while not self.stop_event.is_set():
            if self.pause_event.is_set():
                remaining = deadline - time.monotonic()
                self.pause_event.wait_cleared()
                if self.stop_event.is_set():
                    return
                deadline = time.monotonic() + max(0.0, remaining)
                continue
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(0.05, remaining))

    def _emit_terminal_signal(self) -> None:
        """Single source of truth for which lifecycle-end signal fires.

        Order matters: an in-loop exception (recorded as self._error)
        wins over user Stop, which wins over normal completion.
        """
        if self._error is not None:
            self.signals.protocol_error = str(self._error)
        elif self.stop_event.is_set():
            self.signals.protocol_aborted = True
        else:
            self.signals.protocol_finished = True

    def _build_step_ctx(self, row, cols, proto_ctx) -> StepContext:
        """Construct a fresh StepContext and pre-open one mailbox per
        topic in the union of all handlers' wait_for_topics.

        Raises ValueError if two columns *in the same priority bucket*
        declare the same topic — they'd race for the mailbox under
        parallel fan-out, and we don't yet have a use case for
        broadcast-to-multiple-waiters semantics. Same topic in
        different buckets is fine (sequential).
        """
        # Fresh Events per step — never reused across steps so a stale
        # `set` from a prior step can't leak in.
        step_ctx = StepContext(
            row=row,
            protocol=proto_ctx,
            phase_advance_event=threading.Event(),
            step_phases_done_event=threading.Event(),
        )
        # Detect within-bucket topic collisions before opening any boxes.
        per_priority_topics: dict[
            int, dict[str, str]
        ] = {}  # priority --> topic --> col_id
        for col in cols:
            topics = col.handler.wait_for_topics or []
            bucket = per_priority_topics.setdefault(col.handler.priority, {})
            for topic in topics:
                if topic in bucket:
                    raise ValueError(
                        f"Topic conflict: columns {bucket[topic]!r} and "
                        f"{col.model.col_id!r} both declare wait_for_topics={topic!r} "
                        f"at the same priority bucket ({col.handler.priority}); "
                        f"they would race for the mailbox."
                    )
                bucket[topic] = col.model.col_id
                step_ctx.open_mailbox(topic, col.model.col_name)
        return step_ctx

    # Protocol-level hooks take (ctx); step and group hooks take (row, ctx).
    _PROTOCOL_HOOKS = (
        "on_pre_protocol_start",
        "on_protocol_start",
        "on_protocol_end",
        "on_post_protocol_end",
    )
    # Teardown hooks always run every bucket (best-effort cleanup), even once
    # stop_event is set. Forward hooks instead stop launching lower-priority
    # buckets the moment a hook sets stop_event — so a high-priority hook (e.g.
    # the recording-active dialog) can cancel the run before realtime-mode /
    # logging in lower buckets fire.
    _TEARDOWN_HOOKS = ("on_protocol_end", "on_post_protocol_end")

    def _run_hooks(self, hook_name, handlers, ctx, row) -> None:
        """Priority-bucket fan-out.

        Lower priority runs first. Equal priorities run in parallel
        (one ThreadPoolExecutor per bucket; the executor returns
        only when every future in the bucket has resolved).

        Operates on handlers directly (column handlers + lifecycle
        handlers) so execution-only lifecycle handlers participate in
        the same priority ordering as columns.

        The first exception in any bucket wins: stop_event is set so
        sibling hooks waiting on ctx.wait_for() return promptly via
        AbortError, the pool drains, and the original exception is
        re-raised out of this method.

        Hooks in UNUSED_COLUMN_SKIPPED_HOOKS (``ctx`` is then the
        ProtocolContext) skip the handlers of ``ctx.skipped_column_ids``.
        """
        if hook_name in UNUSED_COLUMN_SKIPPED_HOOKS:
            skipped_handlers = [
                column.handler
                for column in ctx.columns
                if column.id in ctx.skipped_column_ids
            ]
            handlers = [h for h in handlers if h not in skipped_handlers]

        buckets = defaultdict(list)
        for handler in handlers:
            buckets[handler.priority].append(handler)

        teardown = hook_name in self._TEARDOWN_HOOKS
        for priority in sorted(buckets):
            # A forward hook that set stop_event in an earlier bucket cancels
            # the rest of this phase; teardown hooks always run every bucket.
            if not teardown and self.stop_event.is_set():
                break
            bucket = buckets[priority]
            with self.bucket_pool_factory(
                max_workers=max(1, len(bucket)),
            ) as pool:
                futures = {
                    pool.submit(self._invoke_hook, h, hook_name, ctx, row): h
                    for h in bucket
                }
                first_exc = None
                for f in as_completed(futures):
                    exc = f.exception()
                    if exc is not None and first_exc is None:
                        first_exc = exc
                        # Set stop so sibling wait_for() calls return
                        # promptly — pool.__exit__ will then wait for
                        # those threads to drain naturally.
                        self.stop_event.set()
                if first_exc is not None:
                    raise first_exc

    def _invoke_hook(self, handler, hook_name, ctx, row) -> None:
        """Dispatch to the handler's named hook with the right signature.

        Per-step hooks take (row, ctx); protocol-level take (ctx).
        Default handlers from BaseColumnHandler are no-ops, so calling
        them on every handler is safe (and cheaper than introspecting
        which handlers override).
        """
        fn = getattr(handler, hook_name)
        try:
            if hook_name in self._PROTOCOL_HOOKS:
                fn(ctx)
            else:
                fn(row, ctx)
        except AbortError:
            # Expected on Stop (a sibling/this hook's wait_for saw the
            # stop_event). Propagate unannotated so it routes to the
            # aborted/terminal path, not an error dialog.
            raise
        except Exception as e:
            # Annotate real failures with the step + handler so the
            # protocol-error dialog can report where and why, not just the
            # bare exception text. Chain so the full traceback survives.
            raise StepExecutionError(handler, hook_name, row, e) from e
