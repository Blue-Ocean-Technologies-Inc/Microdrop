# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A halt always requests realtime mode off, whatever else in the handler
fails, and every failure is logged. No Redis."""

# Standard library imports.
import json
from types import SimpleNamespace

# Third-party imports.
import numpy as np
import pytest

# Enthought library imports.
from traits.api import Any, Bool

# Microdrop package imports.
from dropbot_controller import dropbot_controller_base
from dropbot_controller.consts import SET_REALTIME_MODE
from electrode_controller.consts import ELECTRODES_STATE_CHANGE

SATURATED = json.dumps({"name": "chip-load-saturated"})
OVERCURRENT = json.dumps({"name": "output-current-exceeded"})


class _Proxy:
    """A halted board with channel 1 disabled, failing where it is told to."""

    def __init__(self, refresh_fails=False, mask_fails=False):
        self.refresh_fails = refresh_fails
        self.mask_fails = mask_fails
        self.mask = np.array([0, 1, 0])

    def turn_off_all_channels(self):
        if self.refresh_fails:
            raise TimeoutError("no reply from the board")

    @property
    def disabled_channels_mask(self):
        if self.mask_fails:
            raise TimeoutError("no reply from the board")

        return self.mask

    @disabled_channels_mask.setter
    def disabled_channels_mask(self, mask):
        self.mask = mask

    def terminate(self):
        pass


class _Backend(dropbot_controller_base.DropbotControllerBase):
    proxy = Any()
    realtime_mode = Bool()

    def traits_init(self):
        pass


@pytest.fixture
def halt(monkeypatch):
    """Halt a backend; return its published topics, disabled channels and
    logged failures."""
    published = []
    disabled = []
    failures = []

    def publish_message(topic, message):
        published.append((topic, message))

    monkeypatch.setattr(dropbot_controller_base, "publish_message", publish_message)
    monkeypatch.setattr(dropbot_controller_base, "app_globals", {})
    monkeypatch.setattr(
        dropbot_controller_base,
        "disabled_channels_changed_publisher",
        SimpleNamespace(publish=disabled.append),
    )
    monkeypatch.setattr(
        dropbot_controller_base.logger,
        "exception",
        lambda text, **kwargs: failures.append(text),
    )

    def run(proxy, message):
        backend = _Backend(proxy=proxy, realtime_mode=True)
        backend.on_halt_request(message)
        assert backend.realtime_mode is False

        return published, disabled, failures

    return run


@pytest.mark.parametrize(
    ("proxy", "message", "failure_count"),
    [
        (_Proxy(), OVERCURRENT, 0),
        (_Proxy(), "", 1),
        (_Proxy(), "[]", 1),
        (_Proxy(refresh_fails=True), OVERCURRENT, 1),
        (_Proxy(mask_fails=True), SATURATED, 1),
        (_Proxy(refresh_fails=True, mask_fails=True), SATURATED, 2),
        (None, SATURATED, 0),
    ],
)
def test_a_halt_requests_realtime_off_first(halt, proxy, message, failure_count):
    published, _disabled, failures = halt(proxy, message)

    assert published[0] == (SET_REALTIME_MODE, "False")
    assert len(failures) == failure_count


@pytest.mark.parametrize(
    ("message", "still_disabled"), [(SATURATED, set()), (OVERCURRENT, {1})]
)
@pytest.mark.parametrize("refresh_fails", [False, True])
def test_only_a_saturated_chip_load_releases_the_channels(
    halt, message, still_disabled, refresh_fails
):
    _published, disabled, _failures = halt(_Proxy(refresh_fails=refresh_fails), message)

    assert disabled == [still_disabled]


def test_the_channels_are_refreshed_after_realtime_off(halt):
    published, _disabled, _failures = halt(_Proxy(), OVERCURRENT)

    assert [topic for topic, _message in published] == [
        SET_REALTIME_MODE,
        ELECTRODES_STATE_CHANGE,
    ]
