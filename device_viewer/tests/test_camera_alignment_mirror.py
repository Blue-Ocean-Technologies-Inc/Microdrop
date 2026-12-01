# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The camera alignment shared between a portable and a joined laptop:
rescaling between the portable's frame and the stream's, and the echo
guard (a received alignment is not sent back; a push is answered once).

Runs the real CameraAlignmentWorkflowController against a real
DeviceViewMainModel and a stub video item (camera pixel (x, y) shows at
item (2x, 2y + 60)); the publishers are mocked."""

# Standard library imports.
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences
from pyface.qt.QtCore import QPointF, QSizeF, Qt
from pyface.qt.QtWidgets import QApplication
from pyface.undo.api import CommandStack, UndoManager

# Microdrop package imports.
from device_viewer.consts import (
    CameraAlignmentMirrorMessage,
    CameraAlignmentPushResultMessage,
)
from device_viewer.controllers.camera_alignment_controller import (
    CameraAlignmentWorkflowController,
)
from device_viewer.controllers.camera_alignment_mirror_controller import (
    CameraAlignmentMirrorController,
    alignment_matches,
    quad_in_frame_if_possible,
)
from device_viewer.controllers.device_viewer_publish_controller import (
    DeviceViewerPublishController,
)
from device_viewer.models.alignment_preset_store import AlignmentPresetStore
from device_viewer.models.camera import CameraModel
from device_viewer.models.camera_identity import CameraIdentity
from device_viewer.models.main_model import DeviceViewMainModel
from device_viewer.models.perspective import PerspectiveModel
from device_viewer.preferences import DeviceViewerPreferences
from device_viewer.utils.camera_endpoints import CameraEndpointStore

MIRROR_MODULE = "device_viewer.controllers.camera_alignment_mirror_controller"

LOCAL_CAMERA = CameraIdentity(camera_id="usb#a", label="USB Camera")
PORTABLE_CAMERA = CameraIdentity(label="Portable camera (pi)")

#: The laptop's alignment preferences, and whose alignment they hold.
ALIGNMENT_PREFERENCES = (
    "camera.reference_rect",
    "camera.transformed_reference_rect",
    "camera.alignment_setup",
)

DEVICES = Path(__file__).resolve().parents[1] / "resources" / "devices"

#: The portable's camera frame, twice the 640x480 stub feed.
SOURCE_FRAME = [1280.0, 960.0]
SOURCE_QUAD = [[100.0, 80.0], [1100.0, 80.0], [1100.0, 880.0], [100.0, 880.0]]
SCENE_QUAD = [[3.0, 2.0], [97.0, 1.0], [99.0, 78.0], [1.0, 79.0]]


class StubVideoItem:
    """A 640x480 feed letterboxed into a 1280x1080 video item."""

    def nativeSize(self):
        return QSizeF(640, 480)

    def size(self):
        return QSizeF(1280, 1080)

    def aspectRatioMode(self):
        return Qt.AspectRatioMode.KeepAspectRatio


@pytest.fixture
def model():
    # The mirror's send waits on a QTimer.
    QApplication.instance() or QApplication([])

    undo_manager = UndoManager(active_stack=CommandStack())
    undo_manager.active_stack.undo_manager = undo_manager
    model = DeviceViewMainModel(
        undo_manager=undo_manager,
        preferences=DeviceViewerPreferences(preferences=Preferences()),
        camera_perspective=PerspectiveModel(),
    )
    model.electrodes.set_electrodes_from_svg_file(str(DEVICES / "2x3device.svg"))
    DeviceViewerPublishController(model=model)

    return model


@pytest.fixture
def mirror(model, tmp_path):
    endpoint_store = CameraEndpointStore(path=tmp_path / "endpoints.json")
    alignment = CameraAlignmentWorkflowController(
        model=model,
        endpoint_store=endpoint_store,
        preset_store=AlignmentPresetStore(
            path=tmp_path / "alignment_presets.json", endpoint_store=endpoint_store
        ),
        show_canvas_note=MagicMock(),
        post_notification=MagicMock(),
        get_video_item=StubVideoItem,
        get_dialog_parent=lambda: None,
        is_remote_camera=lambda camera: camera.same_as(PORTABLE_CAMERA),
    )

    return CameraAlignmentMirrorController(alignment=alignment)


@pytest.fixture
def publishers():
    with (
        patch(f"{MIRROR_MODULE}.camera_alignment_mirror_publisher") as sent,
        patch(f"{MIRROR_MODULE}.camera_alignment_push_publisher") as pushed,
        patch(f"{MIRROR_MODULE}.camera_alignment_push_result_publisher") as results,
    ):
        yield sent, pushed, results


def _message(origin="other", **fields):
    payload = {
        "origin": origin,
        "device_key": "2x3device",
        "frame_size": SOURCE_FRAME,
        "camera_quad": SOURCE_QUAD,
        "scene_quad": SCENE_QUAD,
    }
    payload.update(fields)

    return CameraAlignmentMirrorMessage(**payload)


def _reference(model):
    return [point.toTuple() for point in model.camera_perspective.reference_rect]


def _set_live(model, camera_quad, scene_quad):
    """Place a camera quad of the 640x480 stub feed on the scene."""
    model.camera_perspective.reference_rect = [
        QPointF(2 * x, 2 * y + 60) for x, y in camera_quad
    ]
    model.camera_perspective.transformed_reference_rect = [
        QPointF(x, y) for x, y in scene_quad
    ]


# ---------------------------------------------------------------------- #
# Scaling
# ---------------------------------------------------------------------- #
def test_stream_quad_scales_back_to_the_source_frame():
    quad, size = quad_in_frame_if_possible(
        [[10.0, 20.0], [630.0, 20.0], [630.0, 340.0], [10.0, 340.0]],
        [640.0, 360.0],
        [1920.0, 1080.0],
    )

    assert size == [1920.0, 1080.0]
    assert quad == [[30.0, 60.0], [1890.0, 60.0], [1890.0, 1020.0], [30.0, 1020.0]]


def test_quad_stays_in_its_frame_without_a_matching_source():
    quad = [[1.0, 2.0], [3.0, 4.0], [5.0, 6.0], [7.0, 8.0]]

    assert quad_in_frame_if_possible(quad, [640, 360], None) == (quad, [640, 360])
    assert quad_in_frame_if_possible(quad, [640, 360], [640, 480]) == (
        quad,
        [640, 360],
    )


def test_alignment_matches_once_rescaled_to_the_live_frame():
    live = ([[x / 2, y / 2] for x, y in SOURCE_QUAD], [640.0, 480.0], SCENE_QUAD)

    assert alignment_matches(_message(), live)
    assert not alignment_matches(_message(scene_quad=SOURCE_QUAD), live)
    assert not alignment_matches(_message(), None)


# ---------------------------------------------------------------------- #
# Joined laptop
# ---------------------------------------------------------------------- #
@patch(f"{MIRROR_MODULE}.is_joined_remote", return_value=True)
def test_laptop_puts_the_portable_alignment_on_the_stream_scaled(
    _joined, mirror, model, publishers
):
    sent, pushed, _ = publishers
    mirror.portable_feed_active = True
    undo_entries = list(model.undo_manager.active_stack._stack)

    mirror._keep_and_apply(_message())

    # Source pixels halved to the 640x480 stream, then into the item.
    assert _reference(model) == [(2 * x / 2, 2 * y / 2 + 60) for x, y in SOURCE_QUAD]

    # A restore: no undo entry, nothing sent back.
    assert model.undo_manager.active_stack._stack == undo_entries
    sent.publish.assert_not_called()
    pushed.publish.assert_not_called()


@patch(f"{MIRROR_MODULE}.is_joined_remote", return_value=True)
def test_laptop_holds_the_alignment_until_the_portable_feed_runs(
    _joined, mirror, model, publishers
):
    mirror._keep_and_apply(_message())

    assert _reference(model) == []

    mirror.portable_feed_active = True
    mirror.apply_portable_alignment()

    assert len(_reference(model)) == 4


@patch(f"{MIRROR_MODULE}.is_joined_remote", return_value=True)
def test_laptop_accepts_the_portable_echo_of_its_push_idempotently(
    _joined, mirror, model, publishers
):
    mirror.portable_feed_active = True
    _set_live(model, [[x / 2, y / 2] for x, y in SOURCE_QUAD], SCENE_QUAD)

    with patch.object(mirror.alignment, "place_camera_alignment") as place:
        mirror._keep_and_apply(_message())

    place.assert_not_called()


@patch(f"{MIRROR_MODULE}.is_joined_remote", return_value=True)
def test_laptop_ignores_its_own_message(_joined, mirror):
    with patch(f"{MIRROR_MODULE}.GUI") as gui:
        mirror.receive_alignment(
            _message(origin=str(mirror.alignment.model.uuid)).model_dump_json()
        )

    gui.invoke_later.assert_not_called()


def _preferences(model):
    preferences = model.preferences.preferences

    return [preferences.get(name, "") for name in ALIGNMENT_PREFERENCES]


def _view_portable_and_back(mirror, model):
    """Switch to the portable feed, show the portable's alignment and edit
    it there, then switch back to the local camera."""
    cameras = mirror.alignment.camera_model

    cameras.camera_identity = PORTABLE_CAMERA
    mirror.portable_feed_active = True
    mirror._keep_and_apply(_message())
    _set_live(
        model, [[10.0, 10.0], [600.0, 10.0], [600.0, 400.0], [10.0, 400.0]], SCENE_QUAD
    )
    mirror.portable_feed_active = False
    cameras.camera_identity = LOCAL_CAMERA


def test_portable_alignment_never_reaches_the_laptop_preferences(mirror, model):
    local_quad = [[20.0, 30.0], [300.0, 30.0], [300.0, 200.0], [20.0, 200.0]]
    _set_live(model, local_quad, [[5.0, 5.0], [90.0, 5.0], [90.0, 70.0], [5.0, 70.0]])
    mirror.alignment.camera_model = CameraModel(camera_identity=LOCAL_CAMERA)
    local_reference = _reference(model)
    saved = _preferences(model)

    _view_portable_and_back(mirror, model)

    # The local camera's alignment is back exactly, and nothing of the
    # portable's was saved here.
    assert _reference(model) == local_reference
    assert _preferences(model) == saved
    assert (
        mirror.alignment.preset_store.last_used_for(PORTABLE_CAMERA, "2x3device")
        is None
    )


def test_unaligned_local_camera_stays_unaligned(mirror, model):
    mirror.alignment.camera_model = CameraModel(camera_identity=LOCAL_CAMERA)
    saved = _preferences(model)

    _view_portable_and_back(mirror, model)

    assert _reference(model) == []
    assert model.camera_perspective.transformation.isIdentity()

    # Still no alignment saved for it ("" and "[]" alike), still its setup.
    rects = _preferences(model)[:2]

    assert saved[:2] == ["", ""]
    assert all(json.loads(text or "[]") == [] for text in rects)
    assert json.loads(_preferences(model)[2])["camera_id"] == LOCAL_CAMERA.camera_id


# ---------------------------------------------------------------------- #
# Portable
# ---------------------------------------------------------------------- #
@patch(f"{MIRROR_MODULE}.is_joined_remote", return_value=False)
def test_portable_sends_its_own_changes_after_a_pause(_joined, mirror, model):
    _set_live(model, [[x / 2, y / 2] for x, y in SOURCE_QUAD], SCENE_QUAD)

    assert mirror._publish_timer.isActive()


@patch(f"{MIRROR_MODULE}.is_joined_remote", return_value=False)
def test_portable_applies_a_push_as_a_local_edit_and_answers_once(
    _joined, mirror, model, publishers
):
    sent, _, results = publishers
    undo_entries = len(model.undo_manager.active_stack._stack)

    mirror.apply_push(_message())

    # The push's changes are not sent one by one; the result goes once.
    assert mirror._publish_timer is None or not mirror._publish_timer.isActive()
    sent.publish.assert_called_once()

    answer = sent.publish.call_args.args[0]

    assert answer["frame_size"] == [640.0, 480.0]
    assert [value for point in answer["camera_quad"] for value in point] == (
        pytest.approx([value / 2 for point in SOURCE_QUAD for value in point])
    )
    assert answer["scene_quad"] == SCENE_QUAD

    # The laptop hears it was applied.
    results.publish.assert_called_once_with(
        {"origin": "other", "accepted": True, "reason": ""}
    )

    # A local edit: on the undo stack, like one made here.
    assert len(model.undo_manager.active_stack._stack) > undo_entries


@patch(f"{MIRROR_MODULE}.is_joined_remote", return_value=False)
def test_portable_refuses_a_push_for_another_device(_joined, mirror, model, publishers):
    sent, _, results = publishers

    mirror.apply_push(_message(device_key="another"))

    assert _reference(model) == []
    sent.publish.assert_not_called()

    # The laptop hears why.
    answer = results.publish.call_args.args[0]

    assert answer["origin"] == "other"
    assert answer["accepted"] is False
    assert "another" in answer["reason"]


@patch(f"{MIRROR_MODULE}.joined_host_name", return_value="pi")
def test_laptop_shows_the_portable_answer_as_a_notification(_name, mirror):
    mirror.alignment.post_notification.reset_mock()
    result = CameraAlignmentPushResultMessage(
        origin=str(mirror.alignment.model.uuid),
        accepted=False,
        reason="a protocol is running on the portable",
    )

    with patch(f"{MIRROR_MODULE}.GUI") as gui:
        mirror.receive_push_result(result.model_dump_json())
        mirror.receive_push_result(
            result.model_copy(update={"origin": "x"}).model_dump_json()
        )

    # Only the answer to this laptop's own push is shown.
    gui.invoke_later.assert_called_once()

    mirror._show_push_result(*gui.invoke_later.call_args.args[1:])
    notice = mirror.alignment.post_notification.call_args.args[0]

    assert notice["title"] == "pi kept its camera alignment"
    assert notice["severity"] == "warning"
    assert "protocol is running" in notice["detail"]
