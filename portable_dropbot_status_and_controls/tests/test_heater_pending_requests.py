# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A heater applies the board's stream unless the user has a request in
flight: until the board reports the requested on/off state or target, or the
pending deadline passes, a stale report of the old value is ignored. Qt-free;
the clock is a controllable stand-in."""

# Third-party imports.
import pytest

# Microdrop package imports.
from portable_dropbot_status_and_controls.consts import HEATER_REQUEST_PENDING_S
from portable_dropbot_status_and_controls.models.heater_model import (
    HeaterChannelModel,
)


class _Clock:
    """Monotonic seconds the test advances by hand."""

    def __init__(self):
        self.now = 100.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


@pytest.fixture
def clock():
    return _Clock()


@pytest.fixture
def heater(clock):
    return HeaterChannelModel(clock=clock)


def test_without_a_request_the_stream_always_applies(heater):
    heater.apply_board_report(target_c=50.0, on=True)

    assert heater.enabled
    assert heater.temp_target_c == 50.0

    # A repeat is applied too: nothing is deduplicated any more.
    heater.apply_board_report(on=False)
    heater.apply_board_report(on=True)

    assert heater.enabled


def test_a_stale_on_report_is_ignored_then_the_requested_one_accepted(heater, clock):
    heater.apply_board_report(on=False)

    heater.enabled = True

    clock.advance(0.5)
    heater.apply_board_report(on=False)

    assert heater.enabled
    assert heater.pending_on is True

    heater.apply_board_report(on=True)

    assert heater.enabled
    assert heater.pending_on is None

    # Settled: a later off report is the truth again.
    heater.apply_board_report(on=False)

    assert not heater.enabled


def test_a_refused_on_request_reverts_after_the_deadline(heater, clock):
    heater.apply_board_report(on=False)

    heater.enabled = True

    clock.advance(HEATER_REQUEST_PENDING_S - 0.1)
    heater.apply_board_report(on=False)

    assert heater.enabled

    clock.advance(0.2)
    heater.apply_board_report(on=False)

    assert not heater.enabled
    assert heater.pending_on is None


def test_a_stale_target_is_ignored_then_the_requested_one_accepted(heater, clock):
    heater.apply_board_report(target_c=37.0)

    heater.request_target(55.0)

    clock.advance(0.5)
    heater.apply_board_report(target_c=37.0)

    assert heater.temp_target_c == 55.0

    heater.apply_board_report(target_c=55.0)

    assert heater.temp_target_c == 55.0
    assert heater.pending_target_c is None

    heater.apply_board_report(target_c=60.0)

    assert heater.temp_target_c == 60.0


def test_a_refused_target_reverts_after_the_deadline(heater, clock):
    heater.apply_board_report(target_c=37.0)

    heater.request_target(100.0)

    clock.advance(HEATER_REQUEST_PENDING_S - 0.1)
    heater.apply_board_report(target_c=37.0)

    assert heater.temp_target_c == 100.0

    clock.advance(0.2)
    heater.apply_board_report(target_c=37.0)

    assert heater.temp_target_c == 37.0
    assert heater.pending_target_c is None


def test_a_tap_before_the_first_report_is_a_pending_request(heater, clock):
    assert heater.pending_on is None

    heater.enabled = True

    # The first sample after connect is stale (off); the tap survives it.
    heater.apply_board_report(on=False)

    assert heater.enabled

    heater.apply_board_report(on=True)

    assert heater.enabled
    assert heater.pending_on is None


def test_a_board_applied_state_is_not_a_request(heater):
    heater.apply_board_report(on=True)

    assert heater.pending_on is None
    assert heater.pending_target_c is None


def test_a_new_request_replaces_the_pending_one(heater, clock):
    heater.enabled = True

    clock.advance(2.0)
    heater.enabled = False

    clock.advance(2.0)
    heater.apply_board_report(on=True)

    # Only 2 s into the off request: the stale on report is ignored.
    assert not heater.enabled


def test_reading_and_power_always_update_during_a_request(heater):
    heater.enabled = True
    heater.request_target(55.0)

    heater.apply_board_report(current_c=30.5, output_pct=40.0, on=False, target_c=37.0)

    assert heater.reading_display == "30.5 °C"
    assert heater.power_display == "PWM 40%"


def test_forgetting_the_board_report_drops_pending_requests(heater):
    heater.enabled = True
    heater.request_target(55.0)

    heater.forget_board_report()

    assert heater.pending_on is None
    assert heater.pending_target_c is None
    assert not heater.enabled
