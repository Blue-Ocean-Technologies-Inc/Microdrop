# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A heater auto-tune proposal, set from the Advanced Controls pane, is
written only after the confirm. The publishers are patched; no Redis."""

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.api import NO, YES

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    HeaterTuneApplyRequest,
    HeaterTuneDone,
)
from portable_dropbot_status_and_controls.controllers import (
    advanced_controls_controller,
)
from portable_dropbot_status_and_controls.models.advanced_controls_model import (
    PortableDropbotAdvancedControlsModel,
)

DONE = {
    "channel": 1,
    "ok": True,
    "reason": "plateau reached",
    "fit": {
        "gain": 0.5,
        "tau_s": 40.0,
        "dead_time_s": 2.0,
        "r2": 0.99,
        "rmse_c": 0.05,
        "reached": 0.9,
    },
    "proposals": {
        style: {"kp": kp, "ki": 0.1, "kd": 0.0, "lambda_s": 20.0}
        for style, kp in (("smooth", 1.5), ("default", 3.0), ("fast", 6.0))
    },
    "smith_model": [0.5, 40.0, 2.0],
}


class _Publisher:
    def __init__(self):
        self.published = []

    def publish(self, payload):
        self.published.append(HeaterTuneApplyRequest.model_validate(payload))


@pytest.fixture
def tuned(monkeypatch):
    publisher = _Publisher()
    monkeypatch.setattr(
        advanced_controls_controller, "heater_tune_apply_publisher", publisher
    )
    model = PortableDropbotAdvancedControlsModel()
    # Held: the model's observers only weakly reference their controller.
    controller = advanced_controls_controller.AdvancedControlsController(model)
    model.heater_tune.adopt_done(HeaterTuneDone.model_validate(DONE))

    return model, controller, publisher.published


def _answer(monkeypatch, answer):
    monkeypatch.setattr(advanced_controls_controller, "confirm", lambda *a, **k: answer)


def test_a_declined_apply_writes_nothing(monkeypatch, tuned):
    model, _controller, applied = tuned
    _answer(monkeypatch, NO)

    model.heater_tune.apply_button = True

    assert applied == []


def test_a_confirmed_apply_writes_the_selected_style_to_the_fitted_channel(
    monkeypatch, tuned
):
    model, _controller, applied = tuned
    _answer(monkeypatch, YES)
    model.heater_channel = 0
    model.heater_tune.style = "fast"

    model.heater_tune.apply_button = True

    [request] = applied

    assert (request.channel, request.kp, request.persist) == (1, 6.0, False)
    assert request.smith_model == (0.5, 40.0, 2.0)
    assert request.period_ms == 1000
