# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the protocol mirror: debounce, echo, revision and run gating.

Two trees are wired back to back: what one publishes the other receives at
once, on this thread. The debounce timer is never left to fire: tests drive
``_on_timer_timeout`` against a fake clock.
"""

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import HasTraits, Instance, List, observe

# Microdrop package imports.
from pluggable_protocol_tree.builtins.duration_column import make_duration_column
from pluggable_protocol_tree.builtins.id_column import make_id_column
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.builtins.type_column import make_type_column
from pluggable_protocol_tree.consts import (
    ProtocolTreeMirrorMessage,
    ProtocolTreeMirrorRequestMessage,
)
from pluggable_protocol_tree.models.protocol_mirror import (
    APPLY,
    AWAITING,
    DETACHED,
    OWN,
    SAME,
    SEND,
    ProtocolMirrorModel,
)
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services import protocol_mirror_controller
from pluggable_protocol_tree.services.protocol_history import ProtocolHistory
from pluggable_protocol_tree.services.protocol_mirror_controller import (
    ProtocolMirrorController,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)


class _Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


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


class _EditRecorder(HasTraits):
    """Records the manager's edit events."""

    manager = Instance(RowManager)

    events = List()

    @observe("manager:cell_changed, manager:rows_changed")
    def _on_edit(self, event):
        self.events.append(event.name)


class _Side:
    """One GUI's protocol tree with its mirror."""

    def __init__(self, clock):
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
        self.policy = (True, True)
        self.sent = []
        self.requests = []
        self.confirm_answer = True
        self.mirror = ProtocolMirrorController(
            manager=self.manager,
            clock=clock,
            schedule=lambda callback, *args: callback(*args),
            publish_mirror=self._publish,
            publish_request=self.requests.append,
            confirm_replace=lambda: self.confirm_answer,
        )
        self.mirror.attach(self.tracker, self.history, lambda: self.policy)
        self.peer = None

    def _publish(self, payload):
        message = ProtocolTreeMirrorMessage.model_validate(payload).model_dump_json()
        self.sent.append(payload)

        if self.peer is not None:
            self.peer.mirror.receive_protocol(message)

    def settle(self, clock):
        """Let the debounce run out."""
        clock.now += 1.0
        self.mirror._on_timer_timeout()

    def names(self):
        return [row.name for row in self.manager.iter_all_rows()]


@pytest.fixture
def clock():
    return _Clock()


@pytest.fixture
def pair(qapp, clock):
    pi, laptop = _Side(clock), _Side(clock)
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

    assert model.publish_verdict("r1", 0.0) == SEND

    model.shared_revision = "r1"

    assert model.publish_verdict("r1", 0.0) == SAME

    model.start_awaiting(0.0, timeout_s=10.0)

    assert model.publish_verdict("r2", 5.0) == AWAITING
    assert model.publish_verdict("r2", 11.0) == SEND

    model.detached = True

    assert model.publish_verdict("r2", 11.0) == DETACHED


def test_receive_verdicts():
    model = ProtocolMirrorModel()

    def mirror(origin, revision):
        return ProtocolTreeMirrorMessage(origin=origin, revision=revision, protocol="")

    assert model.receive_verdict(mirror(model.origin, "r2"), "r1") == OWN
    assert model.receive_verdict(mirror("other", "r1"), "r1") == SAME
    assert model.receive_verdict(mirror("other", "r2"), "r1") == APPLY


def test_apply_allowed_follows_the_run_lock():
    assert ProtocolMirrorModel.apply_allowed(True, True, False)
    assert ProtocolMirrorModel.apply_allowed(True, False, True)
    assert not ProtocolMirrorModel.apply_allowed(True, False, False)
    assert not ProtocolMirrorModel.apply_allowed(False, False, True)


# --- controller --------------------------------------------------------------


def test_an_edit_is_sent_once_settled_and_applied_without_an_echo(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.manager.add_step(values={"name": "B"})

    assert pi.sent == []

    pi.settle(clock)

    assert len(pi.sent) == 1
    assert laptop.names() == ["A", "B"]
    # Applying arms no send on the receiver: nothing goes back.
    assert laptop.mirror.model.due_at is None
    assert laptop.sent == []


def test_an_applied_mirror_records_no_undo_and_keeps_the_receiver_clean(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.settle(clock)

    pi.manager.set_value((0,), "duration_s", 4.0)
    pi.settle(clock)

    assert [row.duration_s for row in laptop.manager.iter_all_rows()] == [4.0]
    assert laptop.history.undo_name == ""
    assert not laptop.tracker.is_modified


def test_the_receiver_keeps_its_rows_and_skips_a_revision_it_shows(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.settle(clock)
    rows = list(laptop.manager.iter_all_rows())

    pi.manager.set_value((0,), "duration_s", 2.0)
    pi.settle(clock)

    assert list(laptop.manager.iter_all_rows()) == rows

    # The same revision again (an answer to a request) changes nothing.
    recorder = _EditRecorder(manager=laptop.manager)
    pi.mirror.publish_protocol(answer_to="someone")

    assert recorder.events == []


def test_an_unchanged_protocol_is_not_sent_again(pair, clock):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "A"})
    pi.settle(clock)

    pi.manager.set_value((0,), "duration_s", 2.0)
    pi.manager.set_value((0,), "duration_s", 1.0)
    pi.settle(clock)

    assert len(pi.sent) == 1


def test_a_structural_change_waits_for_the_receivers_run_to_end(pair, clock):
    pi, laptop = pair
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


def test_a_cell_edit_applies_mid_run_when_the_receiver_allows_it(pair, clock):
    pi, laptop = pair
    laptop.manager.add_step(values={"name": "A"})
    laptop.settle(clock)
    pi.tracker.is_active = True
    pi.policy = (True, False)

    laptop.manager.set_value((0,), "duration_s", 3.0)
    laptop.settle(clock)

    assert [row.duration_s for row in pi.manager.iter_all_rows()] == [3.0]


def test_the_joined_laptop_asks_and_shows_the_portables_protocol(
    pair, clock, monkeypatch
):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "Pi step"})
    pi.tracker.protocol_name = "pi_protocol"
    monkeypatch.setattr(protocol_mirror_controller, "is_joined_remote", lambda: True)

    laptop.mirror.request_protocol()

    # The Pi side answers (it is not joined in this process's eyes either,
    # so answer through the request handler with the joined check bypassed).
    request = ProtocolTreeMirrorRequestMessage.model_validate(laptop.requests[0])
    pi.mirror.publish_protocol(answer_to=request.origin)

    assert laptop.names() == ["Pi step"]
    assert laptop.tracker.protocol_name == "pi_protocol"
    assert laptop.tracker.loaded_protocol_path == ""
    assert not laptop.tracker.is_modified


def test_declining_the_answer_keeps_unsaved_edits_and_the_sides_apart(
    pair, clock, monkeypatch
):
    pi, laptop = pair
    pi.manager.add_step(values={"name": "Pi step"})
    laptop.manager.add_step(values={"name": "Laptop step"})
    laptop.confirm_answer = False
    monkeypatch.setattr(protocol_mirror_controller, "is_joined_remote", lambda: True)

    laptop.mirror.request_protocol()
    pi.mirror.publish_protocol(answer_to=laptop.mirror.model.origin)

    assert laptop.names() == ["Laptop step"]
    assert laptop.mirror.model.detached

    laptop.manager.set_value((0,), "duration_s", 5.0)
    laptop.settle(clock)

    assert laptop.sent == []


def test_a_joined_laptop_holds_its_edits_until_answered(pair, clock, monkeypatch):
    pi, laptop = pair
    monkeypatch.setattr(protocol_mirror_controller, "is_joined_remote", lambda: True)
    laptop.peer = None

    laptop.mirror.request_protocol()
    laptop.manager.add_step(values={"name": "Early"})
    laptop.settle(clock)

    assert laptop.sent == []
