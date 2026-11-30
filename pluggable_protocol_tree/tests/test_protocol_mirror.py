# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the protocol mirror: debounce, echo, revision, the input lock
deciding who is in charge, run gating, run requests and run state.

A portable and a joined laptop are wired back to back: what one publishes
the other receives at once, on this thread. The debounce timer is never
left to fire: tests drive ``_on_timer_timeout`` against a fake clock.
"""

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import Any, HasTraits, Instance, List, observe

# Microdrop package imports.
from pluggable_protocol_tree.builtins.duration_column import make_duration_column
from pluggable_protocol_tree.builtins.id_column import make_id_column
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.builtins.type_column import make_type_column
from pluggable_protocol_tree.consts import (
    RUN_ACTION_START,
    RUN_REFUSED_DIFFERENT_PROTOCOL,
    RUN_REQUEST_PROTOCOL_WAIT_S,
    ProtocolTreeMirrorMessage,
    ProtocolTreeMirrorRequestMessage,
    ProtocolTreeRunRefusedMessage,
    ProtocolTreeRunRequestMessage,
    ProtocolTreeRunStateMessage,
)
from pluggable_protocol_tree.execution.executor import ProtocolExecutor
from pluggable_protocol_tree.models.protocol_mirror import (
    APPLY,
    LOCAL_EDIT_PENDING,
    NOT_IN_CHARGE,
    NOT_LOCK_HOLDER,
    OWN,
    SAME,
    SEND,
    ProtocolMirrorModel,
    decode_event_value,
    encode_event_value,
)
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.input_lock_watch import InputLockWatch
from pluggable_protocol_tree.services.protocol_history import ProtocolHistory
from pluggable_protocol_tree.services.protocol_mirror_controller import (
    ProtocolMirrorController,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)

LAPTOP_HOST = "laptop"


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class _FakeLockWatch(InputLockWatch):
    """The join keys as the test sets them; never touches Redis."""

    def start(self):
        pass

    def read_lock_host(self):
        return self.lock_host


class _TrackerWiring(HasTraits):
    """Feeds the manager's edit events to the state tracker, as the dock
    pane does."""

    manager = Instance(RowManager)

    tracker = Instance(PluggableProtocolStateTracker, ())

    @observe("manager:rows_changed")
    def _on_rows_changed(self, event):
        self.tracker.on_structure_changed(self.manager)

    @observe("manager:cell_changed")
    def _on_cell_changed(self, event):
        self.tracker.on_cell_changed(
            event.new["path"], event.new["col_id"], self.manager
        )


class _Recorder(HasTraits):
    """Records the manager's edit events, the executor's step_started and
    the mirror's run refusals."""

    manager = Instance(RowManager)

    executor = Instance(ProtocolExecutor)

    mirror = Instance(ProtocolMirrorController)

    edits = List()

    step_started = Any()

    refusals = List()

    @observe("manager:cell_changed, manager:rows_changed")
    def _on_edit(self, event):
        self.edits.append(event.name)

    @observe("executor:signals:step_started")
    def _on_step_started(self, event):
        self.step_started = event.new

    @observe("mirror:run_refused")
    def _on_run_refused(self, event):
        self.refusals.append(event.new)


class _Side:
    """One GUI's protocol tree with its mirror."""

    def __init__(self, clock, joined):
        self.manager = RowManager(
            columns=[
                make_type_column(),
                make_id_column(),
                make_name_column(),
                make_duration_column(),
            ]
        )
        self.wiring = _TrackerWiring(manager=self.manager)
        self.tracker = self.wiring.tracker
        self.history = ProtocolHistory(
            manager=self.manager, protocol_state_tracker=self.tracker
        )
        self.executor = ProtocolExecutor(row_manager=self.manager)
        self.recorder = _Recorder(manager=self.manager, executor=self.executor)
        self.policy = (True, True)
        self.sent = []
        self.run_requests = []
        self.retries = []
        self.peer = None
        self.mirror = ProtocolMirrorController(
            manager=self.manager,
            host=LAPTOP_HOST if joined else "portable",
            joined=lambda: joined,
            lock_watch=_FakeLockWatch(lease_host=LAPTOP_HOST),
            clock=clock,
            schedule=lambda callback, *args: callback(*args),
            schedule_after=lambda ms, callback, *args: self.retries.append(
                (callback, args)
            ),
            publish_mirror=self._deliver("mirror", ProtocolTreeMirrorMessage),
            publish_request=self._deliver("request", ProtocolTreeMirrorRequestMessage),
            publish_run_request=self._deliver("run", ProtocolTreeRunRequestMessage),
            publish_run_state=self._deliver("state", ProtocolTreeRunStateMessage),
            publish_run_refused=self._deliver("refused", ProtocolTreeRunRefusedMessage),
        )
        self.recorder.mirror = self.mirror
        self.mirror.attach(
            self.tracker,
            self.history,
            lambda: self.policy,
            self.executor,
            self.run_requests.append,
        )

    def _deliver(self, kind, message_class):
        def publish(payload):
            message = message_class.model_validate(payload).model_dump_json()
            self.sent.append((kind, payload))

            if self.peer is None:
                return

            receive = {
                "mirror": self.peer.mirror.receive_protocol,
                "request": self.peer.mirror.answer_request,
                "run": self.peer.mirror.receive_run_request,
                "state": self.peer.mirror.receive_run_state,
                "refused": self.peer.mirror.receive_run_refusal,
            }[kind]
            receive(message)

        return publish

    def hold_mirrors(self):
        """Keep this side's protocol mirrors from the peer; return them."""
        held = []
        self.mirror.publish_mirror = held.append

        return held

    def retry(self):
        """Run the oldest pending delayed callback."""
        callback, args = self.retries.pop(0)
        callback(*args)

    def sent_of(self, kind):
        return [payload for sent_kind, payload in self.sent if sent_kind == kind]

    def settle(self, clock):
        """Let the debounce run out."""
        clock.now += 1.0
        self.mirror._on_timer_timeout()

    def names(self):
        return [row.name for row in self.manager.iter_all_rows()]

    def durations(self):
        return [row.duration_s for row in self.manager.iter_all_rows()]


def _lock(pi, laptop, host):
    """Set the input lock holder on both sides ("" for unlocked)."""
    pi.mirror.lock_watch.lock_host = host
    laptop.mirror.lock_watch.lock_host = host


@pytest.fixture
def clock():
    return _Clock()


@pytest.fixture
def pair(qapp, clock):
    pi, laptop = _Side(clock, joined=False), _Side(clock, joined=True)
    pi.peer, laptop.peer = laptop, pi

    return pi, laptop


# --- model -------------------------------------------------------------------


def test_debounce_restarts_on_each_change_and_fires_once():
    model = ProtocolMirrorModel(debounce_s=0.5)

    model.note_change(0.0)
    model.note_change(0.4)

    assert not model.claim_due(0.8)
    assert model.claim_due(0.9)
    assert not model.claim_due(1.5)


def test_publish_verdicts():
    model = ProtocolMirrorModel()

    assert model.publish_verdict("r1", in_charge=False) == NOT_IN_CHARGE
    assert model.publish_verdict("r1", in_charge=True) == SEND

    model.shared_revision = "r1"

    assert model.publish_verdict("r1", in_charge=True) == SAME


def test_receive_verdicts():
    model = ProtocolMirrorModel()

    def mirror(origin, revision):
        return ProtocolTreeMirrorMessage(origin=origin, revision=revision, protocol="")

    assert model.receive_verdict(mirror(model.origin, "r2"), "r1", True, False) == OWN
    assert model.receive_verdict(mirror("x", "r2"), "r1", False, False) == (
        NOT_LOCK_HOLDER
    )
    assert model.receive_verdict(mirror("x", "r1"), "r1", True, False) == SAME
    assert model.receive_verdict(mirror("x", "r2"), "r1", True, False) == APPLY

    model.note_change(0.0)

    assert model.receive_verdict(mirror("x", "r2"), "r1", True, False) == APPLY
    assert model.receive_verdict(mirror("x", "r2"), "r1", True, True) == (
        LOCAL_EDIT_PENDING
    )


def test_apply_allowed_follows_the_run_lock():
    assert ProtocolMirrorModel.apply_allowed(True, True, False)
    assert ProtocolMirrorModel.apply_allowed(True, False, True)
    assert not ProtocolMirrorModel.apply_allowed(True, False, False)
    assert not ProtocolMirrorModel.apply_allowed(False, False, True)


def test_run_revisions_follow_the_last_protocol_taken():
    model = ProtocolMirrorModel()

    assert model.run_revision("mine") == "mine"
    assert model.shows("mine", "mine")
    assert not model.shows("", "mine")
    assert not model.shows("theirs", "mine")

    model.note_matched("theirs", "mine")

    assert model.run_revision("mine") == "theirs"
    assert model.run_revision("edited") == "edited"
    assert model.shows("theirs", "mine")
    assert not model.shows("theirs", "edited")


def test_event_values_round_trip_with_rows_by_uuid(qapp):
    manager = RowManager(columns=[make_type_column(), make_name_column()])
    manager.add_step(values={"name": "A"})
    row = manager.get_row((0,))
    encoded = encode_event_value((row, 1, 3))

    assert encoded == [{"row": row.uuid}, 1, 3]
    assert decode_event_value(encoded, manager.get_row_by_uuid) == (row, 1, 3)

    with pytest.raises(KeyError):
        decode_event_value({"row": "missing"}, manager.get_row_by_uuid)


# --- protocol: portable in charge (unlocked) -------------------------------


def test_portable_edits_reach_the_laptop_without_an_echo(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.manager.add_step(values={"name": "B"})

    assert pi.sent_of("mirror") == []

    pi.settle(clock)

    assert len(pi.sent_of("mirror")) == 1
    assert laptop.names() == ["A", "B"]
    assert laptop.mirror.model.due_at is None
    assert laptop.sent == []


def test_an_applied_mirror_records_no_undo_and_leaves_the_laptop_clean(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.settle(clock)
    rows = list(laptop.manager.iter_all_rows())

    pi.manager.set_value((0,), "duration_s", 4.0)
    pi.settle(clock)

    assert laptop.durations() == [4.0]
    assert list(laptop.manager.iter_all_rows()) == rows
    assert laptop.history.undo_name == ""
    assert not laptop.tracker.is_modified


def test_a_revision_already_shown_changes_nothing(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.settle(clock)
    laptop.recorder.edits = []

    pi.mirror.publish_protocol(answer_to="someone")

    assert laptop.recorder.edits == []


def test_an_unchanged_protocol_is_not_sent_again(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.settle(clock)

    pi.manager.set_value((0,), "duration_s", 2.0)
    pi.manager.set_value((0,), "duration_s", 1.0)
    pi.settle(clock)

    assert len(pi.sent_of("mirror")) == 1


def test_the_portable_sends_nothing_while_nobody_is_joined(pair, clock):
    pi, laptop = pair
    pi.mirror.lock_watch.lease_host = ""
    pi.manager.add_step(values={"name": "A"})

    # Nothing is even armed, snapshotted or hashed.
    assert pi.mirror.model.due_at is None

    pi.settle(clock)

    assert pi.sent == []


def test_the_laptop_sends_no_edits_while_the_portable_is_in_charge(pair, clock):
    pi, laptop = pair
    laptop.manager.add_step(values={"name": "Laptop"})
    laptop.settle(clock)

    assert laptop.sent_of("mirror") == []
    assert pi.names() == []


def test_the_joined_laptop_asks_and_shows_the_portables_protocol(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "Pi step"})
    pi.tracker.protocol_name = "pi_protocol"
    laptop.manager.add_step(values={"name": "Laptop step"})

    laptop.mirror.request_protocol()

    assert laptop.names() == ["Pi step"]
    assert laptop.tracker.protocol_name == "pi_protocol"
    assert laptop.tracker.loaded_protocol_path == ""
    assert not laptop.tracker.is_modified


# --- protocol: laptop in charge (locked) -----------------------------------


def test_the_lock_holders_edits_apply_on_the_portable_and_echo_back(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.manager.add_step(values={"name": "A"})
    laptop.settle(clock)

    assert pi.names() == ["A"]
    # The portable sends back what it applied; the laptop shows it already.
    assert len(pi.sent_of("mirror")) == 1
    assert laptop.mirror.model.shared_revision == pi.mirror.model.shared_revision
    assert pi.history.undo_name == ""


def test_taking_the_lock_sends_nothing(pair, clock):
    pi, laptop = pair
    laptop.manager.add_step(values={"name": "Pending"})
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.settle(clock)

    assert laptop.sent_of("mirror") == []


def test_the_portable_refuses_a_protocol_from_a_computer_without_the_lock(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    pi.mirror.lock_watch.lock_host = "someone-else"
    laptop.manager.add_step(values={"name": "A"})
    laptop.settle(clock)

    assert pi.names() == []


def test_a_structural_change_waits_for_the_portables_run_to_end(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.manager.add_step(values={"name": "A"})
    laptop.settle(clock)
    pi.tracker.is_active = True
    pi.policy = (True, False)

    laptop.manager.add_step(values={"name": "B"})
    laptop.settle(clock)

    assert pi.names() == ["A"]
    assert pi.mirror.model.deferred is not None

    pi.policy = (True, True)
    pi.tracker.is_active = False

    assert pi.names() == ["A", "B"]
    assert pi.mirror.model.deferred is None


def _defer_a_structural_change(pi, laptop, clock):
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.manager.add_step(values={"name": "A"})
    laptop.settle(clock)
    pi.tracker.is_active = True
    pi.policy = (True, False)

    laptop.manager.add_step(values={"name": "B"})
    laptop.settle(clock)
    pi.policy = (True, True)


def test_a_deferred_protocol_is_dropped_when_the_lock_changes_hands(pair, clock):
    pi, laptop = pair
    _defer_a_structural_change(pi, laptop, clock)

    pi.mirror.lock_watch.lock_host = ""

    assert pi.mirror.model.deferred is None

    pi.tracker.is_active = False

    assert pi.names() == ["A"]


def test_a_deferred_protocol_needs_the_lock_when_the_run_ends(pair, clock, monkeypatch):
    pi, laptop = pair
    _defer_a_structural_change(pi, laptop, clock)

    # Overridden on the touchscreen; the poll has not seen it yet.
    monkeypatch.setattr(pi.mirror.lock_watch, "read_lock_host", lambda: "")
    pi.tracker.is_active = False

    assert pi.names() == ["A"]


def test_a_cell_edit_applies_mid_run_when_the_portable_allows_it(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.manager.add_step(values={"name": "A"})
    laptop.settle(clock)
    pi.tracker.is_active = True
    pi.policy = (True, False)

    laptop.manager.set_value((0,), "duration_s", 3.0)
    laptop.settle(clock)

    assert pi.durations() == [3.0]


def test_the_laptop_keeps_a_pending_edit_over_an_older_portable_state(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.manager.add_step(values={"name": "A"})
    laptop.settle(clock)

    laptop.manager.set_value((0,), "duration_s", 7.0)
    pi.mirror.publish_protocol(force=True)

    assert laptop.durations() == [7.0]


# --- run control and run state ---------------------------------------------


def test_run_requests_go_only_from_the_lock_holder_to_the_portable(pair):
    pi, laptop = pair
    laptop.mirror.forward_run_action(RUN_ACTION_START, repeats=2)

    assert laptop.sent_of("run") == []

    _lock(pi, laptop, LAPTOP_HOST)
    laptop.mirror.forward_run_action(RUN_ACTION_START, repeats=2)

    assert [r.action for r in pi.run_requests] == [RUN_ACTION_START]
    assert pi.run_requests[0].repeats == 2

    pi.mirror.lock_watch.lock_host = "someone-else"
    laptop.mirror.forward_run_action(RUN_ACTION_START)

    assert len(pi.run_requests) == 1


def test_run_sends_an_edit_still_in_its_debounce_first(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.manager.add_step(values={"name": "A"})

    laptop.mirror.forward_run_action(RUN_ACTION_START)

    assert laptop.mirror.model.due_at is None
    assert pi.names() == ["A"]
    assert [r.action for r in pi.run_requests] == [RUN_ACTION_START]
    assert pi.run_requests[0].revision == pi.mirror.model.shared_revision


def test_the_portable_waits_for_the_protocol_a_run_was_pressed_on(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    held = laptop.hold_mirrors()
    laptop.manager.add_step(values={"name": "A"})

    laptop.mirror.forward_run_action(RUN_ACTION_START)

    assert pi.run_requests == []
    assert len(pi.retries) == 1

    pi.mirror.receive_protocol(
        ProtocolTreeMirrorMessage.model_validate(held[0]).model_dump_json()
    )
    pi.retry()

    assert pi.names() == ["A"]
    assert [r.action for r in pi.run_requests] == [RUN_ACTION_START]


def test_the_portable_refuses_a_run_on_a_protocol_it_does_not_show(pair, clock):
    pi, laptop = pair
    _lock(pi, laptop, LAPTOP_HOST)
    laptop.hold_mirrors()
    laptop.manager.add_step(values={"name": "A"})

    laptop.mirror.forward_run_action(RUN_ACTION_START)
    clock.now += RUN_REQUEST_PROTOCOL_WAIT_S + 0.1
    pi.retry()

    assert pi.run_requests == []
    assert pi.retries == []
    assert laptop.recorder.refusals == [RUN_REFUSED_DIFFERENT_PROTOCOL]


def test_stop_ends_the_lock_watch(pair):
    pi, laptop = pair
    pi.mirror.model.note_change(0.0)

    pi.mirror.stop()

    assert pi.mirror.lock_watch._stopping.is_set()
    assert pi.mirror.model.due_at is None


def test_the_portables_run_events_replay_on_the_laptop(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.settle(clock)
    pi_row = pi.manager.get_row((0,))

    pi.executor.signals.step_started = (pi_row, 1, 1)

    row, index, total = laptop.recorder.step_started

    assert row is laptop.manager.get_row((0,))
    assert row.uuid == pi_row.uuid
    assert (index, total) == (1, 1)
    # Replayed events are never sent on.
    assert laptop.sent_of("state") == []
