# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""LayoutMirrorController applies another viewer's routes, zones and
disabled channels only with the same device loaded, and its layer
opacities whatever device is loaded, only when they differ; it never sends
them back, and sends a local change once it settles. Runs against a real
DeviceViewMainModel with the publishers patched."""

# Standard library imports.
from pathlib import Path
from unittest.mock import patch

# Third-party imports.
import pytest

# Enthought library imports.
from pyface.undo.api import CommandStack, UndoManager

# Microdrop package imports.
from device_viewer.consts import LayoutMirrorMessage
from device_viewer.controllers import layout_mirror_controller
from device_viewer.controllers.device_mirror_controller import DeviceMirrorController
from device_viewer.controllers.device_viewer_publish_controller import (
    DeviceViewerPublishController,
)
from device_viewer.controllers.layout_mirror_controller import LayoutMirrorController
from device_viewer.default_settings import video_key, zones_key
from device_viewer.models.main_model import DeviceViewMainModel
from device_viewer.preferences import DeviceViewerPreferences
from device_viewer.utils.layout_mirror import same_device, snapshot_sha256

BUNDLED_2X3 = (
    Path(__file__).resolve().parents[1] / "resources" / "devices" / "2x3device.svg"
)
DEVICE_SHA256 = "a" * 64


class _QueuedGui:
    """Holds ``invoke_later`` / ``invoke_after`` calls until the test runs
    them, as the GUI thread's event queue does."""

    def __init__(self):
        self.queued = []

    def invoke_later(self, callable_, *args):
        self.queued.append((callable_, args))

    def invoke_after(self, _millisecs, callable_, *args):
        self.queued.append((callable_, args))

    def run_all(self):

        while self.queued:
            queued, self.queued = self.queued, []

            for callable_, args in queued:
                callable_(*args)


@pytest.fixture
def gui(monkeypatch):
    queued_gui = _QueuedGui()
    monkeypatch.setattr(layout_mirror_controller, "GUI", queued_gui)
    monkeypatch.setattr(layout_mirror_controller, "is_joined_remote", lambda: False)

    return queued_gui


@pytest.fixture
def publisher():
    with (
        patch(
            "device_viewer.controllers.device_viewer_publish_controller.publish_message"
        ),
        patch(
            "device_viewer.controllers.device_viewer_publish_controller."
            "electrode_state_change_publisher"
        ),
        patch(
            "device_viewer.controllers.device_viewer_publish_controller."
            "electrodes_mirror_publisher"
        ),
        patch(
            "device_viewer.controllers.device_viewer_publish_controller."
            "electrodes_mirror_request_publisher"
        ),
        patch(
            "device_viewer.controllers.layout_mirror_controller.layout_mirror_publisher"
        ) as mock,
    ):
        yield mock


@pytest.fixture
def model():
    undo_manager = UndoManager(active_stack=CommandStack())
    undo_manager.active_stack.undo_manager = undo_manager

    model = DeviceViewMainModel(
        undo_manager=undo_manager, preferences=DeviceViewerPreferences()
    )
    model.electrodes.set_electrodes_from_svg_file(str(BUNDLED_2X3))

    return model


@pytest.fixture
def controller(model, gui, publisher):
    device_mirror = DeviceMirrorController(model=model)
    controller = LayoutMirrorController(
        model=model,
        publish_controller=DeviceViewerPublishController(model=model),
        device_mirror=device_mirror,
    )
    device_mirror.device_sha256 = DEVICE_SHA256
    gui.run_all()
    publisher.reset_mock()

    return controller


def _electrode_ids(model):
    return sorted(model.electrodes.electrode_ids_channels_map)


def _mirror(snapshot, domain="routes", origin="other", device_sha256=DEVICE_SHA256):
    return LayoutMirrorMessage(
        origin=origin,
        domain=domain,
        device_sha256=device_sha256,
        sha256=snapshot_sha256(snapshot),
        snapshot=snapshot,
    )


def _routes_snapshot(model):
    first, second = _electrode_ids(model)[:2]

    return [{"route": [first, second], "color": "red"}]


# ------------------------------------------------------------ helpers


def test_snapshot_hash_ignores_key_order():
    assert snapshot_sha256({"a": 1, "b": [1, 2]}) == snapshot_sha256(
        {"b": [1, 2], "a": 1}
    )
    assert snapshot_sha256([1, 2]) != snapshot_sha256([2, 1])


def test_same_device_needs_a_loaded_device():
    assert same_device(DEVICE_SHA256, DEVICE_SHA256)
    assert not same_device(DEVICE_SHA256, "b" * 64)
    assert not same_device("", "")


# ------------------------------------------------------------ receiving


def test_own_message_is_ignored(controller, model, gui):
    snapshot = _routes_snapshot(model)
    message = _mirror(snapshot, origin=str(model.uuid)).model_dump_json()

    controller.receive_layout(message)
    gui.run_all()

    assert model.routes.mirror_snapshot() == []


def test_other_device_is_skipped(controller, model, gui):
    controller.apply_layout(_mirror(_routes_snapshot(model), device_sha256="b" * 64))

    assert model.routes.mirror_snapshot() == []


def test_routes_applied_without_echo(controller, model, gui, publisher):
    snapshot = _routes_snapshot(model)
    undo_depth = len(model.undo_manager.active_stack._stack)

    controller.receive_layout(_mirror(snapshot).model_dump_json())
    gui.run_all()

    assert model.routes.mirror_snapshot() == snapshot
    publisher.publish.assert_not_called()
    assert len(model.undo_manager.active_stack._stack) == undo_depth


def test_content_already_shown_is_not_applied_again(controller, model):
    snapshot = _routes_snapshot(model)
    controller.apply_layout(_mirror(snapshot))
    layers = list(model.routes.layers)

    controller.apply_layout(_mirror(snapshot))

    assert list(model.routes.layers) == layers


def test_zones_and_disabled_channels_applied(controller, model, gui, publisher):
    model.load_zones_from_device()
    electrode_id = _electrode_ids(model)[0]
    zones = {
        "zone_types": [{"id": "heating", "name": "heating", "color": "#f5e050"}],
        "regions": [
            {
                "id": "heating-1",
                "zone_id": "heating",
                "visible": True,
                "electrode_ids": [electrode_id],
            }
        ],
    }

    controller.apply_layout(_mirror(zones, domain="zones"))
    controller.apply_layout(_mirror([1, 3], domain="disabled_channels"))
    gui.run_all()

    assert model.zones.mirror_snapshot() == zones
    assert model.electrodes.user_disabled_channels == {1, 3}
    publisher.publish.assert_not_called()


# -------------------------------------------------------------- sending


def test_local_change_sent_once_settled(controller, model, gui, publisher):
    model.electrodes.user_disabled_channels = {2}
    model.electrodes.user_disabled_channels.add(4)
    gui.run_all()

    publisher.publish.assert_called_once()
    message = publisher.publish.call_args.args[0]
    assert message["domain"] == "disabled_channels"
    assert message["snapshot"] == [2, 4]
    assert message["device_sha256"] == DEVICE_SHA256
    assert message["sha256"] == snapshot_sha256([2, 4])

    controller.send_layout("disabled_channels")

    publisher.publish.assert_called_once()


def test_alpha_applied_whatever_device_without_echo(controller, model, publisher):
    undo_depth = len(model.undo_manager.active_stack._stack)
    alpha = {zones_key: {"alpha": 55, "visible": False}, "Not here": {"alpha": 5}}

    controller.apply_layout(_mirror(alpha, domain="alpha", device_sha256="b" * 64))

    zones_row = model._alpha_index[zones_key]
    assert (zones_row.alpha, zones_row.visible) == (55, False)
    assert model.preferences.default_alphas[zones_key] == 55
    assert model.preferences.default_visibility[zones_key] is False
    assert "Not here" not in model._alpha_index
    publisher.publish.assert_not_called()
    assert len(model.undo_manager.active_stack._stack) == undo_depth


def test_alpha_change_sent_without_a_device(controller, model, gui, publisher):
    controller.device_mirror.device_sha256 = ""
    gui.run_all()

    model._alpha_index[zones_key].alpha = 40
    gui.run_all()

    publisher.publish.assert_called_once()
    message = publisher.publish.call_args.args[0]
    assert message["domain"] == "alpha"
    assert message["device_sha256"] == ""
    assert message["snapshot"][zones_key] == {"alpha": 40, "visible": True}
    assert "visible" not in message["snapshot"][video_key]


def test_video_visibility_is_not_sent(controller, model, gui, publisher):
    model._alpha_index[video_key].visible = False
    gui.run_all()

    publisher.publish.assert_not_called()


def test_nothing_sent_without_a_device(controller, model, gui, publisher):
    controller.device_mirror.device_sha256 = ""
    gui.run_all()

    model.electrodes.user_disabled_channels = {2}
    gui.run_all()

    publisher.publish.assert_not_called()
