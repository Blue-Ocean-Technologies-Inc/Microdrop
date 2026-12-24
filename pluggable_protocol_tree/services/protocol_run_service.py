# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Start, control and follow protocol runs from outside the protocol pane.

Built by the plugin at start and attached by the dock pane, so a caller such
as an MCP tool never touches the pane. A start goes through the pane's own
run start, pre-flight check included. The PUBLISHED_RUN_EVENTS of every run go
out on PROTOCOL_TREE_RUN_EVENT, whether or not a laptop is joined.
"""

# Enthought library imports.
from traits.api import Callable, HasTraits, Instance, observe

# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    PUBLISHED_RUN_EVENTS,
    RUN_ACTION_STOP,
    protocol_tree_run_event_publisher,
)
from pluggable_protocol_tree.models.protocol_mirror import protocol_revision
from pluggable_protocol_tree.models.protocol_run_state import (
    ENDED_RUN_STATES,
    RUN_STATE_FINISHING,
)
from pluggable_protocol_tree.services.protocol_history import snapshot_protocol
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Why a request was refused, as the caller reads it.
REFUSED_NO_PANE = "no protocol pane is up in this MicroDrop"
REFUSED_RUN_ACTIVE = "a run is already in progress"
REFUSED_FINISHING = (
    "the previous run is still finishing: its end-of-run dialogs may be waiting "
    "for the operator"
)
REFUSED_AWAITING_OPERATOR = (
    "the run is waiting for the operator, who must answer on the MicroDrop screen"
)
REFUSED_NO_RUN = "no run is in progress"
REFUSED_NO_PROTOCOL = "no protocol: the tree has no steps to run"
REFUSED_NOT_PAUSED = "the run is not paused"
REFUSED_JOINED = (
    "this MicroDrop is joined to a portable, which runs the protocol: "
    "ask the portable's MicroDrop"
)
REFUSED_NOT_IN_CHARGE = "a computer joined to this portable holds its input lock"
REFUSED_PORTABLE_IN_CHARGE = "the portable this MicroDrop is joined to is in control"

#: What a stop forwarded from a joined laptop answers under ``forwarded``.
STOP_FORWARDED = (
    "the stop was sent to the portable and is unconfirmed: check there, or poll "
    "the run state"
)


def describe_preflight(report):
    """Return a ``PreflightReport``'s verdict and problems, JSON-ready."""
    return {
        "overall": report.overall,
        "summary": report.summary,
        "can_run_anyway": report.overall == "warn",
        "findings": [
            {
                "id": check.id,
                "label": check.label,
                "status": check.status,
                "problem": check.problem,
                "detail": check.detail,
                "explanation": check.tooltip,
            }
            for check in report.problems()
        ],
    }


class ProtocolRunService(HasTraits):
    """What the rest of the app may do with a protocol run."""

    #: Follows the run and holds the executor; None until a pane attaches.
    tracker = Instance(PluggableProtocolStateTracker)

    #: Knows which side of a join is in charge; None in a standalone pane.
    mirror = Instance(
        "pluggable_protocol_tree.services.protocol_mirror_controller."
        "ProtocolMirrorController"
    )

    #: The pane's gated start: ``start_run(preview_mode, anyway)`` returns
    #: whether the run started; preview_mode None follows the operator's
    #: checkbox. GUI thread.
    start_run = Callable()

    #: Whether the pane still has a run starting, running or being torn down.
    run_busy = Callable()

    #: Returns the ``PreflightReport`` of the last gated start.
    preflight_report = Callable()

    #: Send a PROTOCOL_TREE_RUN_EVENT payload; overridable in tests.
    publish_event = Callable()

    #: Whether this process joined a portable's MicroDrop; overridable in tests.
    joined = Callable(is_joined_remote)

    def _publish_event_default(self):
        return protocol_tree_run_event_publisher.publish

    def attach(self, tracker, start_run, run_busy, preflight_report):
        """Bind the pane's collaborators; runs are followed from here on."""
        self.trait_set(
            tracker=tracker,
            start_run=start_run,
            run_busy=run_busy,
            preflight_report=preflight_report,
        )

    def detach(self, tracker):
        """Let go of the pane that attached ``tracker``, as it goes away; a
        pane attached since stays."""
        if self.tracker is tracker:
            self.trait_set(
                tracker=None, start_run=None, run_busy=None, preflight_report=None
            )

    def _attached_tracker(self):
        """Return the pane's tracker; raise RuntimeError while no pane is up."""
        tracker = self.tracker

        if tracker is None:
            raise RuntimeError(REFUSED_NO_PANE)

        return tracker

    # ------------------------------------------------------- run controls

    def start(self, preview_mode=None, run_anyway=False, expected_revision=None):
        """Start a run through the pane's own start (GUI thread).

        ``preview_mode`` None follows the operator's Preview Mode checkbox.
        Return ``{"started": True, "run_id"}``, or ``{"started": False}``
        with the ``preflight`` findings that held it back or why it was
        ``refused``.
        """
        tracker = self._attached_tracker()
        refusal = self._start_refusal(tracker, expected_revision)

        if refusal:
            logger.info(f"Requested protocol run refused: {refusal}")

            return {"started": False, "refused": refusal}

        if self.start_run(preview_mode, run_anyway):
            return {"started": True, "run_id": tracker.executor.run_id}

        return {
            "started": False,
            "preflight": describe_preflight(self.preflight_report()),
        }

    def pause(self):
        """Pause the run (GUI thread) and return the run state."""
        tracker = self._attached_tracker()

        # Held so that no prompt opens between the check and the pause.
        with tracker.run.lock:
            refusal = self._local_run_refusal(tracker)

            if not refusal and not tracker.executor.pause_event.is_set():
                tracker.executor.pause()

        return self._control_result(refusal)

    def resume(self):
        """Resume a paused run (GUI thread) and return the run state.

        Never while the operator is being asked something: a resume would
        answer the prompt for them.
        """
        tracker = self._attached_tracker()

        # Held so that no prompt opens between the check and the resume.
        with tracker.run.lock:
            refusal = self._local_run_refusal(tracker)

            if not refusal and not tracker.executor.pause_event.is_set():
                refusal = REFUSED_NOT_PAUSED

            if not refusal:
                tracker.executor.resume()

        return self._control_result(refusal)

    def stop(self, wait_s=0.0):
        """Stop the run and return the run state, up to ``wait_s`` later.

        Safe on any thread, so a busy GUI cannot hold a stop back; wait only
        off the GUI thread. Allowed while a joined laptop holds the input
        lock, and forwarded from that laptop, which adds ``forwarded``.
        """
        tracker = self._attached_tracker()

        if self.joined():
            return self._forward_stop(tracker)

        if not self._run_in_progress(tracker):
            return self._control_result(REFUSED_NO_RUN)

        logger.info("Protocol stop requested")
        tracker.executor.stop()
        tracker.executor.wait(timeout=wait_s)

        return self._control_result()

    def _forward_stop(self, tracker):
        """Joined laptop: send the stop to the portable, which runs the run."""
        if self.mirror is None or not self.mirror.in_charge:
            return self._control_result(REFUSED_PORTABLE_IN_CHARGE)

        # Only a run seen to end is known to be over: a laptop that joined
        # mid-run still reads idle, and its stop must get through.
        if tracker.run.state in ENDED_RUN_STATES:
            return self._control_result(REFUSED_NO_RUN)

        self.mirror.forward_run_action(RUN_ACTION_STOP)

        return {**self._control_result(), "forwarded": STOP_FORWARDED}

    def run_state(self):
        """Return where the run stands (any thread)."""
        tracker = self._attached_tracker()
        state = tracker.run.snapshot()

        # The pane hears of a run's end after ``run`` does.
        if state["state"] in ENDED_RUN_STATES and (
            tracker.is_finishing or tracker.is_active
        ):
            state["state"] = RUN_STATE_FINISHING

        return state

    def _control_result(self, refusal=""):
        state = self.run_state()

        return {**state, "refused": refusal} if refusal else state

    def _run_in_progress(self, tracker):
        # The worker outlives the event that ends its run by a moment, and
        # the executor ignores a start until it is gone.
        return tracker.run.is_active or not tracker.executor.wait(timeout=0)

    def _side_refusal(self):
        """Why this side of a join may not drive the run, or ""."""
        if self.joined():
            return REFUSED_JOINED

        if self.mirror is not None and not self.mirror.in_charge:
            return REFUSED_NOT_IN_CHARGE

        return ""

    def _local_run_refusal(self, tracker):
        """Why the run may be neither paused nor resumed from here, or ""."""
        refusal = self._side_refusal()

        if refusal:
            return refusal

        if not self._run_in_progress(tracker):
            return REFUSED_NO_RUN

        prompts = tracker.run.operator_prompts

        if prompts:
            return f"{REFUSED_AWAITING_OPERATOR}: {'; '.join(prompts)}"

        return ""

    def _start_refusal(self, tracker, expected_revision):
        refusal = self._side_refusal()

        if refusal:
            return refusal

        if self._run_in_progress(tracker):
            return REFUSED_RUN_ACTIVE

        if tracker.is_finishing:
            return REFUSED_FINISHING

        if self.run_busy():
            return REFUSED_RUN_ACTIVE

        manager = tracker.executor.row_manager

        if next(manager.iter_execution_steps(), None) is None:
            return REFUSED_NO_PROTOCOL

        if expected_revision is None:
            return ""

        revision = protocol_revision(snapshot_protocol(manager))

        if revision == expected_revision:
            return ""

        return (
            f"revision mismatch: the live protocol is at {revision}, "
            f"not {expected_revision}"
        )

    # --------------------------------------------------------- run events

    @observe("tracker:run_event")
    def _publish_run_event(self, event):
        """Publish the executor event the tracker just took in (any thread)."""
        # A joined laptop replays events the portable already published.
        if event.new not in PUBLISHED_RUN_EVENTS or self.joined():
            return

        try:
            self.publish_event(
                {"event": event.new, **event.object.run.event_snapshot()}
            )

        # The run goes on whatever happens to its events.
        except Exception as e:
            logger.warning(f"Run event {event.new} not published: {e}")
