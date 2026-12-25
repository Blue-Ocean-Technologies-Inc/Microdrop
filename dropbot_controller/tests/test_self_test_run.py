# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import json
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

# Third-party imports.
import numpy as np
import pytest

# Enthought library imports.
from traits.api import Any, Bool, List

# Microdrop package imports.
from dropbot_controller import dropbot_controller_base
from dropbot_controller.consts import (
    CHANGE_SETTINGS,
    DROPBOT_CHIP_INSERTED_KEY,
    DROPBOT_DISCONNECTED,
    HALT,
    REALTIME_MODE_UPDATED,
    SELF_TEST_ABORT,
    SELF_TEST_DISCONNECTED_ERROR,
    SELF_TEST_PREFLIGHT_READ,
    SELF_TEST_RUN,
    SET_REALTIME_MODE,
)
from dropbot_controller.services import dropbot_self_test_run_mixin_service as runner

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import TimestampedMessage


class _Signals:
    is_muted = False

    def signal(self, name):
        assert name == "shorts-detected"
        return self

    @contextmanager
    def muted(self):
        self.is_muted = True

        try:
            yield
        finally:
            self.is_muted = False


class _FakeProxy:
    def __init__(self):
        self.signals = _Signals()
        self.monitor = object()
        self.hv_output_enabled = True
        self.channels_off = False

    def turn_off_all_channels(self):
        self.channels_off = True

    def terminate(self):
        self.monitor = None


class _FakeBase(dropbot_controller_base.DropbotControllerBase):
    handler_calls = List()
    proxy = Any()
    realtime_mode = Bool()

    def traits_init(self):
        pass

    def on_change_settings_request(self, message):
        self.handler_calls.append(
            ("settings", json.loads(message), self._self_test_run_id)
        )

    def on_set_realtime_mode_request(self, message):
        self.handler_calls.append(("realtime", message))

    def on_halt_request(self, message):
        self.handler_calls.append(("halt", message))


class _Backend(runner.DropbotSelfTestRunMixinService, _FakeBase):
    pass


@pytest.fixture
def device(monkeypatch, tmp_path):
    monkeypatch.setattr(
        dropbot_controller_base, "mirror_dropbot_state", lambda state: None
    )
    monkeypatch.setattr(runner, "app_globals", {DROPBOT_CHIP_INSERTED_KEY: True})
    monkeypatch.setattr(runner, "get_current_experiment_directory", lambda: tmp_path)
    backend = _Backend(proxy=_FakeProxy(), dropbot_connection_active=True)
    calls = []
    events = []
    entered = threading.Event()
    release = threading.Event()

    def fake_test(name, proxy):
        assert proxy.signals is backend.proxy.signals
        assert proxy.signals.is_muted
        calls.append(name)
        entered.set()
        assert release.wait(5)
        # As a driver test's next step: switches the high voltage on.
        proxy.hv_output_enabled = True
        return {"shorts": []}

    def recorder(kind, validator):
        def record(payload):
            if kind == "finished" and not payload.get("refused_reason"):
                assert backend._self_test_run_id == ""
                assert not backend.proxy.signals.is_muted

            events.append((kind, validator.model_validate(payload).model_dump()))

        return SimpleNamespace(publish=record)

    for kind in ("progress", "result", "finished", "preflight"):
        attr = f"self_test_{kind}_publisher"
        validator = getattr(runner, attr).validator_class
        monkeypatch.setattr(runner, attr, recorder(kind, validator))

    monkeypatch.setattr(runner, "_call_hardware_test", fake_test)

    yield SimpleNamespace(
        backend=backend, calls=calls, events=events, entered=entered, release=release
    )

    release.set()
    backend.cleanup()


def _send(device, topic, payload, timestamp=1000):
    device.backend.listener_actor_routine(
        TimestampedMessage(json.dumps(payload), timestamp), topic
    )


def _start(device, run_id="one", tests=None, **kwargs):
    _send(
        device,
        SELF_TEST_RUN,
        {"run_id": run_id, "tests": tests or ["test_shorts", "test_i2c"], **kwargs},
    )
    assert device.entered.wait(5)


def _join(device):
    device.release.set()
    thread = device.backend._self_test_thread
    thread.join(5)
    assert not thread.is_alive()


def _finished(device, run_id):
    events = [(kind, data) for kind, data in device.events if data["run_id"] == run_id]
    assert [kind for kind, _ in events].count("finished") == 1
    assert events[-1][0] == "finished"
    return events[-1][1]


def test_second_run_refused_and_preflight_available(device):
    _start(device)
    _send(
        device, SELF_TEST_RUN, {"run_id": "two", "tests": ["test_shorts"]}, timestamp=1
    )
    _send(device, SELF_TEST_PREFLIGHT_READ, {})
    _join(device)

    assert _finished(device, "two")["refused_reason"]
    assert [kind for kind, data in device.events if data["run_id"] == "two"] == [
        "finished"
    ]
    preflight = next(data for kind, data in device.events if kind == "preflight")
    assert preflight == {
        "run_id": "one",
        "running": True,
        "realtime_mode": False,
        "chip_inserted": True,
        "error": "",
    }
    assert not _finished(device, "one")["cancelled"]


@pytest.mark.parametrize("abort_id", ["", "one"])
def test_abort_between_tests(device, abort_id):
    _start(device)
    _send(device, SELF_TEST_ABORT, {"run_id": "other"})
    assert not device.backend._self_test_cancel.is_set()
    _send(device, SELF_TEST_ABORT, {"run_id": abort_id})
    _join(device)

    assert device.calls == ["test_shorts"]
    assert [kind for kind, _ in device.events] == [
        "progress",
        "progress",
        "result",
        "progress",
        "finished",
    ]
    assert device.events[1][1]["phase"] == "choreography"
    assert "current test" in device.events[1][1]["text"]
    assert _finished(device, "one")["cancelled"]


def test_failed_test_reports_result_and_run_continues(device, monkeypatch):
    def hardware_test(name, proxy):
        if name == "test_shorts":
            raise OSError("measurement failed")

        device.entered.set()
        return {"i2c_scan": {32: {"name": "switching board"}}}

    monkeypatch.setattr(runner, "_call_hardware_test", hardware_test)
    _start(device)
    _join(device)

    assert [kind for kind, _ in device.events] == [
        "progress",
        "result",
        "progress",
        "progress",
        "result",
        "progress",
        "finished",
    ]
    errored, passed = [data for kind, data in device.events if kind == "result"]
    assert errored["error"] == "measurement failed"
    assert errored["verdict"] is None
    assert passed["result"] == {"i2c_scan": {"32": {"name": "switching board"}}}
    finished = _finished(device, "one")
    assert not finished["error"]
    assert finished["verdicts"] == {"test_shorts": None, "test_i2c": None}
    assert Path(passed["results_path"]).parent == Path(finished["directory"])
    assert json.loads(Path(passed["results_path"]).read_text()) == passed["result"]


def test_result_save_failure_leaves_path_empty(device, monkeypatch, tmp_path):
    blocked = tmp_path / "blocked"
    blocked.touch()
    monkeypatch.setattr(runner, "_results_directory", lambda: blocked)
    _start(device, tests=["test_shorts"])
    _join(device)

    result = next(data for kind, data in device.events if kind == "result")
    assert not result["results_path"]
    assert result["verdict"] is True
    assert not _finished(device, "one")["error"]


def test_worker_setup_failure_releases_claim_and_finishes(device, monkeypatch):
    def unavailable_signal(name):
        raise RuntimeError("signals unavailable")

    monkeypatch.setattr(device.backend.proxy.signals, "signal", unavailable_signal)
    _send(device, SELF_TEST_RUN, {"run_id": "one", "tests": ["test_shorts"]})
    _join(device)

    assert len(device.events) == 1
    assert _finished(device, "one")["error"] == "signals unavailable"


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        ({"tests": ["test_channels"]}, "test board"),
        ({"tests": ["unknown"]}, "unknown"),
        (
            {"tests": ["test_shorts"], "test_kwargs": {"test_shorts": {"n": 1}}},
            "test_kwargs",
        ),
        ({"tests": []}, "validation error"),
    ],
)
def test_invalid_run_only_publishes_finished(device, payload, reason):
    _send(device, SELF_TEST_RUN, {"run_id": "invalid", **payload})

    assert len(device.events) == 1
    assert reason in _finished(device, "invalid")["refused_reason"]
    assert device.backend._self_test_thread is None


@pytest.mark.parametrize("missing", ["connection", "proxy", "monitor"])
def test_disconnected_run_and_preflight_are_answered(device, missing):
    if missing == "connection":
        device.backend.dropbot_connection_active = False
    elif missing == "proxy":
        device.backend.proxy = None
    else:
        device.backend.proxy.monitor = None

    _send(device, SELF_TEST_RUN, {"run_id": "offline", "tests": ["test_shorts"]})
    _send(device, SELF_TEST_PREFLIGHT_READ, {})

    assert (
        _finished(device, "offline")["refused_reason"] == SELF_TEST_DISCONNECTED_ERROR
    )
    assert device.events[-1][1]["error"] == SELF_TEST_DISCONNECTED_ERROR


def test_refuses_realtime_mode(device):
    device.backend.realtime_mode = True
    _send(device, SELF_TEST_RUN, {"run_id": "realtime", "tests": ["test_shorts"]})

    assert (
        "turn realtime mode off first"
        in _finished(device, "realtime")["refused_reason"]
    )


@pytest.mark.parametrize(
    ("topic", "word"), [(DROPBOT_DISCONNECTED, "disconnected"), (HALT, "halted")]
)
def test_safety_event_ends_run(device, topic, word):
    _start(device)
    _send(device, topic, {})
    _join(device)

    finished = _finished(device, "one")
    assert finished["cancelled"]
    assert word in finished["error"]
    assert device.calls == ["test_shorts"]

    if topic == HALT:
        assert device.backend.handler_calls == [("halt", "{}")]


def test_latched_channels_are_cleared_before_the_first_test(device):
    _start(device)

    assert device.backend.proxy.channels_off


def test_halt_cuts_the_running_test_short_with_the_outputs_off(device):
    _start(device)
    device.backend.proxy.channels_off = False
    _send(device, HALT, {})
    _join(device)

    result = next(data for kind, data in device.events if kind == "result")
    proxy = device.backend.proxy

    assert "stopped" in result["error"]
    assert _finished(device, "one")["errored"] == ["test_shorts"]
    assert proxy.hv_output_enabled is False
    assert proxy.channels_off


def test_a_run_never_starts_under_a_board_request(device, monkeypatch):
    monkeypatch.setattr(runner, "SELF_TEST_BUSY_WAIT_S", 0.05)
    handling = threading.Event()
    handled = threading.Event()

    def slow_handler(self, message):
        handling.set()
        assert handled.wait(5)

    monkeypatch.setattr(_FakeBase, "on_set_realtime_mode_request", slow_handler)
    request = threading.Thread(target=_send, args=(device, SET_REALTIME_MODE, True))
    request.start()
    assert handling.wait(5)

    _send(device, SELF_TEST_RUN, {"run_id": "busy", "tests": ["test_shorts"]})
    assert "busy" in _finished(device, "busy")["refused_reason"]
    assert not device.calls

    handled.set()
    request.join(5)
    _start(device)
    _join(device)
    assert not _finished(device, "one")["error"]


def test_board_requests_refused_and_settings_replayed_in_order(device, monkeypatch):
    echoed = []
    monkeypatch.setattr(runner, "publish_message", lambda **sent: echoed.append(sent))
    _start(device)
    _send(device, SET_REALTIME_MODE, True)
    assert echoed == [{"topic": REALTIME_MODE_UPDATED, "message": "False"}]
    _send(device, CHANGE_SETTINGS, {"interval": 25}, timestamp=2000)
    _send(device, CHANGE_SETTINGS, {"interval": 50}, timestamp=1000)
    assert not device.backend.handler_calls

    _join(device)

    assert device.backend.handler_calls == [
        ("settings", {"interval": 25}, ""),
        ("settings", {"interval": 50}, ""),
    ]
    assert not _finished(device, "one")["error"]


@pytest.mark.parametrize(
    ("name", "result", "expected"),
    [
        ("system_info", {}, None),
        ("test_shorts", {"shorts": np.array([])}, True),
        ("test_shorts", {"shorts": np.array([18])}, False),
        ("test_channels", {"shorts": [], "c": [[4e-12, 6e-12]]}, True),
        ("test_channels", {"shorts": [], "c": [[4e-12, 5e-12]]}, False),
        ("test_channels", {"shorts": [18], "c": [[7e-12]]}, False),
    ],
)
def test_verdicts(name, result, expected):
    assert runner._test_verdict(name, result) is expected


@pytest.mark.parametrize("samples", [[], [[np.nan]], [[7e-12], [np.nan]]])
def test_a_scan_with_missing_measurements_gets_no_verdict(samples):
    with pytest.raises(ValueError):
        runner._test_verdict("test_channels", {"shorts": [], "c": samples})


def test_nonfinite_and_unencodable_result_values_are_json_safe():
    raw = {
        32: {"values": np.array([np.nan, np.inf, -np.inf, 2.5]), "count": np.int64(4)},
        "bytes": b"serial",
        "nested": ({"sample": np.float32(np.inf)},),
    }
    safe = runner._json_safe(runner.serialise_test_results(raw))

    assert json.loads(json.dumps(safe, allow_nan=False)) == {
        "32": {"values": [None, None, None, 2.5], "count": 4},
        "bytes": "b'serial'",
        "nested": [{"sample": None}],
    }
