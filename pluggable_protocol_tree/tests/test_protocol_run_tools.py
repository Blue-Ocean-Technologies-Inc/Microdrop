# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the protocol run tools, the service under them, the run state
they report and the always-on run events."""

# Standard library imports.
import threading
from types import SimpleNamespace

# Third-party imports.
import pytest
from pydantic import ValidationError

# Enthought library imports.
from traits.api import List

# Microdrop package imports.
from pluggable_protocol_tree.builtins.id_column import make_id_column
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.builtins.type_column import make_type_column
from pluggable_protocol_tree.consts import (
    MIRRORED_EXECUTOR_EVENTS,
    PKG,
    PROTOCOL_TREE_RUN_EVENT,
    PUBLISHED_RUN_EVENTS,
    RUN_ACTION_STOP,
    ProtocolRunEventMessage,
    protocol_tree_run_event_publisher,
)
from pluggable_protocol_tree.execution.executor import ProtocolExecutor
from pluggable_protocol_tree.execution.step_context import ProtocolContext
from pluggable_protocol_tree.mcp import run_tools
from pluggable_protocol_tree.models.protocol_mirror import protocol_revision
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.plugin import PluggableProtocolTreePlugin
from pluggable_protocol_tree.preflight.models import PreflightCheck, PreflightReport
from pluggable_protocol_tree.services.input_lock_watch import InputLockWatch
from pluggable_protocol_tree.services.protocol_history import snapshot_protocol
from pluggable_protocol_tree.services.protocol_mirror_controller import (
    ProtocolMirrorController,
)
from pluggable_protocol_tree.services.protocol_run_service import (
    REFUSED_AWAITING_OPERATOR,
    REFUSED_FINISHING,
    REFUSED_JOINED,
    REFUSED_NO_PANE,
    REFUSED_NO_PROTOCOL,
    REFUSED_NO_RUN,
    REFUSED_NOT_IN_CHARGE,
    REFUSED_NOT_PAUSED,
    REFUSED_RUN_ACTIVE,
    STOP_FORWARDED,
    ProtocolRunService,
)
from pluggable_protocol_tree.services.protocol_state_tracker import (
    PluggableProtocolStateTracker,
)

# Microdrop utils imports.
from microdrop_utils.mcp_contract import TIER_LIVE, TIER_READONLY


class _Executor(ProtocolExecutor):
    """An executor whose worker never runs; records the control calls."""

    calls = List()

    def start(self, **kwargs):
        self.calls.append(("start", kwargs))
        self.pause_event.clear()
        self.run_id = f"run-{len(self.calls)}"

    def pause(self):
        self.calls.append("pause")
        super().pause()

    def resume(self):
        self.calls.append("resume")
        super().resume()

    def stop(self):
        self.calls.append("stop")
        super().stop()


class _IdleExecutor(ProtocolExecutor):
    """An executor whose worker thread ends at once."""

    def run(self):
        pass


class _Pane:
    """The dock pane's part of a start: a gate with a settable verdict."""

    def __init__(self, executor):
        self.executor = executor
        self.report = PreflightReport()
        self.busy = False
        self.requested_previews = []

    def start_run(self, preview_mode, anyway):
        self.requested_previews.append(preview_mode)
        verdict = self.report.overall

        if verdict == "fail" or (verdict == "warn" and not anyway):
            return False

        self.executor.start(preview_mode=preview_mode)

        return True


class _Rig:
    """The run service attached to fakes, behind an MCP tool context."""

    def __init__(self, joined=False, mirror=None):
        self.manager = RowManager(
            columns=[make_type_column(), make_id_column(), make_name_column()]
        )
        self.group_path = self.manager.add_group(name="Wash")
        self.manager.add_step(parent_path=self.group_path, values={"name": "Rinse"})
        self.group = self.manager.get_row(self.group_path)
        self.step = self.group.children[0]

        self.executor = _Executor(row_manager=self.manager)
        self.signals = self.executor.signals
        self.pane = _Pane(self.executor)
        self.tracker = PluggableProtocolStateTracker(executor=self.executor)
        self.events = []
        self.service = ProtocolRunService(
            joined=lambda: joined, mirror=mirror, publish_event=self.events.append
        )
        self.service.attach(
            self.tracker,
            start_run=self.pane.start_run,
            run_busy=lambda: self.pane.busy,
            preflight_report=lambda: self.pane.report,
        )

        self.gui_calls = 0
        plugins = {f"{PKG}.plugin": SimpleNamespace(run_service=self.service)}
        self.ctx = SimpleNamespace(
            application=SimpleNamespace(get_plugin=plugins.get),
            run_on_gui=self._run_on_gui,
        )

    def _run_on_gui(self, fn, timeout_s=None):
        self.gui_calls += 1

        return fn()

    def run(self, **arguments):
        return run_tools.run_protocol(self.ctx, run_tools.RunProtocolArgs(**arguments))

    def control(self, action):
        args = run_tools.ControlProtocolRunArgs(action=action)

        return run_tools.control_protocol_run(self.ctx, args)

    def state(self):
        return run_tools.get_protocol_run_state(self.ctx, None)


def _mirror(host, lock_host, joined=False):
    """A mirror whose input lock ``lock_host`` holds; never touches Redis."""
    return ProtocolMirrorController(
        host=host,
        joined=lambda: joined,
        lock_watch=InputLockWatch(lock_host=lock_host),
    )


@pytest.fixture
def rig():
    return _Rig()


# --- contribution -------------------------------------------------------


def test_the_plugin_contributes_the_run_tools_with_their_tiers():
    definitions = PluggableProtocolTreePlugin().mcp_tools

    assert {tool.name: tool.tier for tool in definitions} == {
        "run_protocol": TIER_LIVE,
        "control_protocol_run": TIER_LIVE,
        "stop_protocol_run": TIER_READONLY,
        "get_protocol_run_state": TIER_READONLY,
    }
    assert not any(tool.jobs_allowed for tool in definitions)


def test_the_stop_tool_declares_nothing_that_could_block_it():
    tool = run_tools.stop_protocol_run.mcp_tool_definition

    assert (tool.requires, tool.on_gui, tool.cancel) == ((), False, None)
    assert tool.annotations["readOnlyHint"] is False


def test_the_tools_say_so_once_the_pane_is_gone(rig):
    rig.service.detach(PluggableProtocolStateTracker())

    assert rig.state()["state"] == "idle"

    rig.service.detach(rig.tracker)

    for call in (rig.run, rig.state, lambda: rig.control("stop")):
        with pytest.raises(RuntimeError, match=REFUSED_NO_PANE):
            call()


def test_an_unknown_action_is_rejected():
    with pytest.raises(ValidationError):
        run_tools.ControlProtocolRunArgs(action="seek")


# --- run_protocol -------------------------------------------------------


def test_run_starts_through_the_panes_start_on_the_gui_thread(rig):
    result = rig.run(preview_mode=True)

    assert result == {"started": True, "run_id": rig.executor.run_id}
    assert rig.executor.calls == [("start", {"preview_mode": True})]
    assert rig.gui_calls == 1
    assert rig.state()["state"] == "warming"


@pytest.mark.parametrize(
    "arguments, asked", [({}, None), ({"preview_mode": False}, False)]
)
def test_run_leaves_an_omitted_preview_mode_to_the_pane(rig, arguments, asked):
    rig.run(**arguments)

    assert rig.pane.requested_previews == [asked]


def test_run_checks_the_expected_revision(rig):
    refused = rig.run(expected_revision="stale")

    assert refused["started"] is False
    assert "revision mismatch" in refused["refused"]
    assert rig.executor.calls == []

    revision = protocol_revision(snapshot_protocol(rig.manager))

    assert rig.run(expected_revision=revision)["started"] is True


def test_run_is_refused_while_a_run_is_in_progress(rig):
    rig.run()

    assert rig.run() == {"started": False, "refused": REFUSED_RUN_ACTIVE}
    assert len(rig.executor.calls) == 1


def test_run_is_refused_until_the_pane_has_torn_the_last_run_down(rig):
    rig.pane.busy = True

    assert rig.run()["refused"] == REFUSED_RUN_ACTIVE


def test_run_is_refused_while_the_last_run_is_finishing(rig):
    rig.executor.start()
    rig.signals.protocol_finished = True
    rig.tracker.is_finishing = True

    state = rig.state()

    assert (state["state"], state["last_outcome"]) == ("finishing", "finished")
    assert rig.run() == {"started": False, "refused": REFUSED_FINISHING}

    rig.tracker.is_finishing = False

    assert rig.state()["state"] == "finished"
    assert rig.run()["started"] is True


def test_run_is_refused_without_steps(rig):
    rig.manager.remove([rig.group_path])

    assert rig.run()["refused"] == REFUSED_NO_PROTOCOL


def test_preflight_warnings_come_back_and_run_anyway_passes_them(rig):
    rig.pane.report.checks = [
        PreflightCheck(id="ok", status="pass"),
        PreflightCheck(
            id="dropbot",
            label="DropBot",
            status="warn",
            problem="Not connected",
            tooltip="Connect a DropBot",
        ),
    ]

    result = rig.run()

    assert result["started"] is False
    assert result["preflight"]["overall"] == "warn"
    assert result["preflight"]["can_run_anyway"] is True
    assert result["preflight"]["findings"] == [
        {
            "id": "dropbot",
            "label": "DropBot",
            "status": "warn",
            "problem": "Not connected",
            "detail": "",
            "explanation": "Connect a DropBot",
        }
    ]
    assert rig.executor.calls == []
    assert rig.run(run_anyway=True)["started"] is True


def test_a_preflight_failure_blocks_even_run_anyway(rig):
    rig.pane.report.checks = [PreflightCheck(id="steps", status="fail")]

    result = rig.run(run_anyway=True)

    assert result["started"] is False
    assert result["preflight"]["can_run_anyway"] is False


def test_a_joined_laptop_does_not_start_the_portables_run():
    rig = _Rig(joined=True)

    assert rig.run()["refused"] == REFUSED_JOINED


def test_a_portable_locked_by_a_laptop_only_takes_a_stop(qapp):
    rig = _Rig(mirror=_mirror("portable", lock_host="laptop"))

    assert rig.run()["refused"] == REFUSED_NOT_IN_CHARGE

    rig.executor.start()

    assert rig.control("pause")["refused"] == REFUSED_NOT_IN_CHARGE
    assert "refused" not in rig.control("stop")
    assert rig.executor.calls[-1] == "stop"


# --- control_protocol_run, stop_protocol_run ----------------------------


def test_control_actions_map_to_the_executor(rig):
    rig.run()
    rig.signals.protocol_started = True

    assert rig.control("pause")["state"] == "paused"
    assert rig.control("resume")["state"] == "running"
    assert "refused" not in rig.control("stop")
    assert rig.executor.calls[1:] == ["pause", "resume", "stop"]


def test_control_is_refused_without_a_run(rig):
    for action in ("pause", "resume", "stop"):
        result = rig.control(action)

        assert (result["state"], result["refused"]) == ("idle", REFUSED_NO_RUN)

    assert rig.executor.calls == []


def test_resume_is_refused_unless_paused(rig):
    rig.run()

    assert rig.control("resume")["refused"] == REFUSED_NOT_PAUSED


def test_pause_and_resume_follow_the_pause_event(rig):
    """A pause only announced, as by a hook, is none a resume could end."""
    rig.run()
    rig.signals.protocol_paused = True

    assert rig.control("resume")["refused"] == REFUSED_NOT_PAUSED

    rig.control("pause")

    assert rig.executor.pause_event.is_set()
    assert "refused" not in rig.control("resume")


@pytest.mark.parametrize("action", ["pause", "resume"])
def test_control_never_answers_an_operator_prompt(rig, action):
    rig.run()
    rig.signals.protocol_started = True
    rig.signals.operator_wait_started = "Load 100uL"
    rig.executor.pause()
    rig.executor.calls.clear()

    result = rig.control(action)

    assert result["state"] == "awaiting_operator"
    assert result["operator_prompts"] == ["Load 100uL"]
    assert result["refused"] == f"{REFUSED_AWAITING_OPERATOR}: Load 100uL"
    assert rig.executor.calls == []
    assert rig.executor.pause_event.is_set()

    rig.executor.resume()
    rig.signals.operator_wait_finished = "Load 100uL"

    assert rig.state()["state"] == "running"


def test_a_context_wait_is_the_operators_until_it_is_answered(rig):
    """The real wait behind every prompt, parked on a worker thread."""
    rig.run()
    rig.signals.protocol_started = True
    protocol = ProtocolContext(
        stop_event=rig.executor.stop_event,
        pause_event=rig.executor.pause_event,
        signals=rig.signals,
    )
    parked, answered = threading.Event(), threading.Event()
    rig.signals.observe(lambda event: parked.set(), "protocol_paused")
    worker = threading.Thread(
        target=protocol.wait, args=([answered],), kwargs={"prompt": "Load"}, daemon=True
    )
    worker.start()

    assert parked.wait(timeout=5)
    assert "refused" in rig.control("resume")
    assert rig.state()["state"] == "awaiting_operator"
    assert worker.is_alive()

    answered.set()
    worker.join(timeout=5)

    assert not worker.is_alive()
    assert rig.state()["state"] == "running"


def test_stop_is_allowed_while_the_operator_is_asked(rig):
    rig.run()
    rig.signals.operator_wait_started = "Load 100uL"

    assert "refused" not in rig.control("stop")
    assert rig.executor.calls[-1] == "stop"


def test_stop_never_goes_through_the_gui_thread(rig):
    rig.executor.start()

    run_tools.stop_protocol_run(rig.ctx, None)

    assert rig.executor.calls[-1] == "stop"
    assert rig.gui_calls == 0


def test_a_joined_laptop_in_charge_forwards_a_stop(qapp):
    sent = []
    mirror = _mirror("laptop", lock_host="laptop", joined=True)
    mirror.publish_run_request = sent.append
    rig = _Rig(joined=True, mirror=mirror)

    # Idle here may only mean the laptop joined mid-run: the stop goes out.
    assert rig.control("stop")["forwarded"] == STOP_FORWARDED

    rig.signals.step_started = (rig.step, 1, 1)

    assert rig.control("stop")["forwarded"] == STOP_FORWARDED
    assert [request["action"] for request in sent] == [RUN_ACTION_STOP] * 2

    rig.signals.protocol_aborted = True
    result = rig.control("stop")

    assert result["refused"] == REFUSED_NO_RUN
    assert "forwarded" not in result
    assert len(sent) == 2
    assert rig.executor.calls == []


# --- run state ----------------------------------------------------------


def test_the_run_state_follows_the_executors_signals(rig):
    assert rig.state()["state"] == "idle"

    rig.executor.start()

    assert rig.state()["state"] == "warming"

    rig.signals.protocol_wait_started = 1000
    rig.executor.pause()

    assert rig.state()["state"] == "paused"

    rig.executor.resume()

    assert rig.state()["state"] == "warming"

    rig.signals.protocol_wait_finished = True
    rig.signals.protocol_started = True
    rig.signals.step_repetition = (("Wash", 2, 3),)
    rig.signals.step_started = (rig.step, 1, 3)
    rig.signals.phase_started = (2, 5, 1.0)
    rig.signals.protocol_repetition_finished = (1, 4)

    assert rig.state() == {
        "state": "running",
        "run_id": rig.executor.run_id,
        "step_id": rig.step.uuid,
        "step_name": "Rinse",
        "repetition": {
            "steps": [{"name": "Wash", "index": 2, "total": 3}],
            "protocol_completed": 1,
            "protocol_total": 4,
        },
        "phase": {"index": 2, "total": 5, "idle": False},
        "operator_prompts": [],
        "last_outcome": None,
    }

    rig.signals.dyn_idle_entered = 4

    assert rig.state()["phase"] == {"index": None, "total": 4, "idle": True}


@pytest.mark.parametrize(
    "event, outcome",
    [
        ("protocol_finished", "finished"),
        ("protocol_aborted", "stopped"),
        ("protocol_error", "failed"),
    ],
)
def test_the_outcome_outlives_the_run(rig, event, outcome):
    rig.executor.start()
    rig.signals.protocol_started = True
    setattr(rig.signals, event, "boom")

    state = rig.state()

    assert (state["state"], state["last_outcome"]) == (outcome, outcome)

    rig.executor.start()

    state = rig.state()

    assert (state["state"], state["last_outcome"]) == ("warming", outcome)


def test_a_pause_during_warm_up_outlasts_it(rig):
    rig.executor.start()
    rig.executor.pause()
    rig.signals.protocol_started = True

    assert rig.state()["state"] == "paused"

    rig.executor.resume()

    assert rig.state()["state"] == "running"


def test_a_pause_without_a_run_changes_nothing(rig):
    rig.signals.protocol_paused = True

    assert rig.state()["state"] == "idle"


def test_a_laptop_joining_mid_run_follows_from_the_next_step():
    rig = _Rig(joined=True)

    rig.signals.step_started = (rig.step, 1, 1)

    state = rig.state()

    assert (state["state"], state["step_id"]) == ("running", rig.step.uuid)


def test_the_executor_gives_each_run_its_own_id(rig):
    executor = _IdleExecutor(row_manager=rig.manager)
    run_ids = set()

    for _ in range(2):
        executor.start()
        executor.wait()
        run_ids.add(executor.run_id)

    assert len(run_ids) == 2
    assert "" not in run_ids


# --- run events ---------------------------------------------------------

#: A value of the shape the executor sets, for the events that carry one.
_EVENT_VALUES = {
    "protocol_wait_started": 1000,
    "step_repetition": (("Wash", 1, 2),),
    "protocol_repetition_finished": (1, 2),
    "phase_started": (1, 2, 1.0),
    "phase_extended": 0.5,
    "dyn_phase_started": (1, 2, 1.0),
    "dyn_idle_entered": 2,
    "operator_wait_started": "Load 100uL",
    "operator_wait_finished": "Load 100uL",
    "protocol_error": "boom",
}


@pytest.mark.parametrize("name", PUBLISHED_RUN_EVENTS)
def test_each_published_event_goes_out_with_nobody_joined(rig, name):
    rig.executor.start()
    rig.signals.step_started = (rig.step, 1, 1)
    rig.events.clear()

    values = {
        "step_started": (rig.step, 1, 1),
        "step_finished": rig.step,
        **_EVENT_VALUES,
    }
    setattr(rig.signals, name, values.get(name, True))

    (payload,) = rig.events
    message = ProtocolRunEventMessage.model_validate(payload)

    assert message.event == name
    assert message.run_id == rig.executor.run_id
    assert message.step_id == rig.step.uuid
    assert message.group_ids == [rig.group.uuid]
    assert message.timestamp > 0
    assert message.operator_prompts == (
        ["Load 100uL"] if name == "operator_wait_started" else []
    )


@pytest.mark.parametrize(
    "name", sorted(set(MIRRORED_EXECUTOR_EVENTS) - set(PUBLISHED_RUN_EVENTS))
)
def test_phase_and_ack_wait_events_are_not_published(rig, name):
    rig.executor.start()
    setattr(rig.signals, name, _EVENT_VALUES.get(name, True))

    assert rig.events == []


def test_every_published_event_is_one_the_run_state_follows():
    assert set(PUBLISHED_RUN_EVENTS) <= set(MIRRORED_EXECUTOR_EVENTS)


def test_a_joined_laptop_does_not_republish_replayed_events():
    rig = _Rig(joined=True)

    rig.signals.protocol_started = True

    assert rig.events == []


def test_a_failed_publish_does_not_reach_the_executor(rig):
    def refuse(payload):
        raise ConnectionError("no Redis")

    rig.service.publish_event = refuse
    rig.executor.start()
    rig.signals.protocol_started = True

    assert rig.state()["state"] == "running"


def test_run_events_have_their_own_validated_topic():
    publisher = protocol_tree_run_event_publisher

    assert publisher.topic == PROTOCOL_TREE_RUN_EVENT
    assert publisher.validator_class is ProtocolRunEventMessage


def test_the_join_mirror_still_sends_run_state_only_under_a_lease(qapp, rig):
    sent = []
    mirror = _mirror("portable", lock_host="")
    mirror.trait_set(executor=rig.executor, publish_run_state=sent.append)

    rig.signals.protocol_paused = True

    assert sent == []

    mirror.lock_watch.lease_host = "laptop"
    rig.signals.protocol_paused = True

    assert sent == [
        {
            "origin": mirror.model.origin,
            "event": "protocol_paused",
            "payload": "true",
            "run_paths": None,
        }
    ]
