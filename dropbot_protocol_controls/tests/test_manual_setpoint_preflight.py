# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# (C) Copyright 2025-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!
"""The "set on the board" pre-flight warning follows
PROTOCOL_SETPOINTS_MANUAL_KEY (#1366). No Redis."""

# Standard library imports.
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from dropbot_controller.consts import PROTOCOL_SETPOINTS_MANUAL_KEY
from dropbot_protocol_controls.consts import PREFLIGHT_VOLTAGE_MANUAL_CHECK
from dropbot_protocol_controls.services import preflight_checks


def _checks(monkeypatch, app_globals, preview_mode=False):
    monkeypatch.setattr(
        preflight_checks, "get_microdrop_redis_globals_manager", lambda: app_globals
    )

    return preflight_checks.manual_setpoint_checks(
        SimpleNamespace(preview_mode=preview_mode),
        PREFLIGHT_VOLTAGE_MANUAL_CHECK,
        "Voltage",
    )


def test_a_manual_device_warns_and_the_warning_can_be_muted(monkeypatch):
    (check,) = _checks(monkeypatch, {PROTOCOL_SETPOINTS_MANUAL_KEY: True})

    assert check.id == PREFLIGHT_VOLTAGE_MANUAL_CHECK
    assert check.result.status == "warn"
    assert "column value is not applied" in check.result.tooltip
    assert check.mutable_always


@pytest.mark.parametrize("app_globals", [{}, {PROTOCOL_SETPOINTS_MANUAL_KEY: False}])
def test_any_other_device_has_no_row(monkeypatch, app_globals):
    assert _checks(monkeypatch, app_globals) == []


def test_a_preview_has_no_row(monkeypatch):
    app_globals = {PROTOCOL_SETPOINTS_MANUAL_KEY: True}

    assert _checks(monkeypatch, app_globals, preview_mode=True) == []
