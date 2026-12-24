# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Where the protocol run stands, told from the executor's events.

Qt-free: the state tracker feeds it each event, on whichever thread set it."""

# Standard library imports.
import threading

# Enthought library imports.
from traits.api import (
    Bool,
    Dict,
    Enum,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Str,
    Union,
)

#: Where a run stands (``ProtocolRunState.state``). Warming: from the start
#: until the first step may begin. Awaiting operator: a prompt or decision
#: dialog holds the run until the operator answers it.
RUN_STATE_IDLE = "idle"
RUN_STATE_WARMING = "warming"
RUN_STATE_RUNNING = "running"
RUN_STATE_PAUSED = "paused"
RUN_STATE_AWAITING_OPERATOR = "awaiting_operator"
RUN_STATE_FINISHED = "finished"
RUN_STATE_STOPPED = "stopped"
RUN_STATE_FAILED = "failed"

ACTIVE_RUN_STATES = (
    RUN_STATE_WARMING,
    RUN_STATE_RUNNING,
    RUN_STATE_PAUSED,
    RUN_STATE_AWAITING_OPERATOR,
)
ENDED_RUN_STATES = (RUN_STATE_FINISHED, RUN_STATE_STOPPED, RUN_STATE_FAILED)

#: Reported in place of an ended state while the pane's end-of-run flow is
#: still going; never a ``ProtocolRunState.state``, as the run is over.
RUN_STATE_FINISHING = "finishing"

#: The state each event that ends a run leaves; also the run's outcome.
RUN_OUTCOMES = {
    "protocol_finished": RUN_STATE_FINISHED,
    "protocol_aborted": RUN_STATE_STOPPED,
    "protocol_error": RUN_STATE_FAILED,
}

#: Events that only occur during a run. A joined laptop replays the
#: portable's events, so its first one may be any of these.
RUN_UNDERWAY_EVENTS = (
    "protocol_wait_started",
    "protocol_started",
    "operator_wait_started",
    "step_started",
)


def ancestor_group_ids(row):
    """Return the uuids of the groups holding ``row``, outermost first."""
    group_ids = []
    group = row.parent

    # The parentless root is the protocol itself, not a group.
    while group is not None and group.parent is not None:
        group_ids.insert(0, group.uuid)
        group = group.parent

    return group_ids


class ProtocolRunState(HasTraits):
    """The run in progress or, between runs, the last one."""

    #: Where the run stands; idle until the first run.
    state = Enum(RUN_STATE_IDLE, *ACTIVE_RUN_STATES, *ENDED_RUN_STATES)

    #: The executor's id of the run; empty for one replayed from a portable.
    run_id = Str()

    #: The step last started, and the groups holding it, outermost first.
    step_id = Str()
    step_name = Str()
    group_ids = List(Str)

    #: The step's repeating ancestors and itself, outermost first, as
    #: ``{"name", "index", "total"}`` with a 1-based index.
    step_repetitions = List(Dict)

    #: Whole-protocol repetitions completed, and how many the run makes (None
    #: until the first completes).
    protocol_repetitions_completed = Int()
    protocol_repetitions_total = Union(None, Int)

    #: The step's phase as ``{"index", "total", "idle"}`` with a 1-based
    #: index, None in the idle phase; None before the step's first phase.
    phase = Union(None, Dict)

    #: How the last run to end did: one of the ``RUN_OUTCOMES`` values.
    last_outcome = Union(None, Enum(*RUN_OUTCOMES.values()))

    #: What the operator is being asked, oldest first: several columns may
    #: ask at once. The run awaits the operator while there is any.
    operator_prompts = List(Str)

    #: Guards the transitions: a pause comes from the GUI thread while the
    #: executor's worker may be ending the run. Hold it to check the state and
    #: act on it: a prompt opens only once it is released.
    lock = Instance(type(threading.RLock()), ())

    #: What the run goes back to once no prompt is open: paused, else warming
    #: up until its first step may start, else running.
    _paused = Bool(False)
    _warming = Bool(False)

    #: Whether a run is in progress, paused or warming up included.
    is_active = Property(Bool, observe="state")

    def _get_is_active(self):
        return self.state in ACTIVE_RUN_STATES

    def begin(self, run_id):
        """Start following run ``run_id``, warming up."""
        with self.lock:
            self.trait_set(
                state=RUN_STATE_WARMING,
                run_id=run_id,
                step_id="",
                step_name="",
                group_ids=[],
                step_repetitions=[],
                protocol_repetitions_completed=0,
                protocol_repetitions_total=None,
                phase=None,
                operator_prompts=[],
                _paused=False,
                _warming=True,
            )

    def apply(self, event_name, value):
        """Take in the ``ExecutorSignals`` event ``event_name``."""
        with self.lock:
            if event_name in RUN_OUTCOMES:
                outcome = RUN_OUTCOMES[event_name]
                self.trait_set(state=outcome, last_outcome=outcome, operator_prompts=[])

                return

            if not self.is_active:
                # The executor's pause() sets its event with no run too.
                if event_name not in RUN_UNDERWAY_EVENTS:
                    return

                self.begin("")

            self._apply_during_run(event_name, value)
            self._settle_state()

    def _apply_during_run(self, event_name, value):
        if event_name == "protocol_paused":
            self._paused = True

        elif event_name == "protocol_resumed":
            self._paused = False

        elif event_name == "operator_wait_started":
            self.operator_prompts.append(value)

        elif event_name == "operator_wait_finished":
            # A laptop joining mid-prompt never saw it start.
            if value in self.operator_prompts:
                self.operator_prompts.remove(value)

        elif event_name == "protocol_started":
            self._warming = False

        elif event_name == "step_repetition":
            self.step_repetitions = [
                {"name": name, "index": index, "total": total}
                for name, index, total in value
            ]

        elif event_name == "step_started":
            row = value[0]
            self.trait_set(
                _warming=False,
                step_id=row.uuid,
                step_name=row.name,
                group_ids=ancestor_group_ids(row),
                phase=None,
            )

        elif event_name in ("phase_started", "dyn_phase_started"):
            index, total, _duration_s = value
            self.phase = {"index": index, "total": total, "idle": False}

        elif event_name == "dyn_idle_entered":
            self.phase = {"index": None, "total": int(value), "idle": True}

        elif event_name == "protocol_repetition_finished":
            completed, total = value
            self.trait_set(
                protocol_repetitions_completed=completed,
                protocol_repetitions_total=total,
            )

    def _settle_state(self):
        if self.operator_prompts:
            self.state = RUN_STATE_AWAITING_OPERATOR

        elif self._paused:
            self.state = RUN_STATE_PAUSED

        elif self._warming:
            self.state = RUN_STATE_WARMING

        else:
            self.state = RUN_STATE_RUNNING

    def repetition(self):
        """Return the run's repetitions as ``ProtocolRunRepetition`` data."""
        return {
            "steps": [dict(entry) for entry in self.step_repetitions],
            "protocol_completed": self.protocol_repetitions_completed,
            "protocol_total": self.protocol_repetitions_total,
        }

    def snapshot(self):
        """Return the whole state, JSON-ready."""
        with self.lock:
            return {
                "state": self.state,
                "run_id": self.run_id,
                "step_id": self.step_id,
                "step_name": self.step_name,
                "repetition": self.repetition(),
                "phase": None if self.phase is None else dict(self.phase),
                "operator_prompts": list(self.operator_prompts),
                "last_outcome": self.last_outcome,
            }

    def event_snapshot(self):
        """Return the fields each ``ProtocolRunEventMessage`` carries."""
        with self.lock:
            return {
                "run_id": self.run_id,
                "step_id": self.step_id,
                "group_ids": list(self.group_ids),
                "repetition": self.repetition(),
                "operator_prompts": list(self.operator_prompts),
            }
