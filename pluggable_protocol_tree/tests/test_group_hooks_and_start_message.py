# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the group hooks and the protocol's start message in the executor."""

# Standard library imports.
import threading
import time

# Third-party imports.
import pytest

# Microdrop package imports.
from pluggable_protocol_tree.builtins.name_column import make_name_column
from pluggable_protocol_tree.builtins.repetitions_column import (
    make_repetitions_column,
)
from pluggable_protocol_tree.execution.executor import ProtocolExecutor
from pluggable_protocol_tree.execution.group_boundaries import group_boundaries
from pluggable_protocol_tree.execution.listener import (
    next_message_event,
    route_to_active_step,
)
from pluggable_protocol_tree.models.column import BaseColumnHandler
from pluggable_protocol_tree.models.row_manager import RowManager


@pytest.fixture(autouse=True)
def no_broker(monkeypatch):
    monkeypatch.setattr(
        "pluggable_protocol_tree.execution.executor.warm_broker_connection",
        lambda: None,
    )


class _Recorder(BaseColumnHandler):
    """Logs the step and group hooks as "event name" strings."""

    def traits_init(self):
        self.log = []
        self.actions = {}

    def _record(self, entry, ctx):
        self.log.append(entry)
        self.actions.pop(entry, lambda ctx: None)(ctx)

    def on_group_start(self, row, ctx):
        self._record(f"start {row.name}", ctx)

    def on_group_end(self, row, ctx):
        self._record(f"end {row.name}", ctx)

    def on_step(self, row, ctx):
        self._record(f"step {row.name}", ctx.protocol)


def _nested_manager():
    """``A; Outer x2 [Inner x3 [B]; C]; Empty []``."""
    manager = RowManager(columns=[make_name_column(), make_repetitions_column()])
    manager.add_step(values={"name": "A"})
    outer = manager.add_group(name="Outer")
    inner = manager.add_group(outer, name="Inner")
    manager.add_step(inner, values={"name": "B"})
    manager.add_step(outer, values={"name": "C"})
    manager.add_group(name="Empty")
    manager.set_value(outer, "repetitions", 2)
    manager.set_value(inner, "repetitions", 3)

    return manager


def _executor(manager):
    recorder = _Recorder()

    return ProtocolExecutor(row_manager=manager, lifecycle_handlers=[recorder]), (
        recorder
    )


def _names(boundaries):
    return {
        index: [group.name for group in groups] for index, groups in boundaries.items()
    }


def test_group_boundaries_bracket_all_repetitions():
    starts, ends = group_boundaries(_nested_manager())

    # Frames: A, (B B B C) x2.
    assert _names(starts) == {1: ["Outer", "Inner"], 5: ["Inner"]}
    assert _names(ends) == {3: ["Inner"], 7: ["Inner"], 8: ["Outer"]}


def test_group_boundaries_order_groups_that_share_a_step():
    manager = RowManager(columns=[make_name_column()])
    outer = manager.add_group(name="Outer")
    inner = manager.add_group(outer, name="Inner")
    manager.add_step(inner)

    starts, ends = group_boundaries(manager)

    assert _names(starts) == {0: ["Outer", "Inner"]}
    assert _names(ends) == {0: ["Inner", "Outer"]}


def test_group_boundaries_of_a_scoped_run_skip_groups_outside_it():
    starts, ends = group_boundaries(_nested_manager(), [(1, 0)])

    assert _names(starts) == {0: ["Inner"]}
    assert _names(ends) == {2: ["Inner"]}


def test_executor_runs_group_hooks_once_around_the_repetitions():
    executor, recorder = _executor(_nested_manager())
    executor.run()

    one_pass = ["start Inner", *["step B"] * 3, "end Inner", "step C"]
    assert recorder.log == [
        "step A",
        "start Outer",
        *one_pass,
        *one_pass,
        "end Outer",
    ]


def test_stop_in_a_group_skips_its_end_hook():
    executor, recorder = _executor(_nested_manager())
    recorder.actions["step C"] = lambda ctx: ctx.stop_event.set()
    executor.run()

    assert recorder.log[-1] == "step C"
    assert "end Outer" not in recorder.log


def test_seek_raised_in_a_group_start_hook_redirects_before_the_group_runs():
    executor, recorder = _executor(_nested_manager())
    recorder.actions["start Outer"] = lambda ctx: ctx.cursor.request_seek((1, 1), 0)
    executor.run()

    assert recorder.log[:4] == ["step A", "start Outer", "start Inner", "step C"]


def test_start_message_holds_the_run_until_acknowledged():
    executor, recorder = _executor(_nested_manager())
    waiting = threading.Event()
    events = []

    for name in ("protocol_wait_started", "protocol_wait_finished", "protocol_started"):
        executor.signals.observe(lambda event: events.append(event.name), name)

    executor.signals.observe(lambda event: waiting.set(), "protocol_wait_elapsed")
    executor.start(start_message="Load the chip")

    assert waiting.wait(5)
    time.sleep(0.05)
    assert events == ["protocol_wait_started"]
    assert recorder.log == []

    executor.acknowledge_start()

    assert executor.wait(5)
    assert events[1:] == ["protocol_wait_finished", "protocol_started"]
    assert recorder.log[0] == "step A"


@pytest.mark.parametrize("answer", ["acknowledge_start", "stop"])
def test_the_start_message_hold_is_an_operator_wait(answer):
    executor, _ = _executor(_nested_manager())
    waiting = threading.Event()
    asked = []

    for name in ("operator_wait_started", "operator_wait_finished"):
        executor.signals.observe(
            lambda event: asked.append((event.name, event.new)), name
        )

    executor.signals.observe(lambda event: waiting.set(), "protocol_wait_elapsed")
    executor.start(start_message="Load the chip")

    assert waiting.wait(5)
    assert asked == [("operator_wait_started", "Load the chip")]

    getattr(executor, answer)()

    assert executor.wait(5)
    assert asked[1:] == [("operator_wait_finished", "Load the chip")]


def test_stop_releases_a_run_held_on_its_start_message():
    executor, recorder = _executor(_nested_manager())
    waiting = threading.Event()
    aborted = []
    executor.signals.observe(lambda event: waiting.set(), "protocol_wait_elapsed")
    executor.signals.observe(lambda event: aborted.append(True), "protocol_aborted")
    executor.start(start_message="Load the chip")

    assert waiting.wait(5)
    executor.stop()

    assert executor.wait(5)
    assert aborted == [True]
    assert recorder.log == []


def test_run_without_a_start_message_asks_for_no_acknowledgement():
    executor, recorder = _executor(_nested_manager())
    elapsed = []
    executor.signals.observe(
        lambda event: elapsed.append(True), "protocol_wait_elapsed"
    )
    executor.run()

    assert elapsed == []
    assert recorder.log


def test_seek_back_to_a_groups_first_step_does_not_start_it_again():
    manager = RowManager(columns=[make_name_column()])
    manager.add_step(values={"name": "A"})
    group = manager.add_group(name="G")
    manager.add_step(group, values={"name": "B"})
    manager.add_step(group, values={"name": "C"})
    executor, recorder = _executor(manager)
    recorder.actions["step C"] = lambda ctx: ctx.cursor.request_seek((1, 0), 0)
    executor.run()

    assert recorder.log == [
        "step A",
        "start G",
        "step B",
        "step C",
        "step B",
        "step C",
        "end G",
    ]


def test_seek_to_before_a_group_starts_it_again():
    executor, recorder = _executor(_nested_manager())
    recorder.actions["step C"] = lambda ctx: ctx.cursor.request_seek((0,), 0)
    executor.run()

    assert recorder.log.count("start Outer") == 2
    assert recorder.log.count("end Outer") == 1


def test_next_message_event_waits_for_its_payload():
    applied = next_message_event("electrodes/applied", "0")

    route_to_active_step("electrodes/applied", "3")
    assert not applied.is_set()

    route_to_active_step("electrodes/applied", "0")
    assert applied.is_set()
