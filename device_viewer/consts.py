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
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Literal, get_args

# Third-party imports.
from pydantic import BaseModel, field_validator

# Microdrop package imports.
from device_viewer.interfaces.base_device_viewer_layer import (
    # The layer contract (#650) is a public, versioned API for layer
    # plugins in this repo and outside it: they import it from this
    # module, never from device_viewer.interfaces.
    BaseDeviceViewerLayer as BaseDeviceViewerLayer,
)
from device_viewer.interfaces.descriptors import AlphaEntry as AlphaEntry
from device_viewer.interfaces.descriptors import InteractionMode as InteractionMode
from device_viewer.interfaces.descriptors import SidebarSection as SidebarSection
from device_viewer.interfaces.i_device_viewer_layer import (
    IDeviceViewerLayer as IDeviceViewerLayer,
)
from device_viewer.interfaces.i_electrode_stepping import (
    IElectrodeStepping as IElectrodeStepping,
)
from device_viewer.interfaces.i_interaction_handler import (
    IInteractionHandler as IInteractionHandler,
)
from device_viewer.interfaces.i_svg_layer_codec import (
    ISvgLayerCodec as ISvgLayerCodec,
)
from device_viewer.interfaces.layer_context import LayerContext as LayerContext
from device_viewer.models.disabled_channels import UserDisabledChannelsMirror
from device_viewer.models.media import (
    CameraControlsApplied,
    CameraControlsRequest,
    CameraSelectSourceRequest,
    CameraSettingsApplied,
    CameraSettingsRequest,
    CameraSettingsSnapshot,
    CameraSourceSelected,
    CameraState,
    MediaCaptureEventModel,
    MediaCaptureMessageModel,
    RecordingStateModel,
    RecordingStatePublisher,
)
from device_viewer.models.media import (
    # Re-exported (``X as X``) so a step-settings owner can validate a
    # stored capture setup without importing device_viewer.models.
    CameraSettings as CameraSettings,
)
from device_viewer.models.messages import (
    # Topic payload schemas are re-exported (``X as X``) so sibling plugins
    # import them from this module, never from device_viewer.models.
    DeviceViewerMessageModel as DeviceViewerMessageModel,
)
from device_viewer.models.messages import (
    GeometryChangedMessage as GeometryChangedMessage,
)
from device_viewer.models.messages import (
    VolumeEstimateMessage as VolumeEstimateMessage,
)
from device_viewer.models.step_params_commit import (
    StepParamsCommitMessage as StepParamsCommitMessage,
)
from device_viewer.notification_consts import (
    # The kinds of notification live in their own module, re-exported here.
    CAMERA_ALIGNMENT_CATEGORY_ID as CAMERA_ALIGNMENT_CATEGORY_ID,
)
from device_viewer.notification_consts import (
    CAMERA_CAPTURES_CATEGORY_ID as CAMERA_CAPTURES_CATEGORY_ID,
)
from device_viewer.notification_consts import (
    CAPTURE_SESSION_WINDOW_S as CAPTURE_SESSION_WINDOW_S,
)
from device_viewer.notification_consts import (
    DROPBOT_MAINTENANCE_CATEGORY_ID as DROPBOT_MAINTENANCE_CATEGORY_ID,
)
from device_viewer.notification_consts import (
    NOTIFICATION_CATEGORY_SPECS as NOTIFICATION_CATEGORY_SPECS,
)
from dropbot_controller.consts import (
    CAPACITANCE_UPDATED,
    CHIP_INSERTED,
    DISABLED_CHANNELS_CHANGED,
    DROPBOT_CONNECTED,
    DROPBOT_DISCONNECTED,
    DROPLETS_DETECTED,
    HALTED,
    REALTIME_MODE_UPDATED,
)
from remote_join_status.consts import REMOTE_JOIN_RESYNC_REQUEST

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher
from microdrop_utils.file_handler import is_unsafe_path_part

# ---------------------------------------------------------------------------
# Package identity
# ---------------------------------------------------------------------------
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")
listener_name = f"{PKG}_listener"

# ---------------------------------------------------------------------------
# Pub/sub topics
# ---------------------------------------------------------------------------
# Device-viewer topics — canonical home (re-exported by protocol_grid.consts
# for back-compat). Once protocol_grid is deleted in PPT-9, these stay; the
# re-exports go away.
DEVICE_VIEWER_STATE_CHANGED = "ui/device_viewer/state_changed"
DEVICE_VIEWER_SCREEN_CAPTURE = "ui/device_viewer/screen_capture"
DEVICE_VIEWER_SCREEN_RECORDING = "ui/device_viewer/screen_recording"
DEVICE_VIEWER_CAMERA_ACTIVE = "ui/device_viewer/camera_active"
#: Request: select a camera source by its dropdown label and optionally turn
#: the camera on/off; answered on DEVICE_VIEWER_CAMERA_SOURCE_SELECTED.
DEVICE_VIEWER_CAMERA_SELECT_SOURCE = "ui/device_viewer/camera/select_source"
#: Signal: the outcome of a DEVICE_VIEWER_CAMERA_SELECT_SOURCE request.
DEVICE_VIEWER_CAMERA_SOURCE_SELECTED = "ui/device_viewer/camera/source_selected"
#: Signal: the device viewer's current camera selection and on/off state,
#: published on every change and after every select_source reply (see
#: CameraSelectSourceRequest).
DEVICE_VIEWER_CAMERA_STATE = "ui/device_viewer/camera/state"
DEVICE_VIEWER_MEDIA_CAPTURED = "ui/device_viewer/camera/media_captured"
# Another plugin sets the active camera's exposure/focus (CameraControlsRequest)
# and gets the camera's readback (CameraControlsApplied) — the Portable
# DropBot's fluorescence capture drives these per filter position.
DEVICE_VIEWER_CAMERA_SET_CONTROLS = "ui/device_viewer/camera/set_controls"
DEVICE_VIEWER_CAMERA_CONTROLS_APPLIED = "ui/device_viewer/camera/controls_applied"
# The camera panel's capture setup (resolution + camera properties) as
# CameraSettingsSnapshot, on every user edit and source selection; another
# plugin applies a stored setup with CameraSettingsRequest and gets
# CameraSettingsApplied back — the Capture protocol column keeps one per step.
DEVICE_VIEWER_CAMERA_SETTINGS = "ui/device_viewer/camera/settings"
DEVICE_VIEWER_CAMERA_APPLY_SETTINGS = "ui/device_viewer/camera/apply_settings"
DEVICE_VIEWER_CAMERA_SETTINGS_APPLIED = "ui/device_viewer/camera/settings_applied"
DEVICE_VIEWER_RECORDING_STATE = "ui/device_viewer/recording_state"
DEVICE_VIEWER_GEOMETRY_CHANGED = "ui/device_viewer/geometry_changed"
# The live volume readout (VolumeEstimateMessage), shown by the DropBot
# status pane; published only on changes above reading noise.
DEVICE_VIEWER_VOLUME_ESTIMATE = "ui/device_viewer/volume_estimate"
# Sidebar route preview/playback is running (payload "True"/"False"). Published
# by device_viewer's RouteExecutionService. Canonical home moved here from the
# deleted protocol_grid.consts in PPT-9 (#371).
ROUTES_EXECUTING = "ui/device_viewer/routes_executing"
CALIBRATION_DATA = "ui/calibration_data"

# Idle phase-navigation mode (#493): opt-in checkbox synced between the DV
# sidebar and the protocol tree. Payload "True"/"False". Published by
# whichever UI the user toggled; both subscribe (applying an equal value is
# a trait no-op, so echoes are harmless).
PHASE_NAVIGATION_MODE = "ui/phase_navigation_mode"
# Tree -> DV: navigate while idle-stepping. JSON payload:
# {"action": "prev" | "next" | "goto", "index": <int, goto only>}.
PHASE_NAVIGATION_REQUEST = "ui/device_viewer/phase_navigation_request"
# DV -> tree: current idle-nav position. JSON payload:
# {"phase_index": <0-based int>, "phase_total": <int>}; total 0 = no plan.
PHASE_NAVIGATION_STATE = "ui/device_viewer/phase_navigation_state"

# Device viewer -> every other device viewer (two frontends on one backend,
# e.g. a laptop joined to a portable): the actuated channels after each
# local change, realtime mode on or off. Display only — hardware actuation
# stays on the realtime-gated ELECTRODES_STATE_CHANGE.
DEVICE_VIEWER_ELECTRODES_MIRROR = "ui/device_viewer/electrodes_mirror"

# A device viewer that loaded a device -> every other device viewer: send me
# your actuated channels. Each answers with an ELECTRODES_MIRROR snapshot, so
# a joining laptop opens showing the portable's electrodes instead of none.
DEVICE_VIEWER_ELECTRODES_MIRROR_REQUEST = "ui/device_viewer/electrodes_mirror_request"

# Device viewer -> every other device viewer: the user loaded this device,
# load it too. The path is on the machine whose Redis this is (a joined
# laptop copies its file to the Pi first); a viewer on another machine
# copies the file down before loading it.
DEVICE_VIEWER_DEVICE_MIRROR = "ui/device_viewer/device_mirror"

# A joining device viewer -> every other device viewer: send me your device.
# Each answers with a DEVICE_MIRROR, so a joining laptop opens the Pi's.
DEVICE_VIEWER_DEVICE_MIRROR_REQUEST = "ui/device_viewer/device_mirror_request"

# A portable's device viewer (not joined) -> a joined laptop: its live camera
# alignment, after each change and on request. The laptop puts it on the
# "Portable camera" feed only, never on its own cameras.
DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR = "ui/device_viewer/camera_alignment_mirror"

# A joined laptop starting the portable camera feed -> the portable: send me
# your camera alignment. Answered with a CAMERA_ALIGNMENT_MIRROR.
DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR_REQUEST = (
    "ui/device_viewer/camera_alignment_mirror_request"
)

# A joined laptop -> the portable: replace your camera alignment with this
# one. Sent only by the laptop user's confirmed "Apply to Portable"; the
# portable applies it as a local edit and answers with a MIRROR once.
DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH = "ui/device_viewer/camera_alignment_push"

# The portable -> the laptop whose CAMERA_ALIGNMENT_PUSH it answers: whether
# the push was applied, and why not when refused.
DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH_RESULT = (
    "ui/device_viewer/camera_alignment_push_result"
)

# Device viewer -> every other device viewer: the whole of one layout domain
# (routes, zones, user-disabled channels or layer opacities) once a local
# change settles, or in answer to a LAYOUT_MIRROR_REQUEST. Applied only by a
# viewer that shows something else and, but for the opacities, has the same
# device loaded; never sent back.
DEVICE_VIEWER_LAYOUT_MIRROR = "ui/device_viewer/layout_mirror"

# A joined laptop that loaded a device -> the portable: send me your routes,
# zones, disabled channels and layer opacities. Answered with one
# LAYOUT_MIRROR per domain.
DEVICE_VIEWER_LAYOUT_MIRROR_REQUEST = "ui/device_viewer/layout_mirror_request"

# Sidebar route-executor execution params -> the selected protocol step.
# Published by the DV commit button; consumed by the active protocol widget
# (pluggable_protocol_tree sync controller; protocol_grid keeps its own
# duplicated literal until PPT-9 deletes it). Schema:
# device_viewer/models/step_params_commit.py.
STEP_PARAMS_COMMIT = "ui/device_viewer/step_params_commit"

# Every sidebar setting a step stores: the commit message's fields bar the
# step id. The sidebar's dirty check, step load, and commit all read this,
# so a setting added to the message is covered by each (#969).
STEP_PARAM_NAMES = tuple(
    name for name in StepParamsCommitMessage.model_fields if name != "step_id"
)

# Quiet period after the last sidebar edit before auto-commit writes it to
# the selected step, so a held spinner publishes once, not per tick.
AUTO_COMMIT_DEBOUNCE_MS = 300

# Ask the Device viewer to load an SVG. Lets other plugins (e.g. the legacy
# protocol import) switch devices without reaching into this one.
DEVICE_VIEWER_LOAD_SVG_REQUEST = "ui/device_viewer/load_svg_request"

# Shared topics used by device_viewer actor subscriptions. Defined here as
# literals (rather than imported from protocol_grid.consts) to avoid the
# circular import that would otherwise form now that protocol_grid.consts
# re-exports the device_viewer topics above. Duplicated as literals in
# protocol_grid.consts; safe to consolidate once PPT-9 deletes protocol_grid.
PROTOCOL_GRID_DISPLAY_STATE = "ui/protocol_grid/display_state"
PROTOCOL_RUNNING = "microdrop/protocol_running"
# Literal here (matching PROTOCOL_TREE_DISPLAY_STATE below) to avoid importing
# microdrop_application.consts. Canonical home is microdrop_application.consts;
# value must stay in sync. Keeps the viewer editable mid-run in Advanced Mode (#434).
ADVANCED_MODE_CHANGE = "microdrop/advanced_mode_change"
# Literal here to avoid circular import: pluggable_protocol_tree.consts
# imports from this module. NB: last segment must be unique vs
# PROTOCOL_GRID_DISPLAY_STATE — the dramatiq listener base dispatches by
# topic.split("/")[-1], so two topics ending in "display_state" collide on
# the same handler. Underscore-joined keeps dispatch routed to
# _on_protocol_tree_display_state_triggered.
PROTOCOL_TREE_DISPLAY_STATE = "ui/protocol_tree_display_state"

# Topics the plugin's actor subscribes to.
ACTOR_TOPIC_DICT = {
    listener_name: [
        CHIP_INSERTED,
        REALTIME_MODE_UPDATED,
        PROTOCOL_GRID_DISPLAY_STATE,
        CAPACITANCE_UPDATED,
        DEVICE_VIEWER_SCREEN_CAPTURE,
        DEVICE_VIEWER_CAMERA_SET_CONTROLS,
        DEVICE_VIEWER_CAMERA_APPLY_SETTINGS,
        DEVICE_VIEWER_CAMERA_ACTIVE,
        DEVICE_VIEWER_CAMERA_SELECT_SOURCE,
        DEVICE_VIEWER_SCREEN_RECORDING,
        DROPLETS_DETECTED,
        PROTOCOL_RUNNING,
        ADVANCED_MODE_CHANGE,
        DROPBOT_DISCONNECTED,
        DROPBOT_CONNECTED,
        DISABLED_CHANNELS_CHANGED,
        HALTED,
        PROTOCOL_TREE_DISPLAY_STATE,
        DEVICE_VIEWER_LOAD_SVG_REQUEST,
        PHASE_NAVIGATION_MODE,
        PHASE_NAVIGATION_REQUEST,
        # Another frontend's actuated channels, mirrored onto this view.
        DEVICE_VIEWER_ELECTRODES_MIRROR,
        # Another frontend's device viewer asking for this one's channels.
        DEVICE_VIEWER_ELECTRODES_MIRROR_REQUEST,
        # Another frontend's device load, and its request for this one's.
        DEVICE_VIEWER_DEVICE_MIRROR,
        DEVICE_VIEWER_DEVICE_MIRROR_REQUEST,
        # A portable's camera alignment, a joined laptop's request for it,
        # and a joined laptop's confirmed replacement of it.
        DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR,
        DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR_REQUEST,
        DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH,
        DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH_RESULT,
        # Another frontend's routes, zones or disabled channels, and a
        # joined laptop's request for this one's.
        DEVICE_VIEWER_LAYOUT_MIRROR,
        DEVICE_VIEWER_LAYOUT_MIRROR_REQUEST,
        # A joined laptop's link to the portable is back: ask again.
        REMOTE_JOIN_RESYNC_REQUEST,
        # Note: DEVICE_VIEWER_GEOMETRY_CHANGED is published BY the DV;
        # the DV does not consume it. The pluggable_protocol_tree
        # controller subscribes via SYNC_ACTOR_TOPIC_DICT. Likewise
        # DEVICE_VIEWER_CAMERA_SOURCE_SELECTED / DEVICE_VIEWER_CAMERA_STATE
        # are only published here, for the requester to subscribe to.
    ]
}


# ---------------------------------------------------------------------------
# Topic payloads
# ---------------------------------------------------------------------------
class ElectrodesMirrorMessage(BaseModel):
    """Payload for DEVICE_VIEWER_ELECTRODES_MIRROR."""

    # Uuid of the publishing device viewer model, so it can skip its echo.
    origin: str

    channels: list[int]


class ElectrodesMirrorRequestMessage(BaseModel):
    """Payload for DEVICE_VIEWER_ELECTRODES_MIRROR_REQUEST."""

    # Uuid of the asking device viewer model, so it does not answer itself.
    origin: str


class DeviceMirrorMessage(BaseModel):
    """Payload for DEVICE_VIEWER_DEVICE_MIRROR."""

    # Uuid of the publishing device viewer model, so it can skip its echo.
    origin: str

    # The device file's name and the SHA-256 of its content: a viewer that
    # already shows that content does not load it again.
    file_name: str
    sha256: str

    # Absolute path of the file on the machine whose Redis this is.
    path: str

    # Both may come from another machine and are made into paths here: a
    # joined laptop copies the device into its cache under the path's name.
    @field_validator("file_name")
    @classmethod
    def _plain_file_name(cls, file_name):

        if is_unsafe_path_part(file_name):
            raise ValueError(f"not a plain file name: {file_name!r}")

        return file_name

    @field_validator("path")
    @classmethod
    def _absolute_path_without_climbing(cls, path):
        windows_path = PureWindowsPath(path)

        if not (PurePosixPath(path).is_absolute() or windows_path.is_absolute()):
            raise ValueError(f"not an absolute path: {path!r}")

        # The Windows parse splits on both separators.
        if "\0" in path or any(part in (".", "..") for part in windows_path.parts):
            raise ValueError(f"climbs out of its folder: {path!r}")

        return path


class DeviceMirrorRequestMessage(BaseModel):
    """Payload for DEVICE_VIEWER_DEVICE_MIRROR_REQUEST."""

    # Uuid of the asking device viewer model, so it does not answer itself.
    origin: str


class CameraAlignmentMirrorMessage(BaseModel):
    """Payload for DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR and _PUSH."""

    # Uuid of the publishing device viewer model, so it can skip its echo.
    origin: str

    # The device the scene quad belongs to (its file stem).
    device_key: str

    # [w, h] of the frame the camera quad's pixels are in: the portable's
    # camera frame (a laptop scales it to the stream's and back).
    frame_size: list[float]

    # The four reference corners: in camera pixels, and where they land on
    # the device scene.
    camera_quad: list[list[float]]
    scene_quad: list[list[float]]


class CameraAlignmentMirrorRequestMessage(BaseModel):
    """Payload for DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR_REQUEST."""

    # Uuid of the asking device viewer model, so it does not answer itself.
    origin: str


class CameraAlignmentPushResultMessage(BaseModel):
    """Payload for DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH_RESULT."""

    # Uuid of the device viewer whose push this answers: only it shows it.
    origin: str

    accepted: bool

    # Why the push was refused; "" when accepted.
    reason: str = ""


#: What a LAYOUT_MIRROR carries: each domain is sent whole, on its own.
LayoutMirrorDomain = Literal["routes", "zones", "disabled_channels", "alpha"]
LAYOUT_MIRROR_DOMAINS = get_args(LayoutMirrorDomain)

#: Domains that belong to the loaded device. The layer opacities ("alpha")
#: are a display preference, applied whatever device is loaded.
DEVICE_LAYOUT_MIRROR_DOMAINS = ("routes", "zones", "disabled_channels")


class LayoutMirrorMessage(BaseModel):
    """Payload for DEVICE_VIEWER_LAYOUT_MIRROR."""

    # Uuid of the publishing device viewer model, so it can skip its echo.
    origin: str

    domain: LayoutMirrorDomain

    # SHA-256 of the sender's device as the device mirror exchanged it: a
    # viewer with another device loaded skips the message, unless its
    # domain is device-free ("" when the sender has none loaded).
    device_sha256: str

    # SHA-256 of the snapshot's canonical JSON: a viewer already showing
    # that content skips the message.
    sha256: str

    # The domain's revision, one past the highest the sender sent or
    # applied, with the origin breaking ties: a viewer applies only a
    # (revision, origin) above the one it shows, so edits made on both
    # sides at once end the same on both.
    revision: int = 0

    # The protocol step whose routes a "routes" snapshot holds, "" for free
    # mode: a viewer showing another step's routes, or free mode's, skips it.
    step_id: str = ""

    # The domain's whole state: route layers, zone types and regions, the
    # sorted user-disabled channels, or each opacity row's values by key.
    snapshot: list | dict


class LayoutMirrorRequestMessage(BaseModel):
    """Payload for DEVICE_VIEWER_LAYOUT_MIRROR_REQUEST."""

    # Uuid of the asking device viewer model, so it does not answer itself.
    origin: str


# ---------------------------------------------------------------------------
# Publishers
# ---------------------------------------------------------------------------
device_viewer_recording_state_publisher = RecordingStatePublisher(
    topic=DEVICE_VIEWER_RECORDING_STATE
)

# ---------------------------------------------------------------------------
# app_globals keys (stored in APP_GLOBALS_REDIS_HASH via the redis client)
# ---------------------------------------------------------------------------
CHANNEL_AREAS_KEY = "channel_electrode_areas_scaled_map"  # channel areas
FILLER_CAPACITANCE_KEY = "filler_capacitance_over_area"  # filler calibration
LIQUID_CAPACITANCE_KEY = "liquid_capacitance_over_area"  # liquid calibration
DEVICE_SVG_PATH_KEY = "microdrop.device_svg.path"  # the active svg file path
DEVICE_REPO_DIR_KEY = "microdrop.device_repo.dir"  # the user device-SVG repo directory
MEDIA_CAPTURES_KEY = "media_captures"  # serialised camera captures for the active run.
DEVICE_VIEWER_RECORDING_ACTIVE_KEY = "device_viewer.recording_active"  # recording state
ZONES_KEY = "microdrop.device.zones"  # JSON snapshot of zone types + regions
# Sorted list of the channels the user disabled in the device viewer; every
# hardware backend drops them from actuation and droplet-detection requests.
USER_DISABLED_CHANNELS_KEY = "microdrop.device.user_disabled_channels"

# Mirrors the live recording state to app_globals (see
# DEVICE_VIEWER_RECORDING_ACTIVE_KEY).
recording_state_model = RecordingStateModel(
    globals_key=DEVICE_VIEWER_RECORDING_ACTIVE_KEY
)

# Fires with the saved file's path when a capture finishes writing — the
# event-driven alternative to polling the captures folder (e.g. the
# fluorescence image viewer refreshes on it).
media_capture_event_model = MediaCaptureEventModel()

# Mirrors the user-disabled channels to app_globals (written by the
# electrodes model) and filters backend requests against them.
user_disabled_channels_mirror = UserDisabledChannelsMirror(
    globals_key=USER_DISABLED_CHANNELS_KEY
)

# Validated publishers for the camera seam. media_captured_publisher is fed
# by the capture path itself (see services/media_capture_cache.py) so the run
# report gets each file live, not only from the app_globals bucket at flush.
camera_controls_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_SET_CONTROLS, validator_class=CameraControlsRequest
)
camera_controls_applied_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_CONTROLS_APPLIED,
    validator_class=CameraControlsApplied,
)
camera_settings_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_SETTINGS, validator_class=CameraSettingsSnapshot
)
camera_apply_settings_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_APPLY_SETTINGS, validator_class=CameraSettingsRequest
)
camera_settings_applied_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_SETTINGS_APPLIED,
    validator_class=CameraSettingsApplied,
)
media_captured_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_MEDIA_CAPTURED, validator_class=MediaCaptureMessageModel
)
camera_select_source_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_SELECT_SOURCE,
    validator_class=CameraSelectSourceRequest,
)
camera_source_selected_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_SOURCE_SELECTED,
    validator_class=CameraSourceSelected,
)
camera_state_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_STATE, validator_class=CameraState
)
volume_estimate_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_VOLUME_ESTIMATE, validator_class=VolumeEstimateMessage
)
electrodes_mirror_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_ELECTRODES_MIRROR, validator_class=ElectrodesMirrorMessage
)
electrodes_mirror_request_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_ELECTRODES_MIRROR_REQUEST,
    validator_class=ElectrodesMirrorRequestMessage,
)
device_mirror_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_DEVICE_MIRROR, validator_class=DeviceMirrorMessage
)
device_mirror_request_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_DEVICE_MIRROR_REQUEST,
    validator_class=DeviceMirrorRequestMessage,
)
camera_alignment_mirror_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR,
    validator_class=CameraAlignmentMirrorMessage,
)
camera_alignment_mirror_request_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_ALIGNMENT_MIRROR_REQUEST,
    validator_class=CameraAlignmentMirrorRequestMessage,
)
camera_alignment_push_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH,
    validator_class=CameraAlignmentMirrorMessage,
)
camera_alignment_push_result_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_CAMERA_ALIGNMENT_PUSH_RESULT,
    validator_class=CameraAlignmentPushResultMessage,
)
layout_mirror_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_LAYOUT_MIRROR, validator_class=LayoutMirrorMessage
)
layout_mirror_request_publisher = ValidatedTopicPublisher(
    topic=DEVICE_VIEWER_LAYOUT_MIRROR_REQUEST,
    validator_class=LayoutMirrorRequestMessage,
)

APP_GLOBALS_KEYS = [
    CHANNEL_AREAS_KEY,
    FILLER_CAPACITANCE_KEY,
    LIQUID_CAPACITANCE_KEY,
    DEVICE_SVG_PATH_KEY,
    DEVICE_REPO_DIR_KEY,
    MEDIA_CAPTURES_KEY,
    DEVICE_VIEWER_RECORDING_ACTIVE_KEY,
    ZONES_KEY,
    USER_DISABLED_CHANNELS_KEY,
]

# ---------------------------------------------------------------------------
# Capture file layout (under the experiment directory). Other plugins may
# import these to LOCATE captures (e.g. the fluorescence image viewer);
# only the device viewer writes them.
# ---------------------------------------------------------------------------
CAPTURES_DIR_NAME = "captures"
RECORDINGS_DIR_NAME = "recordings"
# Unprocessed (16-bit) sensor frames from provider feeds, saved alongside
# every display capture under captures/.
RAW_CAPTURES_SUBDIR = "16bit_raw"

# ---------------------------------------------------------------------------
# GUI configuration
# ---------------------------------------------------------------------------
DEVICE_VIEWER_SIDEBAR_WIDTH = 290
LAYERS_VIEW_MIN_HEIGHT = 250
ZONES_VIEW_MIN_HEIGHT = 250

# Default electrode channel count; configurable in Device Viewer preferences.
NUMBER_OF_CHANNELS = 120

# Widest slug the route sidebar allows, route electrode included (#682):
# the two lane counts may add up to one less. Configurable in preferences.
MAX_SLUG_WIDTH = 5

# device view zoom sensitivity
ZOOM_SENSITIVITY = 5
# device view margin when auto fit
AUTO_FIT_MARGIN_SCALE = 95

# The device viewer's preferences node (DeviceViewerPreferences).
PREFERENCES_PATH = "microdrop.device_viewer"

# ---------------------------------------------------------------------------
# Gamepad support moved to gamepad-microdrop-plugin (#783). On start the
# device viewer moves the gamepad_* keys its node used to hold onto the
# plugin's node, once. The path is a literal: the plugin lives in its own
# repo and core never imports it (it must equal the plugin's
# gamepad_controls.consts.PREFERENCES_PATH).
# ---------------------------------------------------------------------------
GAMEPAD_PLUGIN_PREFERENCES_PATH = "microdrop.gamepad_controls"

# Copied verbatim; the plugin keeps the key names.
GAMEPAD_MOVED_PREFERENCE_KEYS = (
    "gamepad_btn_clear",
    "gamepad_btn_find",
    "gamepad_btn_split",
    "gamepad_btn_add",
    "gamepad_btn_remove",
    "gamepad_btn_realtime",
    "gamepad_debounce_move_split",
    "gamepad_debounce_add_remove",
    "gamepad_debounce_find",
    "gamepad_debounce_realtime",
    "gamepad_axis_threshold",
)

# Removed without a copy: loading the plugin's group now turns it on.
GAMEPAD_DROPPED_PREFERENCE_KEYS = ("gamepad_enabled",)

# Set on this plugin's node once the move has run.
GAMEPAD_PREFERENCES_MOVED_KEY = "gamepad_preferences_moved"

# Sidecar written next to every recording by NativeVideoRecorder: the video
# item's alignment geometry, letting viewers reproduce the device-aligned
# (perspective-warped) view of the raw camera file on demand.
RECORDING_TRANSFORM_SIDECAR_SUFFIX = ".transform.json"

# Sidecar written next to every recording alongside the transform sidecar:
# the device's electrode geometry in scene coordinates plus the timeline of
# actuated channels, letting the recording viewer redraw the device viewer's
# outline and actuations over the device-aligned video. Bump the version on
# any incompatible schema change.
RECORDING_OVERLAY_SIDECAR_SUFFIX = ".overlay.json"
RECORDING_OVERLAY_SIDECAR_VERSION = 1

# Poster written next to a recording when it stops: the last frame shown,
# small, for the recording's notification card. Not a recording container,
# so the Recording Viewer does not list it.
RECORDING_POSTER_SUFFIX = ".poster.jpg"
RECORDING_POSTER_LONGEST_SIDE = 320

# ---------------------------------------------------------------------------
# Video recording preferences (camera preferences node). The recorder is
# rebuilt from these at every recording start, so changes apply live.
# ---------------------------------------------------------------------------
RECORDER_BACKEND_QT = "Qt MediaRecorder (hardware)"
RECORDER_BACKEND_FFMPEG = "FFmpeg process"

# Qt recorder container choices (drive both the QMediaFormat and the
# recording file extension).
QT_RECORDER_FORMAT_MP4 = "MP4"
QT_RECORDER_FORMAT_MKV = "MKV"

# FFmpeg-process recorder encoding choices. fps, resolution and pixel
# format are always taken from the camera, never from preferences.
FFMPEG_CONTAINERS = ("mkv", "mp4")
FFMPEG_VIDEO_CODECS = ("libx264", "libx265")
FFMPEG_PRESETS = (
    "ultrafast",
    "superfast",
    "veryfast",
    "faster",
    "fast",
    "medium",
    "slow",
    "slower",
    "veryslow",
)
FFMPEG_DEFAULT_CRF = 17

#: Qt/MKV recording quality tiers, easiest first: Auto is the recommended
#: rate for the class (same as Medium — the sweet spot of the commonly
#: recommended H.264 delivery bitrates), Low..Ultra span that range.
RECORDING_BITRATE_TIERS = ("Auto", "Low", "Medium", "High", "Ultra")

#: Resolution class label -> (CameraPreferences trait, {tier: Mbps}).
RECORDING_BITRATE_CLASSES = {
    "1080p @ 30 fps": (
        "qt_bitrate_1080p30_tier",
        {"Auto": 4.5, "Low": 3, "Medium": 4.5, "High": 6, "Ultra": 8},
    ),
    "1080p @ 60 fps": (
        "qt_bitrate_1080p60_tier",
        {"Auto": 6, "Low": 4.5, "Medium": 6, "High": 7.5, "Ultra": 9},
    ),
    "4K @ 24/30 fps": (
        "qt_bitrate_4k30_tier",
        {"Auto": 20, "Low": 15, "Medium": 20, "High": 25, "Ultra": 30},
    ),
    "4K @ 60 fps": (
        "qt_bitrate_4k60_tier",
        {"Auto": 45, "Low": 35, "Medium": 45, "High": 55, "Ultra": 70},
    ),
}
# Class-matching thresholds for the ACTUAL camera format at record time.
RECORDING_4K_MIN_HEIGHT = 1600  # frames at least this tall use the 4K classes
RECORDING_60FPS_MIN_FPS = 45  # at least this fps uses the 60 fps classes
#: Recording is refused for camera formats slower than this.
MIN_RECORDING_FPS = 20

# ---------------------------------------------------------------------------
# Camera preview
# ---------------------------------------------------------------------------
# The camera dropdown's last entry: no source. Selected by a
# CameraSelectSourceRequest with label "" (CameraState reports it as "").
NO_CAMERA_LABEL = "<No Camera>"

# How long a select_source reply waits for a just-started provider feed's
# outcome: its first feed.error fails the request, its optional
# feed.started (or this timeout running out) answers ok.
CAMERA_FEED_START_TIMEOUT_MS = 3000

# Ceiling for frames forwarded to the device view's video item. Every frame
# composited under the electrodes is a full-scene repaint, and the preview
# doesn't need camera rate to be useful — recordings are unaffected (the
# recorder taps the capture session's own sink at full rate).
CAMERA_PREVIEW_MAX_FPS = 20

# Gap between discarding a stopped libcamera camera's stack and building
# the new one, so Qt has destroyed the old sink (and its last frame) first.
LIBCAMERA_REBUILD_GAP_MS = 50

# Time a started libcamera camera has to deliver its first frame before the
# stall is logged (it is not retried: a retry against a leaked camera crashes).
LIBCAMERA_FIRST_FRAME_TIMEOUT_MS = 3000

# Delay after a libcamera camera starts streaming before a format chosen
# while it was off is applied: libcamerasrc aborts on a format change
# before its stream has settled.
PENDING_FORMAT_DELAY_MS = 2000

# Quiet time after a libcamera image-control change before the camera is
# restarted to apply it: libcamerasrc applies control changes only when it
# starts, so a burst of changes coalesces into one restart.
LIBCAMERA_CONTROL_RESTART_DEBOUNCE_MS = 400

# Quiet time after a user edit of the camera settings (a dragged image
# control or focus slider) before the snapshot is published, so a drag
# stores one setup into the selected protocol steps, not one per frame.
CAMERA_SETTINGS_PUBLISH_INTERVAL_S = 0.3

# Smallest (width, height) offered in the resolution combo: libcamera
# advertises placeholder sizes such as 32x32 that the GStreamer video
# output cannot start on.
CAMERA_MIN_RESOLUTION = (320, 240)

# The resolutions the combo shows by default, by their common names; every
# other size the camera offers sits behind the "Show all" entry.
COMMON_RESOLUTION_NAMES = {
    (640, 480): "SD",
    (1280, 720): "HD",
    (1920, 1080): "FHD",
    (2048, 1080): "2K",
    (2560, 1440): "QHD",
    (3840, 2160): "4K",
    (4096, 2160): "4K DCI",
}

# Combo entries that switch between the common and the full resolution list;
# they carry no camera format.
SHOW_ALL_RESOLUTIONS_LABEL = "Show all resolutions\u2026"
SHOW_COMMON_RESOLUTIONS_LABEL = "Show common resolutions\u2026"

# Picking a size wider or taller than this (Full HD) warns once that it can
# slow the app down; the warning can be suppressed from the preferences.
HIGH_RESOLUTION_WARNING_THRESHOLD = (1920, 1080)

# Cameras whose descriptions contain one of these never get the native
# (DirectShow/v4l2) camera properties: the fluorescence plugin drives ZWO ASI
# cameras through their own SDK and dock pane, and ZWO's optional DirectShow
# driver would otherwise list them as webcams too.
NATIVE_CAMERA_PROPERTIES_EXCLUDED = ("ZWO",)

# Shown in the Camera Properties area while the selected camera's properties
# are still being looked up (DirectShow, in the background).
CAMERA_PROPERTIES_LOADING_TEXT = "Loading camera properties…"

# Camera pixel formats, as Qt names them without the "Format_" prefix.
#: Ranked in place of the preferred video format for a libcamera source
#: (Raspberry Pi CSI camera), which never offers JPEG.
LIBCAMERA_PIXEL_FORMAT = "NV12"
#: Within a resolution, the order the non-preferred pixel formats are
#: offered in; any other format (e.g. Y8 greyscale) comes after these.
FALLBACK_PIXEL_FORMATS = ("NV12", "YUV420P", "YUYV", "BGRX8888", "RGBX8888")
#: Never offered on a Raspberry Pi: libcamera's PiSP pipeline asserts on
#: YVU420, aborting the whole process.
RPI_UNSUPPORTED_PIXEL_FORMATS = ("YV12",)

# ---------------------------------------------------------------------------
# Camera focus
# ---------------------------------------------------------------------------
# While the focus slider is dragged, its latest position is written at most
# this often (s): a v4l2 focus write runs a v4l2-ctl process.
FOCUS_WRITE_INTERVAL_S = 0.1

# Autofocus contrast sweep: positions of the coarse pass across the whole
# focus range, then new positions of the fine pass between the best coarse
# position's neighbours.
AUTOFOCUS_COARSE_STEPS = 12
AUTOFOCUS_FINE_STEPS = 8

# Camera frames dropped after each lens move before measuring (pipeline
# latency plus lens settling), and frames averaged per position.
AUTOFOCUS_SETTLE_FRAMES = 4
AUTOFOCUS_SAMPLES_PER_POSITION = 2

# Sharpness is measured on the frame's centre half, downscaled to at most
# this width, which keeps a measurement within a few ms on the GUI thread.
AUTOFOCUS_SAMPLE_WIDTH_PX = 320

# A sweep that has not finished by then is cancelled (the camera stopped
# delivering frames); a full sweep takes a few seconds.
AUTOFOCUS_TIMEOUT_S = 30.0

# ---------------------------------------------------------------------------
# Live Histogram pane: an exposure aid sampling the live camera feed
# ---------------------------------------------------------------------------
# One bin per 8-bit intensity level.
LIVE_HISTOGRAM_BINS = 256

# Refresh rate (Hz) of the pane's sampling: spinner bounds and default. The
# ceiling is the preview's, as the video item never holds more frames than
# that per second.
LIVE_HISTOGRAM_RATE_BOUNDS_HZ = (1, CAMERA_PREVIEW_MAX_FPS)
LIVE_HISTOGRAM_DEFAULT_RATE_HZ = 8

# Poll interval while there is no frame, or no new one, to sample.
LIVE_HISTOGRAM_IDLE_INTERVAL_MS = 1000

# A frame whose histogram has not changed for this long is reported as idle
# (a stopped camera leaves its last frame on the video item).
LIVE_HISTOGRAM_IDLE_AFTER_S = 2.0

# Frames are downscaled to this width before binning, which keeps sampling
# within a few ms on the GUI thread (the Pi runs it too).
LIVE_HISTOGRAM_SAMPLE_WIDTH_PX = 320

# Rec. 601 luma weights (R, G, B) scaled to sum to 256, for integer luma.
LIVE_HISTOGRAM_LUMA_WEIGHTS = (77, 150, 29)

# A clipping cue lights when more than this share (%) of the pixels sit in
# the darkest or the brightest bin.
LIVE_HISTOGRAM_CLIP_WARN_PCT = 0.5

# Percentiles bounding the reported intensity range.
LIVE_HISTOGRAM_RANGE_PERCENTILES = (1, 99)

# Fills of the red, green, and blue channel histograms: near-primaries, so
# the overlaid channels add up to white on a dark background.
LIVE_HISTOGRAM_CHANNEL_COLORS = ("#ff3b3b", "#3bd83b", "#3b7bff")

# Plot styles: filled step bars per level, or the density curve (one
# polyline per channel, cheaper to draw), and the default.
LIVE_HISTOGRAM_PLOT_STYLES = ("bars", "curve")
LIVE_HISTOGRAM_DEFAULT_PLOT_STYLE = "bars"

# Width (bins) of the moving average that smooths the density curve.
LIVE_HISTOGRAM_CURVE_SMOOTHING_BINS = 3

# The plot's minimum size and its padding around the plot area (px).
LIVE_HISTOGRAM_PLOT_MIN_SIZE_PX = (200, 110)
LIVE_HISTOGRAM_PLOT_MARGIN_PX = 6

# Clipping cue columns are at least this wide (px), however narrow a bin is.
LIVE_HISTOGRAM_CLIP_CUE_MIN_WIDTH_PX = 4

# The region of the frame the histogram covers, as frame fractions (left,
# top, right, bottom): fractions keep a region in place across camera
# resolution and preview size changes. The whole frame until one is picked.
LIVE_HISTOGRAM_FULL_FRAME_REGION = (0.0, 0.0, 1.0, 1.0)

# A region side spans at least this share of the frame, and a fresh drag
# shorter than it draws nothing (a stray click keeps the region).
LIVE_HISTOGRAM_REGION_MIN_FRACTION = 0.02

# Region picker: a press this close (view px) to an edge or corner grabs it.
LIVE_HISTOGRAM_REGION_GRAB_PX = 10

# Region picker look: the frame and its corner dots (the alignment tool's
# orange, so the two pickers read alike), and the shade over the frame
# outside the region.
LIVE_HISTOGRAM_REGION_FRAME_COLOR_HEX = "#ffa000"
LIVE_HISTOGRAM_REGION_FRAME_WIDTH_PX = 2
LIVE_HISTOGRAM_REGION_HANDLE_COLOR_HEX = "#ff6400"
LIVE_HISTOGRAM_REGION_HANDLE_RING_COLOR_HEX = "#ffffff"
LIVE_HISTOGRAM_REGION_HANDLE_RADIUS_PX = 6
LIVE_HISTOGRAM_REGION_SHADE_COLOR_HEX = "#000000"
LIVE_HISTOGRAM_REGION_SHADE_ALPHA = 0.5

# Region picker window's opening size (px).
LIVE_HISTOGRAM_REGION_DIALOG_SIZE_PX = (900, 640)

# ---------------------------------------------------------------------------
# Camera-alignment dialog (endpoint / outline panes)
# ---------------------------------------------------------------------------
#: QuadOverlay defaults. Colors are '#rrggbb' hex strings — the same
#: format the alignment preferences persist.
ALIGNMENT_QUAD_COLOR_HEX = "#ffa000"
ALIGNMENT_HANDLE_COLOR_HEX = "#ff6400"
ALIGNMENT_HANDLE_RING_COLOR_HEX = "#ffffff"
ALIGNMENT_HANDLE_RADIUS_PX = 8
ALIGNMENT_FRAME_WIDTH_PX = 3
ALIGNMENT_SNAP_RADIUS_PX = 100

#: The view-all-snappable-corners markers (toggled per pane): dot
#: size is in VIEW pixels (cosmetic pen — constant at any zoom).
ALIGNMENT_SNAP_MARKER_COLOR_HEX = "#00e5ff"
ALIGNMENT_SNAP_MARKER_ALPHA = 0.6
ALIGNMENT_SNAP_MARKER_SIZE_PX = 6

#: The active corner dot (the one pressed or hovered, highlighted in
#: both panes): a ring plus a translucent halo. Colour, alpha and ring
#: size (a multiple of the dot radius) are sidebar settings with these
#: defaults; the halo follows the ring at a fixed size ratio and opacity.
ALIGNMENT_ACTIVE_COLOR_HEX = ALIGNMENT_HANDLE_COLOR_HEX
ALIGNMENT_ACTIVE_ALPHA = 1.0
ALIGNMENT_ACTIVE_RING_SCALE = 1.7
ALIGNMENT_ACTIVE_RING_WIDTH_PX = 3
ALIGNMENT_ACTIVE_HALO_TO_RING_RATIO = 2.4 / 1.7
ALIGNMENT_ACTIVE_HALO_ALPHA = 0.3

#: The number (1-4) drawn beside each corner dot, in the dot's colour:
#: font pixel size as a multiple of the dot radius, with a floor so it
#: stays readable on small dots.
ALIGNMENT_LABEL_SCALE = 1.6
ALIGNMENT_LABEL_MIN_PX = 10

#: Opacity of the dot numbers (a sidebar setting); 0 hides them.
ALIGNMENT_NUMBER_ALPHA = 1.0

#: Bounds shared by the preference Range traits and the settings-sidebar
#: spinners (one source, so they cannot drift apart).
ALIGNMENT_SNAP_RADIUS_MIN_PX, ALIGNMENT_SNAP_RADIUS_MAX_PX = 0, 200
ALIGNMENT_HANDLE_RADIUS_MIN_PX, ALIGNMENT_HANDLE_RADIUS_MAX_PX = 2, 40
ALIGNMENT_FRAME_WIDTH_MIN_PX, ALIGNMENT_FRAME_WIDTH_MAX_PX = 1, 20
ALIGNMENT_SNAP_MARKER_SIZE_MIN_PX, ALIGNMENT_SNAP_MARKER_SIZE_MAX_PX = 1, 30
ALIGNMENT_ACTIVE_RING_SCALE_MIN, ALIGNMENT_ACTIVE_RING_SCALE_MAX = 1.0, 4.0

#: Width of the offscreen device-SVG render behind the endpoint pane —
#: enough resolution to zoom into electrode corners without an
#: excessive image.
ALIGNMENT_DEVICE_RENDER_WIDTH_PX = 1400

#: The margin around the electrodes in that render, as a fraction of the
#: device's larger side, so edge outlines do not clip. The padded rect is
#: also the device scene rect presets keep.
ALIGNMENT_DEVICE_RENDER_MARGIN = 0.02

#: The device viewer's cache directory, under ETSConfig.application_home
#: (resolved at run time: the application configures ETSConfig first).
DEVICE_VIEWER_CACHE_DIRNAME = ".device_viewer_cache"
CAMERA_ENDPOINTS_FILENAME = "camera_endpoints.json"

# ---------------------------------------------------------------------------
# Camera-alignment presets
# ---------------------------------------------------------------------------
#: The presets library: one JSON file in this directory under
#: ETSConfig.application_home (resolved at run time, like the endpoints).
CAMERA_ALIGNMENT_DIRNAME = "camera_alignment"
ALIGNMENT_PRESETS_FILENAME = "alignment_presets.json"

#: The file's schema; a file written by a newer schema opens read-only.
#: Version 2 added camera ids, camera scopes and the last-used records.
ALIGNMENT_PRESETS_SCHEMA_VERSION = 2

#: Record kinds: a user-saved preset, and the alignment last used with one
#: camera on one device (kept automatically, never listed as a preset).
ALIGNMENT_PRESET_KIND_NAMED = "named"
ALIGNMENT_PRESET_KIND_LAST_USED = "last_used"

#: Scopes — which setups a preset applies to: its camera on its device,
#: its device through any camera, or its camera on any device.
ALIGNMENT_PRESET_SCOPE_CAMERA_DEVICE = "camera_device"
ALIGNMENT_PRESET_SCOPE_DEVICE = "device"
ALIGNMENT_PRESET_SCOPE_CAMERA = "camera"

#: How each scope reads in the window, in the order the choices list them.
ALIGNMENT_PRESET_SCOPE_LABELS = {
    ALIGNMENT_PRESET_SCOPE_CAMERA_DEVICE: "This camera + device",
    ALIGNMENT_PRESET_SCOPE_DEVICE: "This device, any camera",
    ALIGNMENT_PRESET_SCOPE_CAMERA: "This camera, any device",
}

#: Where udev links each V4L2 node under a name fixed by its USB port.
V4L2_BY_PATH_DIR = "/dev/v4l/by-path"

#: Where the kernel names each V4L2 node's card (``<node>/name``).
V4L2_SYSFS_DIR = "/sys/class/video4linux"

#: Follows a camera's label when its backend gives no stable id.
CAMERA_MATCHED_BY_NAME_NOTE = "(matched by name — no stable camera id)"

#: The preference naming the camera and device the live alignment (the
#: camera.reference_rect preferences) was made for, as JSON.
LIVE_ALIGNMENT_SETUP_PREFERENCE = "camera.alignment_setup"

#: Suggested names are ``<stem>-N``; migrated endpoints are named
#: ``<device> <suffix>``.
ALIGNMENT_PRESET_DEFAULT_STEM = "alignment"
MIGRATED_ENDPOINT_PRESET_SUFFIX = "endpoint"

#: Two quads closer than this per coordinate (camera pixels or scene
#: units) are the same alignment.
ALIGNMENT_QUAD_TOLERANCE = 0.01

#: Height of the window's Presets strip.
ALIGNMENT_PRESETS_STRIP_HEIGHT_PX = 230

#: How a preset's save time shows in the table (local time).
ALIGNMENT_PRESET_SAVED_AT_FORMAT = "%Y-%m-%d %H:%M"

SAVE_ALIGNMENT_PRESET_DIALOG_TITLE = "Save Alignment Preset"
ALIGNMENT_PRESETS_TITLE = "Alignment Presets"
APPLY_ALIGNMENT_PRESET_DIALOG_TITLE = "Apply Alignment Preset"
DELETE_ALIGNMENT_PRESET_DIALOG_TITLE = "Delete Alignment Preset"

#: Save as… with dots moved in the panes but not confirmed: the choices.
CONFIRM_AND_SAVE_CHOICE = "Confirm & Save"
SAVE_CONFIRMED_CHOICE = "Save Confirmed"
PENDING_PANE_EDITS_MESSAGE = (
    "The dots in the panes differ from the confirmed alignment. Confirm "
    "them first and save the result, or save the alignment as last "
    "confirmed?"
)

#: The naming dialog's note for a preset without camera-side corners.
ENDPOINT_ONLY_PRESET_NOTE = (
    "No camera outline is confirmed (or the camera has no frame): this "
    "preset will hold the endpoint only."
)

#: Save as… with nothing confirmed for the device yet: only Confirm & Save.
NOTHING_CONFIRMED_MESSAGE = (
    "Nothing is confirmed for this device yet. Confirm the dots in the "
    "panes and save the result?"
)

#: Two frame sizes whose width/height ratios differ by less than this
#: fraction have the same picture shape, so a saved camera quad rescales
#: onto the live frame axis by axis.
ALIGNMENT_ASPECT_RATIO_TOLERANCE = 0.01

#: Quiet period (ms) after the last alignment change before a portable
#: sends its alignment to a joined laptop: one message per drag or glide.
CAMERA_ALIGNMENT_MIRROR_DEBOUNCE_MS = 400

#: Quiet period (ms) after the last routes, zones or disabled-channels
#: change before its LAYOUT_MIRROR is sent: one message per drag or stroke.
LAYOUT_MIRROR_DEBOUNCE_MS = 300

#: The joined laptop's "Apply to Portable" button and its confirmation.
APPLY_ALIGNMENT_TO_PORTABLE_LABEL = "Apply to Portable"
APPLY_ALIGNMENT_TO_PORTABLE_TIP = (
    "Replace the portable's camera alignment with the one shown here for its camera"
)
APPLY_ALIGNMENT_TO_PORTABLE_TITLE = "Apply Alignment to Portable"
APPLY_ALIGNMENT_TO_PORTABLE_QUESTION = "Replace the portable's camera alignment?"

#: The notification titles of the portable's answer to Apply to Portable.
PUSH_ACCEPTED_TITLE_TEMPLATE = "Camera alignment applied on {name}"
PUSH_REFUSED_TITLE_TEMPLATE = "{name} kept its camera alignment"

#: Naming rule and store refusals.
PRESET_NAME_EMPTY_MESSAGE = "Enter a name for the preset."
PRESET_NAME_CONTROL_CHARACTERS_MESSAGE = (
    "A preset name cannot contain control characters."
)
PRESET_NAME_TAKEN_TEMPLATE = "{device_key} already has a preset named '{name}'."
PRESET_UNKNOWN_MESSAGE = "There is no such camera-alignment preset."
PRESET_NEEDS_DEVICE_MESSAGE = "A preset needs the device it was saved for."
PRESET_SCOPE_UNKNOWN_TEMPLATE = "'{scope}' is not a preset scope."
PRESET_SCOPE_NEEDS_CAMERA_MESSAGE = (
    "The preset was saved without a camera, so it can only apply to its "
    "device through any camera."
)
PRESET_SCOPE_NEEDS_CAMERA_QUAD_MESSAGE = (
    "An endpoint-only preset has no camera alignment to carry to other devices."
)

#: Why presets are read-only, shown above the table.
PRESETS_NEWER_SCHEMA_MESSAGE = (
    "Presets are read-only: the presets file was written by a newer version "
    "of MicroDrop."
)
PRESETS_UNAVAILABLE_TEMPLATE = (
    "Presets are read-only this session: {path} could not be read or written."
)

#: Shown once when the window opens after an unreadable presets file was
#: set aside.
PRESETS_UNREADABLE_TEMPLATE = (
    "The camera-alignment presets file could not be read. It was kept as "
    "{copy} and the presets start again from the saved endpoints."
)

#: Why a preset cannot be (fully) applied — the table's Warning column and
#: the status bar after Apply.
PRESET_OTHER_DEVICE_WARNING_TEMPLATE = (
    "Saved for {device_key} — load that device to apply it"
)
PRESET_OTHER_CAMERA_WARNING_TEMPLATE = (
    "Saved for camera {camera} — select that camera to apply it"
)

#: The Camera column and the strip's setup line.
ANY_CAMERA_TEXT = "Any camera"
NO_CAMERA_TEXT = "none selected"
NO_DEFAULT_PRESET_TEXT = "none"
CAMERA_ID_TOOLTIP_TEMPLATE = "Camera id: {camera_id}"
CAMERA_WITHOUT_ID_TOOLTIP = (
    "This camera's backend gives no stable id: it is matched by its name, "
    "so an identical camera with the same name counts as the same one."
)
ANY_CAMERA_TOOLTIP_TEMPLATE = "Applies through any camera (saved with {camera})"
ALIGNMENT_SETUP_TEMPLATE = (
    "Camera: {camera}   ·   Default for this camera and device: {default}"
)

#: The setup line's warning when the shown alignment was not made with the
#: selected camera (nothing saved for this camera on this device).
NO_SAVED_ALIGNMENT_TEMPLATE = (
    "No saved alignment for camera {camera} on {device_key}: the feed keeps "
    "the previous alignment. Align and confirm, or apply a preset."
)

#: Status-bar messages of a restore on camera switch or device load.
RESTORED_LAST_USED_TEMPLATE = (
    "Restored the camera alignment last used with {camera} on {device_key}"
)
RESTORED_DEFAULT_TEMPLATE = (
    "Applied the default alignment preset '{name}' for {camera} on {device_key}"
)
RESTORE_DEFERRED_MESSAGE = (
    "Camera alignment for the new camera will be restored when the protocol stops"
)
PRESET_SHAPE_MISMATCH_NOTE = (
    "camera picture shape differs from when this preset was saved — endpoint only"
)
PRESET_INVALID_FRAME_SIZE_NOTE = (
    "the preset's saved camera picture size is invalid — endpoint only"
)
PRESET_NO_CAMERA_FRAME_NOTE = "the camera shows no picture — endpoint only"
PRESET_DEVICE_SIZE_UNKNOWN_NOTE = (
    "saved without its device's size, so it cannot be carried to this device"
)

#: The strip's line when the Scope picker's change was refused.
SCOPE_CHANGE_FAILED_TEMPLATE = "The scope of '{name}' was not changed: {reason}"
PRESET_ENDPOINT_ONLY_NOTE = "endpoint only"
PRESET_RESCALED_TEMPLATE = "camera corners rescaled from {saved} to {live}"

#: The automatic snapshot of a working alignment no preset holds, taken
#: before Apply replaces it.
BEFORE_APPLY_PRESET_NAME_TEMPLATE = 'Before "{name}" {when}'

#: The endpoint pane's Reset prompt when the device has a default preset.
RESET_ENDPOINT_WITH_DEFAULT_TEMPLATE = (
    "Clear the saved endpoint for {device}? The dots return to the default "
    "grid; the next time this window opens it starts from the default "
    "preset '{preset}'."
)

#: The endpoint cache exists but cannot be read; it is never overwritten.
ENDPOINTS_UNREADABLE_TEMPLATE = (
    "The camera endpoints file {path} exists but could not be read, so it was "
    "not overwritten."
)

# ---------------------------------------------------------------------------
# Edit Connections dialog
# ---------------------------------------------------------------------------
#: Line colors are '#rrggbb' hex strings; widths and radii are in VIEW
#: pixels (cosmetic pens, zoom-aware hit tests), so the editor handles
#: the same at any zoom. The centroid dots reuse the alignment snap
#: marker color and alpha.
CONNECTIONS_EDITOR_LINE_COLOR_HEX = "#ffffff"
CONNECTIONS_EDITOR_SELECTED_LINE_COLOR_HEX = "#ff6400"
CONNECTIONS_EDITOR_PENDING_LINE_COLOR_HEX = "#ffa000"
CONNECTIONS_EDITOR_LINE_WIDTH_PX = 2
CONNECTIONS_EDITOR_SELECTED_LINE_WIDTH_PX = 4
CONNECTIONS_EDITOR_CENTROID_SIZE_PX = 10

#: A press within the grab radius of a centroid starts a line (anything
#: farther pans); the dragged end snaps onto a centroid within the snap
#: radius; a click within the pick tolerance of a line selects it.
CONNECTIONS_EDITOR_GRAB_RADIUS_PX = 12
CONNECTIONS_EDITOR_SNAP_RADIUS_PX = 30
CONNECTIONS_EDITOR_PICK_TOLERANCE_PX = 6

# ---------------------------------------------------------------------------
# Resources & UI text
# ---------------------------------------------------------------------------
# main view device layout
MASTER_SVG_FILE = Path(__file__).parent / "resources" / "devices" / "90_pin_array.svg"
PIN_MAP_SVG_FILE = Path(__file__).parent / "resources" / "devices" / "pin_map.svg"

device_modified_tag = " (modified)"

# Canvas hints shown while a camera-alignment mode is active.
camera_place_status_message_text = "Select 4 points on image"
camera_edit_status_message_text = "Drag vertices to align with device outline"

# Extension point: extra camera sources for the device-viewer camera panel.
# Contributions are zero-arg factories returning a provider object:
#   provider.list_sources() -> [(label, key)]      # dropdown entries
#   provider.open(key)      -> feed                # QObject with:
#       feed.error: Signal(str)                    #   fatal feed errors
#       feed.start() / feed.stop()                 #   lifecycle
#       feed.started: Signal()                     #   optional: the source
#                                                  #   is delivering (else a
#                                                  #   select_source reply
#                                                  #   waits out
#                                                  #   CAMERA_FEED_START_TIMEOUT_MS)
#       feed.frame: Signal(QImage)                 #   optional preview frames
#       feed.streaming: Signal(bool)               #   optional preview state
#       feed.create_controls(parent) -> QWidget|None   # optional settings row
# The feed owns its preview state: the device viewer shows its video layer
# only while feed.streaming reports True (e.g. the fluorescence pane's
# "Device View Stream" checkbox). Captures here are display grabs for
# every feed; raw (16-bit) sensor captures are the source plugin's own
# concern (the fluorescence capture chain writes its own burst folders).
CAMERA_SOURCES = "device_viewer.camera_sources"

# Extension point: consumers of the camera panel's live frames (e.g. the
# remote camera stream to a joined computer). Contributions are zero-arg
# factories returning a tap object (None for none):
#   tap.wanted        -> bool   # cheap: a frame is due now
#   tap.offer(qimage)           # called on the GUI thread; hand it off
# The panel asks ``wanted`` for every preview frame and converts the frame
# to a detached full-size QImage only when a tap wants one, so a tap owns
# its rate gate, scaling and encoding (off the GUI thread). No QVideoFrame
# reaches a tap: one of a stopped libcamera stream must not outlive it.
CAMERA_FRAME_TAPS = "device_viewer.camera_frame_taps"

# Extension point: device viewer layers (#650). Contributions are zero-arg
# factories returning an IDeviceViewerLayer; the pane builds and attaches
# one layer per factory, and detaches it when its plugin is unloaded.
DEVICE_VIEWER_LAYERS = "device_viewer.layers"

# Version of the layer contract re-exported above. Layer plugins shipped
# from other repos declare the one they were built against
# (``contract_version``); the base logs a warning and mounts them anyway
# when it differs. The major part changes only for a breaking change, after
# a deprecation period; additions bump the minor.
# 0.2.0: IElectrodeStepping types LayerContext.stepping; layers declare
# contract_version (#783).
LAYER_CONTRACT_VERSION = "0.2.0"

# ---------------------------------------------------------------------------
# Electrode zones (#596): named, colored electrode regions drawn on the
# device view. The model lives in models/zones.py.
# ---------------------------------------------------------------------------

# Device-view interaction modes added to DeviceViewMainModel.mode. Editing a
# region is ZONE_DRAW_MODE with ZoneLayerManager.editing_region set.
ZONE_DRAW_MODE = "zone"
ZONE_SELECT_MODE = "zone-select"
ZONE_MODES = (ZONE_DRAW_MODE, ZONE_SELECT_MODE)

# The values DeviceViewMainModel.mode starts with, the first being the
# default; attached layers (#650) add their own at runtime.
BASE_INTERACTION_MODES = (
    "draw",
    "edit",
    "edit-draw",
    "auto",
    "merge",
    "channel-edit",
    "display",
    "camera-place",
    "camera-edit",
    "pan",
    ZONE_DRAW_MODE,
    ZONE_SELECT_MODE,
)

# ---------------------------------------------------------------------------
# Keyboard shortcuts: the one table the device view's key dispatch, its
# context menu labels and the cheat sheet all read.
# ---------------------------------------------------------------------------

# Arrow actions are named "<verb>_<direction>"; the dispatch parses them.
ARROW_DIRECTIONS = ("left", "right", "up", "down")

# Cheat sheet sections, in display order, and its window title.
KEYBOARD_SHORTCUT_GROUPS = ("Selection", "Routes", "Modes", "View", "Actions", "Help")
KEYBOARD_SHORTCUTS_TITLE = "Keyboard Shortcuts"

# One (modifier prefix, verb, description template, group) per arrow verb.
_ARROW_SHORTCUT_TEMPLATES = (
    ("", "step", "Step the selection {direction}", "Selection"),
    ("Shift+", "extend", "Grow the selection {direction}", "Selection"),
    ("Ctrl+", "shrink", "Shrink the selection from the {direction}", "Selection"),
    ("Ctrl+Shift+", "split", "Split step {direction}", "Selection"),
    ("Alt+", "draw_route", "Draw the route one electrode {direction}", "Routes"),
)

# (key sequence, action, description, group) rows; sequences are unique, so
# a second key for one action gets an "_alt" / "_equal" action of its own.
KEYBOARD_SHORTCUTS = tuple(
    (
        f"{prefix}{direction.title()}",
        f"{verb}_{direction}",
        template.format(direction=direction),
        group,
    )
    for prefix, verb, template, group in _ARROW_SHORTCUT_TEMPLATES
    for direction in ARROW_DIRECTIONS
) + (
    ("Backspace", "erase_route_tail", "Erase the selected route's tail", "Routes"),
    ("Del", "delete_route", "Delete the selected route", "Routes"),
    ("Esc", "escape", "Leave Pan mode or route drawing", "Modes"),
    ("D", "mode_draw", "Toggle Draw mode", "Modes"),
    ("E", "mode_edit", "Toggle Edit mode", "Modes"),
    ("A", "mode_auto", "Toggle Auto mode", "Modes"),
    ("N", "mode_channel_edit", "Toggle Channel Edit mode", "Modes"),
    ("Space", "mode_pan", "Toggle Pan mode", "Modes"),
    ("Ctrl++", "zoom_in", "Zoom in", "View"),
    ("Ctrl+=", "zoom_in_equal", "Zoom in", "View"),
    ("Ctrl+-", "zoom_out", "Zoom out", "View"),
    ("Ctrl+0", "fit_view", "Fit the device to the view", "View"),
    ("R", "rotate_device", "Rotate the device", "View"),
    ("Shift+R", "rotate_camera", "Rotate the camera", "View"),
    ("X", "clear_electrodes", "Clear electrode states", "Actions"),
    ("Shift+X", "clear_routes", "Clear all routes", "Actions"),
    ("F", "find_liquid", "Find liquid", "Actions"),
    ("T", "toggle_realtime", "Toggle realtime mode", "Actions"),
    ("Ctrl+Z", "undo", "Undo", "Actions"),
    ("Ctrl+Y", "redo", "Redo", "Actions"),
    ("Ctrl+Shift+Z", "redo_alt", "Redo", "Actions"),
    ("F1", "show_shortcuts", "Show keyboard shortcuts", "Help"),
    ("Ctrl+/", "show_shortcuts_alt", "Show keyboard shortcuts", "Help"),
)

# inkscape:label of the autogenerated SVG layer that stores regions.
ZONES_SVG_LAYER_LABEL = "Zones"

# Zone types seeded when preferences hold none (name, hex color).
DEFAULT_ZONE_TYPES = [
    ("heating", "#f5e050"),
    ("mixing", "#e06666"),
]

# Colors handed to newly added zone types, cycled in order.
ZONE_COLOR_CYCLE = [
    "#f5e050",
    "#e06666",
    "#6aa84f",
    "#6d9eeb",
    "#c27ba0",
    "#f6b26b",
]

# Region fill opacity at 100 % on the alpha table; overlapping regions blend.
ZONE_FILL_OPACITY = 0.43

# Dashed-highlight color when a ctrl+drag subtracts from the pending selection.
ZONE_SUBTRACT_PREVIEW_COLOR = "#d32f2f"

# Scene z-order: electrode fill sits at 0 and channel labels at 1, so zones
# and their previews stack between them.
ZONE_REGION_Z_VALUE = 0.5
ZONE_PENDING_Z_VALUE = 0.6
ZONE_BAND_Z_VALUE = 0.7
# The selected route's slug outline: over the electrodes and zones, under
# the electrode labels (1) and the route lines.
SLUG_OUTLINE_Z_VALUE = 0.9
# Screen pixels, whatever the zoom: thick enough to stand out over the
# electrode outlines and the shape tint.
SLUG_OUTLINE_PEN_WIDTH = 4
# A dark solid line under the outline, this much wider, so the outline
# reads over any electrode colour; drawn just below it.
SLUG_HALO_PEN_WIDTH = 8
SLUG_HALO_Z_VALUE = 0.89

# Per-zone layer offset stacked on ZONE_REGION_Z_VALUE: the first zone in the
# sidebar tree is the TOP layer, so it gets the largest offset. The step is
# small enough that up to 20 zones stay below ZONE_PENDING_Z_VALUE, keeping
# the pending highlight and the rubber band above every region.
ZONE_LAYER_Z_STEP = 0.005

# Cosmetic outline widths (px); the selected region draws thicker.
ZONE_OUTLINE_PEN_WIDTH = 2
ZONE_SELECTED_OUTLINE_PEN_WIDTH = 4

# A press/release within this screen distance is a click (toggle one
# electrode), anything further is a rubber-band drag.
ZONE_CLICK_DRAG_THRESHOLD_PX = 4

# Fraction of the smallest inter-electrode gap used as the morphological
# closing distance for a region's union outline: bridges the gap between
# adjacent members without bridging a skipped-electrode hole.
ZONE_OUTLINE_GAP_CLOSING_FRACTION = 0.6

# Gap between a region/selection corner and its floating button strip.
ZONE_OVERLAY_MARGIN_PX = 8

# Canvas hint pill (#1211): how long a passing note (a rejected zone move,
# a saved alignment) stays in it, the gap between it and the canvas's top
# edge, and what parts two hints shown at once.
CANVAS_HINT_NOTE_MS = 4000
CANVAS_HINT_TOP_MARGIN_PX = 10
CANVAS_HINT_SEPARATOR = "  ·  "

# Zones sidebar tree-table: column order (zone types are parent rows, their
# regions child rows) and the fixed widths of the non-text columns.
ZONE_TREE_HEADERS = ("Zone", "Color", "#", "", "")
ZONE_TREE_NAME_COLUMN = 0
ZONE_TREE_COLOR_COLUMN = 1
ZONE_TREE_COUNT_COLUMN = 2
ZONE_TREE_VISIBLE_COLUMN = 3
ZONE_TREE_DELETE_COLUMN = 4
ZONE_TREE_COLOR_COLUMN_WIDTH_PX = 60
# Inset of the painted color swatch inside its cell, and the padding added to
# the icon font's line height to size the two glyph columns.
ZONE_TREE_SWATCH_INSET_PX = 4
ZONE_TREE_GLYPH_COLUMN_PADDING_PX = 8

# ---------------------------------------------------------------------------
# Live volume readout (VolumeEstimateModel)
# ---------------------------------------------------------------------------
# Top-plate to bottom-plate gap the droplet fills, in µm. Placeholder until
# measured for the chip in use; set it in the Device Viewer preferences.
DEFAULT_GAP_HEIGHT_UM = 254
GAP_HEIGHT_UM_MIN = 1
GAP_HEIGHT_UM_MAX = 2000

# mm² × µm = 1e-3 mm³, and 1 mm³ is 1 µL.
UM_MM2_PER_UL = 1000

# Volume change (µL) a new capacitance reading must make before the live
# readout shows it; smaller moves are reading noise. Matches the readout's
# 0.1 µL resolution, like the DropBot status pane's capacitance threshold.
VOLUME_READOUT_NOISE_UL = 0.1

#: Help > Tutorials page, built from resources/camera_alignment.src.html.
CAMERA_ALIGNMENT_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "camera_alignment.html"
)

#: Help > Tutorials page, built from resources/device_viewer_basics.src.html.
DEVICE_VIEWER_BASICS_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "device_viewer_basics.html"
)

#: Help > Tutorials page, built from resources/zones.src.html.
ZONES_TUTORIAL_HTML_PATH = Path(__file__).parent / "resources" / "zones.html"

#: Help > Tutorials page, built from resources/device_files.src.html.
DEVICE_FILES_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "device_files.html"
)

#: Help > Tutorials page, built from resources/recording_viewer.src.html.
RECORDING_VIEWER_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "recording_viewer.html"
)

# ---------------------------------------------------------------------------
# Calibration reminder (Needs attention)
# ---------------------------------------------------------------------------
#: A saved calibration older than this many days is stale. A constant for
#: now; a preference can replace it.
CALIBRATION_STALE_DAYS = 7

#: The reminder's card: one thread, updated in place (missing, stale, gone),
#: and one condition, resolved the moment a calibration is saved.
CALIBRATION_REMINDER_THREAD_ID = f"{PKG}.calibration_reminder"
CALIBRATION_REMINDER_CONDITION_ID = f"{PKG}.calibration_needed"
