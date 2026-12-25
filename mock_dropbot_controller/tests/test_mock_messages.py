# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""What the mock DropBot publishes: the readings carry its frequency, and its
self-test runs are marked simulated."""

# Standard library imports.
import json
from types import SimpleNamespace

# Microdrop package imports.
from mock_dropbot_controller import mock_controller, self_test_mixin
from mock_dropbot_controller.mock_controller import MockDropbotController
from mock_dropbot_controller.self_test_mixin import MockDropbotSelfTestMixin


def test_the_capacitance_reading_carries_the_frequency(monkeypatch):
    published = []
    monkeypatch.setattr(
        mock_controller,
        "publish_message",
        lambda topic, message: published.append(json.loads(message)),
    )
    mock = SimpleNamespace(
        voltage=100.0, frequency=10000.0, _compute_mock_capacitance=lambda: 5.0
    )

    MockDropbotController._publish_capacitance(mock)

    assert published[0]["frequency"] == "10000 Hz"
    assert published[0]["voltage"] == "100 V"


def test_a_mock_self_test_finishes_as_simulated(monkeypatch):
    published = []
    monkeypatch.setattr(
        self_test_mixin,
        "self_test_finished_publisher",
        SimpleNamespace(publish=published.append),
    )

    MockDropbotSelfTestMixin._finish_mock_self_test(
        SimpleNamespace(), {"run_id": "run"}
    )

    assert published == [{"run_id": "run", "simulated": True}]
