# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the force column — model, factory, view dependency
declarations, and the calibration-driven repaint handler."""

# Standard library imports.
import json

# Third-party imports.
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

# Enthought library imports.
from pyface.qt.QtCore import QObject, Signal
from traits.api import HasTraits, Int

# Microdrop package imports.
from dropbot_protocol_controls.protocol_columns import force_column
from dropbot_protocol_controls.protocol_columns.force_column import (
    ForceColumnHandler,
    ForceColumnModel,
    ForceColumnView,
    make_force_column,
)
from pluggable_protocol_tree.models.column import Column

# Microdrop utils imports.
from microdrop_utils.force_math_helpers import force_for_step


class _FakeRow(HasTraits):
    voltage = Int(100)


#: CALIBRATION_DATA payload for C/A = 1.5 pF/mm^2.
_CALIBRATION_PAYLOAD = json.dumps(
    {"liquid_capacitance_over_area": 2.0, "filler_capacitance_over_area": 0.5}
)


def _wired_handler():
    """A handler holding a model, as Column wires it."""
    return make_force_column().handler


class _Emitter(QObject):
    """Owns a real bound Qt signal for wiring into a handler."""

    sig = Signal()


@pytest.fixture
def patch_c_per_a(monkeypatch):
    """Patch the calibration lookup the model calls so get_value is
    isolated from app globals / Redis."""

    def _set(value):
        monkeypatch.setattr(
            force_column,
            "current_full_electrode_capacitance_per_unit_area",
            lambda: value,
        )

    return _set


@pytest.fixture(autouse=True)
def no_calibration(patch_c_per_a):
    """Models built without a test's own patch start uncalibrated, never
    reaching Redis."""
    patch_c_per_a(None)


def test_make_force_column_returns_column_with_force_id():
    col = make_force_column()
    assert isinstance(col, Column)
    assert col.model.col_id == "force"
    assert col.model.col_name == "Force (mN/m)"
    assert col.view is not None
    assert isinstance(col.handler, ForceColumnHandler)


def test_get_value_happy_path_matches_force_for_step(patch_c_per_a):
    patch_c_per_a(1.5)
    model = ForceColumnModel(
        col_id="force",
        col_name="Force (mN/m)",
        default_value=0.0,
    )
    row = _FakeRow(voltage=100)

    expected = force_for_step(100.0, 1.5)
    assert expected is not None
    assert model.get_value(row) == pytest.approx(expected)


def test_get_value_no_calibration_returns_none(patch_c_per_a):
    patch_c_per_a(None)
    model = ForceColumnModel(
        col_id="force",
        col_name="Force (mN/m)",
        default_value=0.0,
    )
    row = _FakeRow(voltage=100)
    assert model.get_value(row) is None


def test_get_value_voltage_zero_returns_none(patch_c_per_a):
    patch_c_per_a(1.5)
    model = ForceColumnModel(
        col_id="force",
        col_name="Force (mN/m)",
        default_value=0.0,
    )
    row = _FakeRow(voltage=0)
    assert model.get_value(row) is None


def test_format_display_with_value_renders_two_decimals():
    view = ForceColumnView()
    row = _FakeRow(voltage=100)
    assert view.format_display(5.4321, row) == "5.43"


def test_format_display_with_none_returns_empty_string():
    view = ForceColumnView()
    row = _FakeRow(voltage=100)
    assert view.format_display(None, row) == ""


def test_view_class_attributes_are_set():
    view = ForceColumnView()
    assert view.renders_on_group is False
    assert view.hidden_by_default is False


def test_serialize_drops_value_to_none_and_deserialize_returns_float_placeholder():
    model = ForceColumnModel(
        col_id="force",
        col_name="Force (mN/m)",
        default_value=0.0,
    )
    assert model.serialize(123.4) is None
    assert model.serialize(None) is None
    assert model.deserialize("anything") == 0.0
    assert model.deserialize(None) == 0.0


def test_view_dependency_declarations_are_present():
    view = ForceColumnView()
    assert list(view.depends_on_row_traits) == ["voltage"]


# ---------------------------------------------------------------------------
# ForceColumnHandler — calibration-driven column repaint.
# ---------------------------------------------------------------------------


def test_get_value_reads_no_app_globals_after_build(monkeypatch):
    """Painting calls get_value for every cell: it uses the cached
    calibration, so a Redis outage after the build cannot reach it."""
    monkeypatch.setattr(
        force_column, "current_full_electrode_capacitance_per_unit_area", lambda: 1.5
    )
    model = ForceColumnModel(col_id="force", col_name="Force (mN/m)")

    def _unreachable():
        raise RedisConnectionError("Error while reading from 127.0.0.1")

    monkeypatch.setattr(
        force_column, "current_full_electrode_capacitance_per_unit_area", _unreachable
    )

    assert model.get_value(_FakeRow(voltage=100)) == pytest.approx(
        force_for_step(100.0, 1.5)
    )


def test_model_starts_uncalibrated_when_redis_is_unreachable(monkeypatch):
    def _unreachable():
        raise RedisConnectionError("Error while reading from 127.0.0.1")

    monkeypatch.setattr(
        force_column, "current_full_electrode_capacitance_per_unit_area", _unreachable
    )

    model = ForceColumnModel(col_id="force", col_name="Force (mN/m)")

    assert model.get_value(_FakeRow(voltage=100)) is None


def test_calibration_payload_updates_the_cached_calibration():
    handler = _wired_handler()

    handler._on_calibration_data_triggered(message=_CALIBRATION_PAYLOAD)

    assert handler.model.capacitance_per_unit_area == pytest.approx(1.5)
    assert handler.model.get_value(_FakeRow(voltage=100)) == pytest.approx(
        force_for_step(100.0, 1.5)
    )


def test_calibration_trigger_emits_signal_when_wired():
    handler = _wired_handler()
    emitter = _Emitter()
    fired = []
    emitter.sig.connect(lambda: fired.append(True))
    handler.column_changed_signal = emitter.sig

    handler._on_calibration_data_triggered(message=_CALIBRATION_PAYLOAD)

    assert fired == [True]


def test_calibration_trigger_defers_when_signal_not_wired():
    handler = _wired_handler()
    assert handler.column_changed_signal is None

    handler._on_calibration_data_triggered(message=_CALIBRATION_PAYLOAD)

    assert handler.trigger_column_change_when_wired is True


def test_deferred_trigger_replays_when_signal_is_wired_later():
    handler = _wired_handler()
    # Before wiring:
    handler._on_calibration_data_triggered(message=_CALIBRATION_PAYLOAD)

    emitter = _Emitter()
    fired = []
    emitter.sig.connect(lambda: fired.append(True))

    handler.column_changed_signal = emitter.sig  # wiring replays the repaint

    assert fired == [True]
