# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Per-protocol and per-step contexts plus the mailbox machinery that
backs ctx.wait_for().

This file groups Mailbox, wait_first, ProtocolContext, and StepContext
together because they form one cohesive unit — a Mailbox's lifetime is
bound to a StepContext's lifetime, and wait_for is the public method
that ties them together. Splitting them across files would scatter
their tight coupling for no payoff.
"""

# Standard library imports.
import queue
import threading
import time
from typing import Callable, Optional

# Enthought library imports.
from pyface.api import GUI
from traits.api import Any, Bool, Dict, Float, HasTraits, Instance, List, Str

# Microdrop package imports.
from pluggable_protocol_tree.execution.cursor import ExecutionCursor
from pluggable_protocol_tree.execution.events import PauseEvent
from pluggable_protocol_tree.execution.exceptions import AbortError
from pluggable_protocol_tree.interfaces.i_column import IColumn
from pluggable_protocol_tree.models.row import BaseRow

#: What an operator wait says it waits on when its caller does not say.
UNNAMED_PROMPT = "a dialog on the MicroDrop screen"


def wait_first(events: list, timeout: float) -> Optional[threading.Event]:
    """Block until any of `events` fires, or the timeout elapses.

    Returns the Event that fired, or None on timeout. Implemented by
    polling each event with a short slice — Python's stdlib does not
    expose a kqueue/epoll-style multi-event wait, and rolling a
    waker-channel implementation is more code than the executor needs.

    ``timeout=float("inf")`` waits forever — the deadline arithmetic
    handles it naturally (``remaining`` never reaches zero), so one of
    ``events`` becomes the only exit path.

    The poll interval is small enough that responsiveness is dominated
    by the OS scheduler, not by the polling cadence.
    """
    deadline = time.monotonic() + timeout
    poll_interval = 0.01  # 10ms
    while True:
        for e in events:
            if e.is_set():
                return e
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(poll_interval, remaining))


class Mailbox:
    """A SimpleQueue-backed buffer with a wake event.

    One Mailbox per (active step, topic) pair. The dramatiq listener
    deposits payloads; ``drain_one`` blocks until a satisfying item is
    available, the stop_event fires, or the timeout expires. Its
    ``column_name`` names the column whose acknowledgement it carries.
    """

    def __init__(self, column_name=""):
        self.column_name = column_name
        self._queue = queue.SimpleQueue()
        self._wake = threading.Event()

    def deposit(self, payload):
        """Push a payload onto the queue and wake any blocked waiter."""
        self._queue.put(payload)
        self._wake.set()

    def drain_one(
        self, predicate: Optional[Callable], timeout: float, stop_event: threading.Event
    ):
        """Return the first queued item satisfying ``predicate``.

        Discards predicate-rejected items (they are not requeued).
        Raises ``TimeoutError`` if the deadline elapses with no match.
        Raises ``AbortError`` if ``stop_event`` is set, either before
        the call or while the call is blocked.

        ``timeout=float("inf")`` is the convention for "wait forever":
        no TimeoutError is ever raised and cancellation relies solely
        on ``stop_event``.
        """
        if stop_event.is_set():
            raise AbortError("stop_event set before wait_for")
        deadline = time.monotonic() + timeout
        while True:
            # 1) Drain any currently-queued items.
            while True:
                try:
                    item = self._queue.get_nowait()
                except queue.Empty:
                    break
                if predicate is None or predicate(item):
                    return item
                # else discard and continue
            # 2) Block for more.
            self._wake.clear()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"wait_for timed out after {timeout}s")
            triggered = wait_first([self._wake, stop_event], timeout=remaining)
            if triggered is None:
                raise TimeoutError(f"wait_for timed out after {timeout}s")
            if triggered is stop_event:
                raise AbortError("stop_event fired while waiting")
            # else self._wake fired; loop back and try to drain.


class ProtocolContext(HasTraits):
    """Spans one protocol run.

    Hooks reach this from a StepContext via ``ctx.protocol``. Use
    ``scratch`` for cross-step state (e.g. cumulative stats). The
    ``stop_event`` lets long-running CPU hooks check for Stop without
    going through ctx.wait_for; e.g.
    ``while not ctx.protocol.stop_event.is_set(): ...``.

    The ``pause_event`` lets a hook request a pause that takes effect
    at the next step boundary (executor checks it between steps and
    blocks until cleared). Setting it directly is equivalent to the
    user clicking Pause in the UI; the executor's main loop emits the
    protocol_paused / protocol_resumed signals from a single place so
    UI state stays consistent regardless of who set the event.
    """

    columns = List(Instance(IColumn))
    scratch = Dict(Str, Any, desc="protocol-scoped scratch (cleared on each run)")
    stop_event = Instance(threading.Event)
    pause_event = Instance(PauseEvent)

    # Hooks may set UI events (e.g. droplet check setting protocol_paused
    # while it waits on a user dialog so the step timer freezes). Setting a
    # Traits Event is thread-safe; widget-touching observers run on the GUI
    # thread via dispatch="ui".
    signals = Any(
        desc="ExecutorSignals (HasTraits) — hooks may set "
        "protocol_paused / protocol_resumed for "
        "in-hook waits the UI should reflect"
    )

    # When True, hooks that drive hardware (e.g. publishing electrode
    # actuation requests) must skip their broker publishes and any
    # ack-waiting tied to them — the protocol runs through its step
    # iteration, dwells, signals, etc., but does not touch hardware.
    # Mirrors the legacy protocol_grid "Preview Mode" checkbox.
    preview_mode = Bool(False)

    # When True, the operator has Advanced Mode on, which keeps the
    # protocol tree and device viewer editable DURING a run (issue #434).
    # Snapshotted from is_advanced_mode() at run start and kept live by the
    # dock pane (which writes it on ADVANCED_MODE_CHANGE) so hooks that stamp
    # editability into per-step messages (e.g. RoutesHandler's display state)
    # reflect the current toggle. Parallels preview_mode's flow through the
    # context.
    advanced_mode = Bool(False)

    # Aggregated pre-protocol wait (seconds), summed from on_pre_protocol_start
    # hooks via add_pre_protocol_wait(). The executor waits this long — with a
    # loading screen — after the pre-start hooks and before the first step.
    pre_protocol_wait_s = Float(0.0)

    #: Ids (``Column.id``) of the unused columns that have protocol-level
    #: hooks: no step in this run has a value for them. Filled by the executor
    #: once, before on_pre_protocol_start; it skips those hooks for the run.
    skipped_column_ids = List(Str)

    # Live execution position + pending mid-run seek (#471): one model the
    # executor and routes handler both drive (replaces the old scattered
    # resume_target / StepContext.start_phase_index / executor._current_step_path).
    cursor = Instance(ExecutionCursor, ())

    def add_pre_protocol_wait(self, seconds: float) -> None:
        """Contribute settle/wait time to the pre-protocol wait.

        on_pre_protocol_start hooks call this instead of sleeping themselves;
        the executor sums all contributions and performs one pausable wait
        (shown to the user as a loading screen) before steps start.
        """
        self.pre_protocol_wait_s += max(0.0, float(seconds))

    def pause(self):
        """Pause the run and tell the UI.

        Sets ``pause_event`` (the executor blocks on it at the next step
        boundary) and sets ``protocol_paused`` so the UI freezes its
        step/phase timers. Safe to call from a worker thread — widget-touching
        observers run on the GUI thread via dispatch="ui". ``signals`` may
        be None in headless/test runs, in which case only the event is set.
        """
        self.pause_event.set()
        if self.signals is not None:
            self.signals.protocol_paused = True

    def resume(self):
        """Clear the pause and tell the UI.

        Inverse of :meth:`pause`: clears ``pause_event`` (waking the
        executor's ``wait_cleared``) and sets ``protocol_resumed``.
        ``signals`` may be None in headless/test runs.
        """
        self.pause_event.clear()
        if self.signals is not None:
            self.signals.protocol_resumed = True

    def wait(
        self,
        events: list[threading.Event],
        timeout: float = float("inf"),
        prompt: str = "",
    ):
        """Pause the run and block the worker thread until an event fires.

        Used by hooks that hand control to the UI mid-step (e.g. the
        message-prompt dialog): pauses the protocol so timers freeze, then
        polls ``events`` plus an "externally resumed" check until one of
        them trips. On a normal acknowledge it resumes the protocol before
        returning; on Stop it aborts.

        The default ``timeout`` of ``float("inf")`` waits forever — right
        for an operator-facing wait, where the real cancellation path is
        the protocol's ``stop_event`` (pass it in ``events``). Pass a
        finite timeout to bound the wait instead.

        Args:
            events: events to wake on. Include ``protocol.stop_event`` to
                make Stop abort the wait.
            timeout: seconds before raising ``TimeoutError``;
                ``float("inf")`` (the default) never times out.
            prompt: what the operator is asked, for whoever follows the run
                (``operator_wait_started``).

        Returns ``None``. Raises:
          * ``TimeoutError`` after ``timeout`` seconds with nothing set.
          * ``AbortError`` if ``protocol.stop_event`` fires.

        Implementation note: like :func:`wait_first`, this polls on a
        short slice because the stdlib has no multi-event wait.
        """
        prompt = prompt or UNNAMED_PROMPT

        # Before the pause: a resume meant for an earlier, ordinary pause must
        # be able to tell this one apart from the moment it is set.
        if self.signals is not None:
            self.signals.operator_wait_started = prompt

        try:
            self._wait_paused(events, timeout)
        finally:
            if self.signals is not None:
                self.signals.operator_wait_finished = prompt

    def _wait_paused(self, events, timeout):
        """The pause, poll and resume of :meth:`wait`."""
        try:
            self.pause()

            deadline = time.monotonic() + timeout
            poll_interval = 0.01  # 10ms
            triggered = None

            while True:
                # External resume (e.g. toolbar Resume cleared pause_event)
                # — treat as "done waiting" and stop immediately.
                if not self.pause_event.is_set():
                    triggered = True
                    break

                # 1. Check if any of the caller's events has fired.
                for e in events:
                    if e.is_set():
                        triggered = e
                        break  # Break out of the inner 'for' loop

                # 2. If an event triggered, exit immediately (do NOT sleep).
                if triggered is not None:
                    break

                # 3. Calculate time left and check for timeout.
                remaining_time = deadline - time.monotonic()
                if remaining_time <= 0.0:
                    break

                # 4. Sleep briefly before checking again.
                time.sleep(min(poll_interval, remaining_time))

            if triggered is None:
                raise TimeoutError(f"wait_for timed out after {timeout}s")
            elif triggered is self.stop_event:
                raise AbortError("stop_event fired while waiting")

            else:
                # Acknowledged (event set) or externally resumed — clear the
                # pause and notify the UI before handing control back.
                self.resume()

        except TimeoutError:
            # Re-raise with a uniform message so the protocol-error dialog
            # states the wait timed out rather than surfacing the raw poll
            # internals.
            raise TimeoutError(f"Timed out after {timeout}s wait") from None

    def sleep(self, seconds: float):
        """Stop-aware settle wait that keeps the status timers honest.

        For fixed hardware settle times (LED stabilization, stage motion):
        blocks the worker thread for ``seconds`` under the same ref-counted
        ack-wait freeze as :meth:`StepContext.wait_for`, so the settle is
        excluded from the step/phase/protocol timers instead of being
        misreported as step time — without entering the operator Paused
        state (no pause_event, no "Paused" UI). Use this instead of
        ``time.sleep`` in column handlers.

        Raises ``AbortError`` if the protocol's ``stop_event`` fires during
        the wait, so Stop aborts the settle immediately.
        """
        if self.signals is not None:
            self.signals.ack_wait_started = None
        try:
            if self.stop_event.wait(max(0.0, float(seconds))):
                raise AbortError("stop_event fired while settling")
        finally:
            if self.signals is not None:
                self.signals.ack_wait_finished = None

    def prompt_gui(
        self,
        gui_callable: Callable,
        *,
        timeout: float = float("inf"),
        prompt: str = "",
    ):
        """Run ``gui_callable`` on the GUI thread, paused, and return its result.

        The dialog counterpart to :meth:`wait`. Where ``wait`` only parks the
        worker on a bare event (fine for a yes/no prompt whose answer is "the
        event fired"), this marshals an arbitrary callable onto the GUI thread,
        pauses the run while it's up, blocks the worker until it returns, and
        hands its return value back — so a dialog can answer with structured
        data, not just acknowledge.

        ``gui_callable`` takes no arguments and runs on the GUI thread, so it
        is safe to build and ``exec()`` a Qt dialog inside it. Whatever it
        returns becomes this method's return value.

        Headless/test runs have no GUI thread (``signals`` is None), so the
        callable runs inline on the calling thread.

        Args:
            gui_callable: zero-arg callable invoked on the GUI thread.
            timeout: seconds before the underlying wait raises TimeoutError;
                ``float("inf")`` (the default) never times out — Stop is
                the cancellation path.
            prompt: what the dialog asks, as :meth:`wait` takes it.

        Returns the callable's result, or ``None`` if the wait ended without
        it finishing (external Resume before the user answered). Raises:
          * ``AbortError`` if ``protocol.stop_event`` fires.
          * ``TimeoutError`` after ``timeout`` seconds.
          * whatever ``gui_callable`` raised (re-raised on the worker thread).
        """
        done = threading.Event()
        box = {}

        def _runner():
            try:
                box["result"] = gui_callable()
            except Exception as exc:  # surfaced on the worker below
                box["error"] = exc
            finally:
                done.set()

        if self.signals is None:
            _runner()
        else:
            # Marshal onto the GUI thread via pyface's GUI dispatcher so the
            # dialog is built on the right thread (signals is no longer a
            # QObject — GUI.invoke_later posts to the toolkit event loop).
            GUI.invoke_later(_runner)

        self.wait(events=[done, self.stop_event], timeout=timeout, prompt=prompt)

        if "error" in box:
            raise box["error"]
        return box.get("result")


class StepContext(HasTraits):
    """Spans one row's execution.

    Hooks call ``wait_for(topic, ...)`` on this. Mailboxes are opened by
    the executor before any hook runs (so a hook can publish a request
    and immediately wait for the ack without losing fast replies).
    """

    row = Instance(BaseRow)
    protocol = Instance(ProtocolContext)
    scratch = Dict(Str, Any, desc="step-scoped scratch (cleared per step)")
    _mailboxes = Dict(Str, Instance(Mailbox))

    phase_advance_event = Instance(
        threading.Event,
        desc="Set by any handler to cut the current phase short. "
        "Cleared on each phase boundary by RoutesHandler so a set "
        "carries through to the current phase only. "
        "RoutesHandler._cooperative_sleep wakes on it the same way "
        "it wakes on stop_event.",
    )
    step_phases_done_event = Instance(
        threading.Event,
        desc="Set by RoutesHandler once after its per-phase loop returns. "
        "Lets sibling handlers in the same parallel bucket (notably "
        "VolumeThresholdHandler) exit their wait loops instead of "
        "blocking forever on a never-arriving next phase.",
    )

    def traits_init(self):
        # Plain (non-trait) coordination state for phase-time buffering,
        # guarded by a lock so a handler on another worker thread can
        # extend the current phase safely. See
        # add_time_buffer_to_current_phase below.
        self._phase_buffer_lock = threading.Lock()
        self._phase_buffer_s = 0.0
        # Cumulative operator-requested extension applied this step. The
        # duration-mode loop credits this back to its budget so an
        # extension ADDS to the step's total time instead of displacing
        # later cycles.
        self._phase_extension_total_s = 0.0

    def add_time_buffer_to_current_phase(self, seconds: float) -> None:
        """Ask the phase driver (RoutesHandler) to hold the current phase
        ``seconds`` longer.

        The general extension hook for columns: a handler that decides
        mid-phase it needs more time (e.g. VolumeThresholdHandler waiting
        for the droplet to finish wetting) calls this; RoutesHandler folds
        the buffer into the current phase's dwell. If the step has no routes
        the "phase" is the whole step, so this just extends the step's single
        dwell. Thread-safe; callable from any handler's worker thread.
        Non-positive values are a no-op.
        """
        if not seconds or seconds <= 0:
            return
        with self._phase_buffer_lock:
            self._phase_buffer_s += float(seconds)

    def take_phase_time_buffer(self) -> float:
        """Atomically read and clear the accumulated phase buffer.

        The phase driver calls this to fold any pending buffer into its
        dwell. Returns the buffered seconds (0.0 if none)."""
        with self._phase_buffer_lock:
            buffered, self._phase_buffer_s = self._phase_buffer_s, 0.0
        return buffered

    def reset_phase_time_buffer(self) -> None:
        """Drop any unconsumed buffer. Called at each phase boundary so a
        leftover from a cut-short phase doesn't bleed into the next one."""
        with self._phase_buffer_lock:
            self._phase_buffer_s = 0.0

    def note_phase_extension(self, seconds: float) -> None:
        """Record that ``seconds`` of operator-requested buffer was actually
        applied to a phase. The duration-mode loop reads the running total
        (``phase_extension_total``) to credit these extensions back to its
        budget — so a 1000s budget plus a 30s stuck-phase extension yields a
        ~1030s total run, with the full 1000s of cycling preserved."""
        if not seconds or seconds <= 0:
            return
        with self._phase_buffer_lock:
            self._phase_extension_total_s += float(seconds)

    def phase_extension_total(self) -> float:
        """Cumulative operator-requested phase extension this step, seconds."""
        with self._phase_buffer_lock:
            return self._phase_extension_total_s

    def open_mailbox(self, topic: str, column_name="") -> None:
        """Pre-register a mailbox for ``topic``, acknowledging ``column_name``.
        Called by the executor at step start for every topic in the union of
        all handlers' wait_for_topics. Idempotent."""
        if topic not in self._mailboxes:
            self._mailboxes[topic] = Mailbox(column_name)

    def deposit(self, topic: str, payload) -> None:
        """Called by the dramatiq listener for any message on a topic
        the active step has a mailbox for. Drops messages for topics
        without an open mailbox (handler didn't declare wait_for)."""
        box = self._mailboxes.get(topic)
        if box is not None:
            box.deposit(payload)

    def wait_for(
        self, topic: str, timeout: float = 5.0, predicate: Optional[Callable] = None
    ):
        """Block until a message on ``topic`` satisfying ``predicate``
        arrives, or the timeout/stop fires.

        ``timeout=float("inf")`` is the convention for "wait forever"
        (e.g. a user-decision dialog): no TimeoutError is ever raised
        and the protocol's stop_event becomes the only cancellation
        path.

        Returns the payload. Raises:
          * ``KeyError`` if ``topic`` was not declared in any handler's
            ``wait_for_topics`` (the executor would not have opened a
            mailbox; waiting would block forever).
          * ``TimeoutError`` after ``timeout`` seconds.
          * ``AbortError`` if the protocol's stop_event fires.
        """
        try:
            box = self._mailboxes[topic]
        except KeyError:
            raise KeyError(
                f"wait_for({topic!r}) called but topic not in any handler's "
                f"wait_for_topics; declare it on the IColumnHandler."
            )
        # An ack-wait is a pause in the protocol for TIMING purposes: freeze the
        # status timers (step / phase / protocol) while blocked, then thaw. This
        # runs on the executor's worker thread; setting the Traits event drives
        # the status controller synchronously. Skipped headless (signals None).
        # try/finally keeps the freeze balanced across TimeoutError / AbortError.
        signals = self.protocol.signals
        wait = (box.column_name or topic, timeout)
        if signals is not None:
            signals.ack_wait_started = wait
        try:
            return box.drain_one(
                predicate=predicate,
                timeout=timeout,
                stop_event=self.protocol.stop_event,
            )
        except TimeoutError:
            # Re-raise naming the topic + likely cause so the protocol-error
            # dialog says WHAT we were waiting for, not just "timed out".
            raise TimeoutError(
                f"Timed out after {timeout}s waiting for a reply on "
                f"{topic!r}. No matching message arrived — the hardware or "
                f"backend responder for this topic may be disconnected, not "
                f"running, or slower than the timeout."
            ) from None
        finally:
            if signals is not None:
                signals.ack_wait_finished = wait

    def wait(self, *args, **kwargs):
        return self.protocol.wait(*args, **kwargs)

    def sleep(self, *args, **kwargs):
        return self.protocol.sleep(*args, **kwargs)

    def prompt_gui(self, *args, **kwargs):
        # Must return: ProtocolContext.prompt_gui hands back the dialog's
        # result, which step-level callers (e.g. volume-threshold recovery)
        # rely on. Without the return they always saw None.
        return self.protocol.prompt_gui(*args, **kwargs)
