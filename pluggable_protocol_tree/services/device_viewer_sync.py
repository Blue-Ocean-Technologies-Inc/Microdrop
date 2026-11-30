# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""DeviceViewerSyncController - bidirectional electrode sync between
the protocol tree pane and the device viewer.

Owns:
  - subscription to DEVICE_VIEWER_STATE_CHANGED (free-mode capture)
  - subscription to DEVICE_VIEWER_GEOMETRY_CHANGED (electrode->channel
    mapping cache, written to row_manager.protocol_metadata)
  - subscription to PROTOCOL_RUNNING (gate selection-driven publishes)
  - tree.selectionModel().currentChanged (selection -> DV publish)
  - tree.selectionModel().selectionChanged (multi-selection ->
    PROTOCOL_TREE_ROW_SELECTED only; selection broadcasts are deferred
    one event-loop turn and coalesced, see _schedule_row_selected)
  - publishes PROTOCOL_TREE_DISPLAY_STATE
  - the unsaved-free-mode confirm dialog and the
    'Insert as new step' RowManager.add_step call

Multi-selection write-back: the viewer shows the current row (the primary)
and its step-scoped edits (DEVICE_VIEWER_STATE_CHANGED electrodes/routes,
STEP_PARAMS_COMMIT params) are written to every selected step
(``write_back_targets``) — only the columns the edit changed on the
primary, so an unchanged echo copies nothing. The display label says how
many steps an edit reaches, e.g. 'Step 1.2 (+2 selected)'.

The worker-thread dramatiq listener sets per-topic trait Events; @observe
handlers consume them (dispatch="ui" for the ones that mutate rows, so
cell_changed -> QtTreeModel.dataChanged runs on the GUI thread). This replaces
the former Qt QObject signal bridge.
"""

from __future__ import annotations

# Standard library imports.
import json
from collections import defaultdict

# Third-party imports.
import dramatiq

# Enthought library imports.
from pyface.api import GUI
from pyface.qt.QtCore import QObject
from pyface.qt.QtWidgets import QWidget
from traits.api import (
    Bool,
    Dict,
    Event,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Set,
    Str,
    Tuple,
    observe,
)

# Microdrop package imports.
from device_viewer.consts import (
    DEVICE_VIEWER_GEOMETRY_CHANGED,
    DEVICE_VIEWER_STATE_CHANGED,
    PROTOCOL_RUNNING,
    STEP_PARAMS_COMMIT,
    DeviceViewerMessageModel,
    GeometryChangedMessage,
    StepParamsCommitMessage,
)
from dropbot_controller.consts import (
    DROPBOT_CONNECTED,
    DROPBOT_CONNECTION_STATE_KEY,
    DROPBOT_DISCONNECTED,
    REALTIME_MODE_UPDATED,
)
from electrode_controller.consts import electrode_state_change_publisher
from microdrop_application.consts import ADVANCED_MODE_CHANGE
from microdrop_application.dialogs.pyface_wrapper import YES, confirm
from microdrop_application.helpers import (
    get_microdrop_redis_globals_manager,
    is_advanced_mode,
)
from pluggable_protocol_tree.consts import (
    DV_EXECUTION_PARAM_COL_IDS,
    ELECTRODE_TO_CHANNEL_KEY,
    ELECTRODES_COL_ID,
    PHASE_NAVIGATION_MODE,
    PHASE_NAVIGATION_STATE,
    PREFLIGHT_HARDWARE_TOPICS,
    PROTOCOL_TREE_ADD_STEP,
    PROTOCOL_TREE_DISPLAY_STATE,
    PROTOCOL_TREE_SET_CELL,
    SYNC_LISTENER_NAME,
    protocol_tree_row_selected_publisher,
)
from pluggable_protocol_tree.models.cell_sync import (
    ProtocolTreeAddStepMessage,
    ProtocolTreeSetCellMessage,
)
from pluggable_protocol_tree.models.display_state import (
    ProtocolTreeDisplayMessage,
)
from pluggable_protocol_tree.models.row import GroupRow
from pluggable_protocol_tree.models.row_manager import RowManager
from pluggable_protocol_tree.services.phase_math import set_device_lattice
from pluggable_protocol_tree.views.tree_widget import ProtocolTreeWidget

# Microdrop utils imports.
from microdrop_utils.dramatiq_controller_base import (
    generate_class_method_dramatiq_listener_actor,
)
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()


def _execution_params_for_row(row) -> dict:
    """The row's route-execution params keyed/typed per the DV sidebar
    contract (ProtocolTreeDisplayMessage.execution_params /
    StepParamsCommitMessage): the DV's ``repetitions`` is the tree's
    ``route_repetitions`` column, ``soft_terminate`` is ``soft_end``,
    and its ``repeat_duration`` spinner is integer-granular."""

    ## The device viewer only has spinners to set the repeats num or repeat duration.
    ## It does not have dialogs to change controls, simply indicates by resetting
    ## repeat duration to 0 if repeat num in control, and repeat num to 1 and repeat
    ## duration to some number when duration based repeats.
    if row.repeat_duration_controls:
        repeat_duration = row.repeat_duration
        route_repetitions = 1

    else:
        repeat_duration = 0.0
        route_repetitions = row.route_repetitions

    return {
        "duration": float(getattr(row, "duration_s", 1.0) or 0.0),
        "repetitions": int(route_repetitions),
        "repeat_duration": int(round(float(repeat_duration))),
        "trail_length": int(getattr(row, "trail_length", 1) or 1),
        "trail_overlay": int(getattr(row, "trail_overlay", 0) or 0),
        "soft_start": bool(getattr(row, "soft_start", False)),
        "soft_terminate": bool(getattr(row, "soft_end", False)),
        "linear_repeats": bool(getattr(row, "linear_repeats", False)),
        "lane_left": int(getattr(row, "lane_left", 0) or 0),
        "lane_right": int(getattr(row, "lane_right", 0) or 0),
        "lanes_in_out": bool(getattr(row, "lanes_in_out", True)),
        "rotation_lock": bool(getattr(row, "rotation_lock", True)),
        "recentre": bool(getattr(row, "recentre", True)),
    }


def _col_values_from_execution_params(params: dict) -> dict:
    """Inverse of _execution_params_for_row: DV sidebar contract keys ->
    tree column ids/types, ready for setattr onto a row."""

    # Of the Route Reps <-> Route Reps Dur pair, only the row's
    # controlling knob is written — the pane's reconciliation pass
    # recalculates the derived one, exactly as for a manual cell
    # edit. The pop/reassign moves the controlling knob to the end
    # of the write order so its reconcile sees the other committed
    # values already in place.

    result = {
        "duration_s": float(params["duration"]),
        "route_repetitions": int(params["repetitions"]),
        "repeat_duration": float(params["repeat_duration"]),
        "trail_length": int(params["trail_length"]),
        "trail_overlay": int(params["trail_overlay"]),
        "soft_start": bool(params["soft_start"]),
        "soft_end": bool(params["soft_terminate"]),
        "linear_repeats": bool(params["linear_repeats"]),
        # Shape keys are absent from senders older than #682.
        "lane_left": int(params.get("lane_left", 0)),
        "lane_right": int(params.get("lane_right", 0)),
        "lanes_in_out": bool(params.get("lanes_in_out", True)),
        "rotation_lock": bool(params.get("rotation_lock", True)),
        "recentre": bool(params.get("recentre", True)),
    }

    result["repeat_duration_controls"] = bool(float(result["repeat_duration"]))

    if result["repeat_duration_controls"]:
        del result["route_repetitions"]
        result["repeat_duration"] = result.pop("repeat_duration")
    else:
        del result["repeat_duration"]
        result["route_repetitions"] = result.pop("route_repetitions")

    return result


def _insert_step_from_message(row_manager, msg) -> None:
    """Insert the step a PROTOCOL_TREE_ADD_STEP message describes.

    Placement: after the step ``after_step_id``; as the last child of
    the group ``group_id``; appended at the root when neither resolves.
    ``cells`` values arrive in each column's serialized form and are
    deserialized through the live column set — unknown col_ids are
    skipped (plugin not loaded), matching persistence's behavior.
    """
    values = {}
    by_id = {c.model.col_id: c for c in row_manager.columns}
    for col_id, raw in (msg.cells or {}).items():
        col = by_id.get(col_id)
        if col is None:
            logger.warning(f"add_step: skipping unknown column {col_id!r}")
            continue
        values[col_id] = col.model.deserialize(raw)
    if msg.name:
        values["name"] = msg.name

    parent_path, index = (), None
    if msg.after_step_id:
        row = row_manager.get_row_by_uuid(msg.after_step_id)
        if row is not None and not isinstance(row, GroupRow):
            path = tuple(row.path)
            parent_path, index = path[:-1], path[-1] + 1
    elif msg.group_id:
        group = row_manager.get_row_by_uuid(msg.group_id)
        if isinstance(group, GroupRow):
            parent_path = tuple(group.path)
    new_path = row_manager.add_step(
        parent_path=parent_path,
        index=index,
        values=values,
    )

    # add_step writes cell values via bare setattr, bypassing set_value and
    # the on_row_loaded column hook. Runtime-derived column state (issue
    # #541 locks and the like) must be rebuilt now that every cell value is
    # in place — mirrors persistence.py's post-load hook pass.
    new_row = row_manager.get_row(new_path)
    for col in row_manager.columns:
        hook = getattr(col.model, "on_row_loaded", None)
        if hook is not None:
            hook(new_row)


def _selected_step_uuids(row_manager):
    """Uuids of the tree's selected step rows in tree order, groups
    excluded — PROTOCOL_TREE_ROW_SELECTED's ``selected_step_ids``.
    ``RowManager.selection`` holds the paths in click order; sorting the
    path tuples restores tree order."""
    uuids = []

    for path in sorted(tuple(p) for p in row_manager.selection):
        try:
            row = row_manager.get_row(path)
        except (IndexError, AttributeError):
            # A path left stale by a structure edit the Qt selection has
            # not re-synced yet — not a selected row any more.
            continue

        if not isinstance(row, GroupRow):
            uuids.append(row.uuid)

    return uuids


def write_back_targets(row_manager, primary_uuid):
    """Paths, in tree order, of the steps a device-viewer edit of step
    ``primary_uuid`` is written to: every selected step (a selected group
    contributes its direct child steps, as Bulk Set does) when the primary
    is among them, else the primary alone; [] when it is not a step."""
    primary = row_manager.get_row_by_uuid(primary_uuid)

    if primary is None or isinstance(primary, GroupRow):
        return []

    primary_path = tuple(primary.path)
    selected = sorted(
        row_manager.steps_under([tuple(path) for path in row_manager.selection])
    )

    if primary_path not in selected:
        return [primary_path]

    return selected


class DeviceViewerSyncController(HasTraits):
    row_manager = Instance(RowManager)
    parent_widget = Instance(QWidget, allow_none=True)
    dramatiq_actor = Instance(dramatiq.Actor, allow_none=True)
    listener_name = Str(SYNC_LISTENER_NAME)

    _free_mode_stash = Instance(dict, allow_none=True)
    free_mode = Bool(False)
    # "" = no row selected; we never expose this trait, so the empty
    # string sentinel is fine and keeps comparisons simple.
    _last_selected_uuid = Str()
    _protocol_running = Bool(False)
    _suppress_publish = Bool(False)

    #: (step_id, group_id, selected_step_ids) of the last
    #: PROTOCOL_TREE_ROW_SELECTED broadcast — a selection-only change is
    #: not rebroadcast when it would repeat it.
    _last_row_selected_key = Tuple()

    #: A deferred row_selected broadcast is queued (`_schedule_row_selected`);
    #: coalesces one click's currentChanged + selectionChanged signals.
    _row_selected_pending = Bool(False)

    #: The queued broadcast follows a current-row change, so it publishes
    #: even when the selection identity repeats.
    _row_selected_forced = Bool(False)

    #: The currentChanged slot is running (its free-mode prompt can spin a
    #: nested event loop that would run the queued broadcast early).
    _current_change_in_progress = Bool(False)

    #: Map of the unique channels found amongst the electrodes, and various
    #: electrode ids associated with them. Note that channel-electrode_id is
    #: one-to-many! So there is meaningful difference in acting on one or the other
    electrode_ids_channels_map = Dict(Str, Int)
    channels_electrode_ids_map = Property(
        Dict(Int, List(Str)), observe="electrode_ids_channels_map"
    )

    #: The device's lattice from the last geometry message — centroids and
    #: neighbours — for slugs wider than one electrode (#682). Empty until
    #: a device viewer that publishes them has loaded a device.
    electrode_centroids = Dict(Str, Tuple(Float, Float))
    electrode_neighbours = Dict(Str, List(Str))

    _tree_widget = Instance(ProtocolTreeWidget, allow_none=True)
    _selection_model = Instance(QObject, allow_none=True)

    realtime_mode = Bool()

    #: A device is connected, from the hardware connected/disconnected
    #: signals every backend publishes. Seeded from the DropBot's
    #: app-globals mirror, since a connection made before this listener
    #: existed is never signalled again.
    connected = Bool()

    #: Fired (worker thread) on a ``PREFLIGHT_HARDWARE_TOPICS`` signal.
    hardware_state_changed = Event()

    actuated_channels = Set(Int)
    # Mirror of the operator's Advanced Mode toggle (ADVANCED_MODE_CHANGE).
    # The dock pane observes this to keep the live run's context + the tree's
    # editability in step with a mid-run toggle (#434). Seeded from the
    # persisted value: the topic only fires on a toggle, so a session that
    # starts with Advanced Mode already on must not read a stale False.
    advanced_mode = Bool()

    # Idle phase navigation (#493): mode checkbox state synced over
    # PHASE_NAVIGATION_MODE; position published by the DV engine over
    # PHASE_NAVIGATION_STATE. Written from the dramatiq worker thread —
    # the dock pane observes all three with dispatch="ui".
    phase_nav_mode = Bool(False)
    phase_nav_index = Int(0)
    phase_nav_total = Int(0)

    # Events fired by the worker-thread dramatiq listener; observed below so
    # the per-topic work runs on a trait notification instead of a Qt signal
    # bridge. The row-mutating ones use dispatch="ui" to marshal onto the GUI
    # thread (cell_changed -> QtTreeModel.dataChanged must run there); the
    # Qt-free ones (geometry, realtime, advanced mode) run inline.
    _geometry_changed_event = Event(Str)
    _dv_state_changed_event = Event(Str)
    _protocol_running_changed_event = Event(Bool)
    _step_params_committed_event = Event(Str)
    _set_cell_request_event = Event(Str)
    _add_step_request_event = Event(Str)

    def _advanced_mode_default(self):
        return bool(is_advanced_mode())

    def _connected_default(self):
        try:
            return bool(app_globals.get(DROPBOT_CONNECTION_STATE_KEY, False))
        except Exception as e:
            # No Redis (tests, headless imports): the signals still follow.
            logger.debug(f"connection state unavailable: {e}")

            return False

    def traits_init(self):
        logger.info("Starting Protocol Tree Device View Sync Controller listener")
        self.dramatiq_actor = generate_class_method_dramatiq_listener_actor(
            listener_name=self.listener_name,
            class_method=self._listener_routine,
        )

        # seed electrode_ids_channels_map from metadata if it exists
        if self.row_manager.protocol_metadata.get(ELECTRODE_TO_CHANNEL_KEY):
            self.electrode_ids_channels_map = self.row_manager.protocol_metadata[
                ELECTRODE_TO_CHANNEL_KEY
            ]

    # --- public lifecycle ----------------------------------------------

    def attach(self, tree_widget) -> None:
        """Bind the controller to a ProtocolTreeWidget instance.

        The dramatiq-topic handlers are wired declaratively via @observe on the
        trait Events below (no Qt signal bridge); only the tree's own selection
        signals are connected here."""
        self._tree_widget = tree_widget
        selection_model = tree_widget.tree.selectionModel()
        selection_model.currentChanged.connect(self._on_current_changed)
        selection_model.selectionChanged.connect(self._on_selection_changed)
        self._selection_model = selection_model

    def detach(self) -> None:
        """Disconnect the tree selection signals. The @observe handlers tear
        down with the controller; dramatiq broker shutdown handles the actor."""
        try:
            if self._selection_model is not None:
                self._selection_model.currentChanged.disconnect(
                    self._on_current_changed,
                )
                self._selection_model.selectionChanged.disconnect(
                    self._on_selection_changed,
                )
        except (RuntimeError, TypeError):
            # Already disconnected, or the Qt object is gone — nothing to do.
            pass
        self._selection_model = None
        self._tree_widget = None

    # -------- trait observers --------------
    @observe("electrode_ids_channels_map")
    def _update_metadata(self, event=None):
        logger.info(
            "PROTOCOL TREE (Device Sync): Updating metadata. Electrode Channels "
            f"Change: {event.new}"
        )
        self._write_channel_map_to_metadata()

    @observe("row_manager:protocol_metadata")
    def _reseed_channel_map_into_metadata(self, event):
        """Carry the live device's channel map into replaced protocol metadata.

        A new protocol or a loaded file replaces the dict wholesale, dropping
        the map or bringing a stale one from another device. Once a device
        has published, it is the source of truth; until then a loaded file's
        map is kept.
        """
        if not self.electrode_ids_channels_map:
            return

        logger.info(
            "PROTOCOL TREE (Device Sync): Protocol metadata replaced. Re-seeding "
            "the live device's electrode channel map."
        )
        self._write_channel_map_to_metadata()

    def _write_channel_map_to_metadata(self):
        """Store the live electrode-to-channel map in the protocol metadata.

        An item write, so the protocol_metadata reassignment observer above
        does not fire again.
        """
        self.row_manager.protocol_metadata[ELECTRODE_TO_CHANNEL_KEY] = dict(
            self.electrode_ids_channels_map
        )

    @observe("row_manager:cell_changed")
    def _republish_on_param_cell_change(self, event):
        """Cell edits on the selected step rebroadcast row_selected so
        column-owning panes tracking the selection stay current (e.g. the
        fluorescence cell checked/unchecked mid-selection). Edits to an
        execution-param cell additionally republish display state so the
        DV sidebar reloads + rebaselines - protocol values supersede
        whatever the sidebar holds. DV-originated writes (the commit
        handler) suppress this and publish once at the end instead.
        Edits to the electrodes (e.g. Fill Pattern) re-actuate their
        channels and republish display state too."""
        if self._suppress_publish or not self._last_selected_uuid:
            return
        try:
            row = self.row_manager.get_row(tuple(event.new["path"]))
        except (IndexError, AttributeError):
            return
        if isinstance(row, GroupRow) or row.uuid != self._last_selected_uuid:
            return
        self._publish_row_selected(row)
        col_id = event.new.get("col_id")

        if col_id not in DV_EXECUTION_PARAM_COL_IDS and col_id != ELECTRODES_COL_ID:
            return
        if self._free_mode_stash is not None:
            # Never let a cell edit trigger the leave-free-mode prompt
            # inside _publish_for_row; the next selection change handles it.
            return

        if col_id == ELECTRODES_COL_ID:
            channels = {
                self.electrode_ids_channels_map[electrode_id]
                for electrode_id in row.electrodes
                if electrode_id in self.electrode_ids_channels_map
            }

            # The viewer's own write-back (_on_dv_state) already set these
            # channels; echoing display state back to it would be redundant.
            if channels == self.actuated_channels:
                return

            self.actuated_channels = channels

        self._publish_for_row(row)

    def _get_channels_electrode_ids_map(self):
        """
        Creates an inverted map from each channel to a list of its electrode IDs.
        This property depends on and reuses the result from the first property.
        """

        channel_to_electrode_ids_map = defaultdict(list)

        if self.electrode_ids_channels_map:
            for electrode_id, channel in self.electrode_ids_channels_map.items():
                channel_to_electrode_ids_map[channel].append(electrode_id)

        return channel_to_electrode_ids_map

    @observe("_protocol_running")
    @observe("realtime_mode")
    @observe("free_mode")
    def _cannot_publish_actuation_log(self, event):
        reason = ""
        if self._protocol_running:
            reason += "Protocol running; "

        if not self.realtime_mode:
            reason += "Realtime mode off; "

        if self.free_mode:
            reason += "In Free-mode"

        # Why actuation will not happen, for the console: info, below what
        # the notifications drawer shows (an expected state, not a fault).
        if reason:
            logger.info(
                "PROTOCOL TREE (Device Sync): Cannot publish actuations; "
                f"reason: {reason}"
            )
        else:
            logger.info("PROTOCOL TREE (Device Sync): Will publish actuations")

    @observe("actuated_channels")
    def _send_actuation_request(self, event):
        if (
            not self._protocol_running
            and self.realtime_mode
            and not self._free_mode_stash
        ):
            logger.info(
                "PROTOCOL TREE (Device Sync): Publishing electrode actuation:"
                f"{self.actuated_channels}"
            )
            electrode_state_change_publisher.publish(
                actuated_channels=self.actuated_channels
            )

    @observe("realtime_mode")
    def _realtime_mode_change(self, event):
        if self._protocol_running or not self.realtime_mode:
            return

        if self._free_mode_stash:
            logger.debug("Not processing actuation request... In free mode.")
            return

        logger.info(
            "PROTOCOL TREE (Device Sync): Publishing electrode actuation:"
            f"{self.actuated_channels}"
        )
        electrode_state_change_publisher.publish(
            actuated_channels=self.actuated_channels
        )

    # --- worker-thread dispatch (no Qt / RowManager mutation here) -----

    def _listener_routine(self, message: str, topic: str) -> None:
        logger.debug(
            f"PROTOCOL TREE (Device Sync): Topic = {topic}; Message = {message}"
        )
        if topic == DEVICE_VIEWER_STATE_CHANGED:
            self._dv_state_changed_event = message
        elif topic == DEVICE_VIEWER_GEOMETRY_CHANGED:
            self._geometry_changed_event = message
        elif topic == PROTOCOL_RUNNING:
            self._protocol_running_changed_event = message.casefold() == "true"
        elif topic == STEP_PARAMS_COMMIT:
            self._step_params_committed_event = message
        elif topic == PROTOCOL_TREE_SET_CELL:
            self._set_cell_request_event = message
        elif topic == PROTOCOL_TREE_ADD_STEP:
            self._add_step_request_event = message
        elif topic == PHASE_NAVIGATION_MODE:
            self.phase_nav_mode = message.casefold() == "true"
        elif topic == PHASE_NAVIGATION_STATE:
            try:
                state = json.loads(message)
                if not isinstance(state, dict):
                    logger.warning(
                        f"bad phase-navigation state {message!r}: not an object"
                    )
                else:
                    self.trait_set(
                        phase_nav_index=int(state.get("phase_index", 0)),
                        phase_nav_total=int(state.get("phase_total", 0)),
                    )
            except (ValueError, TypeError) as e:
                logger.warning(f"bad phase-navigation state {message!r}: {e}")
        elif topic == REALTIME_MODE_UPDATED:
            self.realtime_mode = message.casefold() == "true"
        elif topic == DROPBOT_CONNECTED:
            self.connected = True
        elif topic == DROPBOT_DISCONNECTED:
            self.connected = False
            self.realtime_mode = False
        elif topic in PREFLIGHT_HARDWARE_TOPICS:
            self.hardware_state_changed = True
        elif topic == ADVANCED_MODE_CHANGE:
            # Qt-free trait — the dock pane's dispatch="ui" observer marshals
            # the GUI-thread work (tree editability, live ctx update).
            self.advanced_mode = message.casefold() == "true"

    # --- Qt-thread / trait Event handlers / observers ---------------------------

    @observe("_geometry_changed_event")
    def _on_geometry_changed(self, event) -> None:
        """Receive DEVICE_VIEWER_GEOMETRY_CHANGED on the Qt thread."""
        payload = event.new
        try:
            geo_change_msg = GeometryChangedMessage.deserialize(payload)
        except Exception as e:
            logger.warning(f"failed to parse geometry payload {payload!r}: {e}")
            return

        logger.info("Device View Sync: Received geometry change")
        # An electrode wired to no channel maps to None.
        self.electrode_ids_channels_map = {
            electrode_id: channel
            for electrode_id, channel in geo_change_msg.id_to_channel.items()
            if channel is not None
        }
        self.electrode_centroids = {
            electrode_id: tuple(point)
            for electrode_id, point in (geo_change_msg.centroids or {}).items()
        }
        self.electrode_neighbours = dict(geo_change_msg.neighbours or {})
        set_device_lattice(self.electrode_centroids, self.electrode_neighbours)

    @observe("_dv_state_changed_event", dispatch="ui")
    def _on_dv_state(self, event) -> None:
        """DEVICE_VIEWER_STATE_CHANGED. dispatch="ui" so it runs on the GUI
        thread: the step-scoped branch mutates rows, and row cell_changed ->
        QtTreeModel.dataChanged must fire there. Captures free-mode toggles
        into _free_mode_stash; clears stash for any step-scoped/empty message."""
        payload = event.new

        # A state message with no content (the device viewer has no state
        # to send yet, e.g. at start-up) is "no state yet", not malformed.
        if not str(payload).strip():
            logger.debug("PROTOCOL TREE (Device Sync): empty DV state skipped")

            return

        try:
            dv_msg = DeviceViewerMessageModel.deserialize(payload)
            logger.info(f"PROTOCOL TREE (Device Sync): received message: {dv_msg}")
        except Exception as e:
            logger.warning(f"failed to parse DV state: {e}")
            return

        # The electrode->channel mapping is no longer carried on state messages
        # (PPT-9 / #415): it arrives once, change-gated, on
        # DEVICE_VIEWER_GEOMETRY_CHANGED (handled in _on_geometry_changed) and
        # is the authoritative source for the metadata. The DV always publishes
        # geometry on init, so no cold-start seed from state messages is needed.
        electrodes = set()
        for ch in dv_msg.channels_activated:
            if ch in self.channels_electrode_ids_map:
                electrodes.update(self.channels_electrode_ids_map[ch])

        routes = [list(ids) for ids, _color in dv_msg.routes]

        if dv_msg.step_id:
            self.free_mode = False
            # Step-scoped edit: write electrodes/routes back to the
            # matching row's columns. Mirrors the legacy protocol_grid
            # 'edit step electrodes via DV' behavior.
            self._free_mode_stash = None
            row = self.row_manager.get_row_by_uuid(dv_msg.step_id)
            if row is None or isinstance(row, GroupRow):
                return

            # trigger actuations if possible
            self.actuated_channels = set(dv_msg.channels_activated)

            # Only what the viewer changed on its own step is written back,
            # then to every selected step. An unchanged message is an echo
            # of the step's stored state (e.g. idle phase navigation
            # republishing after a selection) and must not copy the
            # primary's electrodes or routes onto the other selected steps.
            electrodes_changed = set(row.electrodes or []) != electrodes
            routes_changed = list(row.routes or []) != routes

            for target in self._write_back_rows(row):
                # During a run (Advanced Mode keeps the viewer editable,
                # #434) the viewer only shows the CURRENT PHASE's
                # electrodes, which for a route/multi-phase step is a subset
                # of the step's full set. Writing that subset back would
                # clobber the rest of the step, so restrict the live
                # write-back to routeless (static) steps, where the actuated
                # set IS the whole step. Editing geometry/routes of a route
                # step is an idle-only operation.
                if self._protocol_running and (target.routes or routes):
                    logger.info(
                        f"Skipping live electrode write-back for route step "
                        f"{target.uuid} during a run; actuation reflected to "
                        f"hardware only."
                    )
                    continue

                target_path = tuple(target.path)

                # Direct trait writes bypass both QtTreeModel.setData and
                # the delegate, so fire cell_changed for each column the
                # user actually changed — the protocol state tracker uses
                # this for O(1) incremental dirty bookkeeping. Each row
                # gets its own list objects.
                if electrodes_changed and set(target.electrodes or []) != electrodes:
                    target.electrodes = list(electrodes)
                    self.row_manager.cell_changed = {
                        "path": target_path,
                        "col_id": ELECTRODES_COL_ID,
                    }

                if routes_changed and list(target.routes or []) != routes:
                    target.routes = [list(route) for route in routes]
                    self.row_manager.cell_changed = {
                        "path": target_path,
                        "col_id": "routes",
                    }

            return

        self.free_mode = True

        if not electrodes and not routes:
            self._free_mode_stash = None
            return

        # Free-mode state messages also carry the sidebar's current
        # execution params (None otherwise) so an 'Insert as New Step'
        # seeds them into the new row.
        self._free_mode_stash = {
            "electrodes": electrodes,
            "routes": routes,
            "execution_params": dv_msg.execution_params,
        }

    @observe("_step_params_committed_event", dispatch="ui")
    def _on_step_params_commit(self, event) -> None:
        """STEP_PARAMS_COMMIT: the DV sidebar's route-executor params pushed
        onto the step that owns them (the DV commit button, or the commit
        choice of its step-transition prompt). dispatch="ui" — it mutates rows
        (cell_changed -> QtTreeModel.dataChanged on the GUI thread)."""
        payload = event.new
        try:
            commit_msg = StepParamsCommitMessage.deserialize(payload)
        except Exception as e:
            logger.warning(f"failed to parse step-params commit: {e}")
            return
        row = self.row_manager.get_row_by_uuid(commit_msg.step_id)
        if row is None or isinstance(row, GroupRow):
            logger.warning(
                f"step-params commit for unknown step {commit_msg.step_id!r} dropped"
            )
            return
        new_values = _col_values_from_execution_params(
            commit_msg.model_dump(exclude={"step_id"})
        )

        # The params the commit changes on its own step are written to every
        # selected step; the others' remaining params are left alone.
        changed_values = {
            col_id: value
            for col_id, value in new_values.items()
            if getattr(row, col_id, None) != value
        }
        targets = self._write_back_rows(row)

        # Direct trait writes bypass QtTreeModel.setData and the delegate,
        # so fire cell_changed per changed column — it drives both the
        # dirty tracker and the pane's repeat-duration reconciliation.
        # Publishing is suppressed for the duration: these cell changes
        # are DV-originated, so the per-cell republish observer must not
        # echo intermediate states — one publish at the end instead.
        self._suppress_publish = True
        try:
            for target in targets:
                target_path = tuple(target.path)

                for col_id, value in changed_values.items():
                    if getattr(target, col_id, None) == value:
                        continue

                    setattr(target, col_id, value)
                    self.row_manager.cell_changed = {
                        "path": target_path,
                        "col_id": col_id,
                    }
        finally:
            self._suppress_publish = False

        logger.info(
            f"DV step-params commit from Step {row.dotted_path()} applied to "
            f"{len(targets)} step(s)"
        )
        # Echo the final (post-reconciliation) state back so the DV
        # rebaselines its commit button on what the tree actually stored.
        if row.uuid == self._last_selected_uuid:
            self._publish_for_row(row)

    @observe("_set_cell_request_event", dispatch="ui")
    def _on_set_cell_request(self, event) -> None:
        """PROTOCOL_TREE_SET_CELL: a column-owning pane writes one value
        into the step that owns it (e.g. the fluorescence pane's
        live-tracking write-back). dispatch="ui" — it mutates rows.
        Ignored during a run: the executor owns the rows then, and pane
        edits are display-only."""
        try:
            set_cell_msg = ProtocolTreeSetCellMessage.deserialize(event.new)
        except Exception as e:
            logger.warning(f"failed to parse set-cell request: {e}")
            return
        if self._protocol_running:
            logger.info(f"set-cell for {set_cell_msg.col_id!r} ignored during a run")
            return
        row = self.row_manager.get_row_by_uuid(set_cell_msg.step_id)
        if row is None or isinstance(row, GroupRow):
            # Every GUI on a shared Redis hears every set-cell, also for steps
            # of a protocol only another one has loaded.
            logger.debug(f"set-cell for unknown step {set_cell_msg.step_id!r} dropped")
            return
        try:
            column = self.row_manager._column_by_id(set_cell_msg.col_id)
        except KeyError:
            logger.warning(
                f"set-cell for unknown column {set_cell_msg.col_id!r} dropped"
            )
            return
        value = column.model.deserialize(set_cell_msg.value)
        current = column.model.get_value(row)
        if set_cell_msg.only_if_set and current is None:
            return
        if current == value:
            return
        # set_value fires cell_changed, so the edit flows through the same
        # dirty tracking + rebroadcast path as a manual cell edit.
        self.row_manager.set_value(tuple(row.path), set_cell_msg.col_id, value)
        logger.info(
            f"set-cell applied to Step {row.dotted_path()} "
            f"column {set_cell_msg.col_id!r}"
        )

    @observe("_add_step_request_event", dispatch="ui")
    def _on_add_step_request(self, event) -> None:
        """PROTOCOL_TREE_ADD_STEP: insert a plugin-authored step. Runs on
        the GUI thread (row mutation); refused mid-run like set_cell."""
        if self._protocol_running:
            logger.warning("add_step request ignored: protocol running")
            return
        try:
            msg = ProtocolTreeAddStepMessage.deserialize(event.new)
        except Exception as e:
            logger.warning(f"bad add_step payload {event.new!r}: {e}")
            return
        self._suppress_publish = True
        try:
            _insert_step_from_message(self.row_manager, msg)
        finally:
            self._suppress_publish = False

    def _write_back_rows(self, row):
        """The step rows a device-viewer edit of step ``row`` is written to:
        every selected step while ``row`` is the current row of a
        multi-step selection, else ``row`` alone (e.g. a late message for a
        step the selection has already left)."""
        if row.uuid != self._last_selected_uuid:
            return [row]

        return [
            self.row_manager.get_row(path)
            for path in write_back_targets(self.row_manager, row.uuid)
        ]

    def _row_selected_key(self, row):
        """(step_id, group_id, selected_step_ids) a row_selected broadcast
        for current row ``row`` carries."""
        selected_step_ids = tuple(_selected_step_uuids(self.row_manager))

        if row is None:
            return None, None, selected_step_ids

        if isinstance(row, GroupRow):
            return None, row.uuid, selected_step_ids

        return row.uuid, None, selected_step_ids

    def _publish_row_selected(self, row) -> None:
        """Broadcast PROTOCOL_TREE_ROW_SELECTED: the current step's uuid
        plus every column's serialized value (step_id None for free mode /
        group selection), and every selected step's uuid in tree order.
        Column-owning panes (fluorescence) live-track the selection
        through this without reaching into the tree."""
        step_id, group_id, selected_step_ids = self._row_selected_key(row)
        cells = {}

        if step_id is not None:
            cells = {
                column.model.col_id: column.model.serialize(column.model.get_value(row))
                for column in self.row_manager.columns
            }

        self._last_row_selected_key = (step_id, group_id, selected_step_ids)
        protocol_tree_row_selected_publisher.publish(
            step_id=step_id,
            group_id=group_id,
            cells=cells,
            selected_step_ids=list(selected_step_ids),
        )

    def _publish_for_row(self, row, publish_row_selected=True) -> None:
        """Publish PROTOCOL_TREE_DISPLAY_STATE for the given row (or
        free-mode payload if row is None / a group). Gated only on the
        suppress flag — selection-driven publishes happen during a run
        too (executor advances + nav buttons + user clicks all push the
        DV to the right step display). ``publish_row_selected`` False
        leaves the PROTOCOL_TREE_ROW_SELECTED broadcast to the caller
        (the currentChanged slot defers it)."""
        if self._suppress_publish:
            return

        # Resolve the unsaved free-mode stash on any selection change
        # (step, group, or deselect) — spec §4.D requires the prompt
        # to fire whenever we leave free mode.
        if self._free_mode_stash is not None:
            choice = confirm(
                self.parent_widget,
                "You have unsaved changes from free mode.",
                title="Unsaved Free Mode Changes",
                informative=(
                    "There are electrode actuations or routes from free "
                    "mode that have not been saved to a protocol step."
                    "<br><br>Would you like to insert them as a new step?"
                ),
                yes_label="Insert as New Step",
                no_label="Discard Changes",
            )
            if choice == YES:
                self._insert_free_mode_as_new_step()
            self._free_mode_stash = None

        # While a protocol is running (incl. paused), selection-driven
        # publishes still fire so the DV follows the executor/nav — but they
        # must NOT hand the operator an editable viewer unless Advanced Mode is
        # on (#434). Without this, selecting a step mid-run unlocked electrode
        # actuation and route drawing. Idle: always editable.
        editable = (not self._protocol_running) or bool(self.advanced_mode)

        prev_uuid = self._last_selected_uuid
        if row is None or isinstance(row, GroupRow):
            self.actuated_channels = set()
            msg = ProtocolTreeDisplayMessage(free_mode=True, editable=editable)
            self._last_selected_uuid = ""
            if prev_uuid:
                logger.info("DV display --> free mode")
        else:
            # 1-indexed dotted-path id (matches the ID column display)
            # so the DV's status bar shows e.g. "Editing: Step 1.2"
            # rather than the bare row name (which defaults to "Step").
            dotted_id = row.dotted_path()
            step_label = f"Step {dotted_id}"
            write_back_count = len(write_back_targets(self.row_manager, row.uuid))

            # Viewer edits land on every selected step; say so.
            if write_back_count > 1:
                step_label += f" (+{write_back_count - 1} selected)"

            msg = ProtocolTreeDisplayMessage(
                electrodes=list(row.electrodes or []),
                routes=list(row.routes or []),
                step_id=row.uuid,
                step_label=step_label,
                free_mode=False,
                editable=editable,
                execution_params=_execution_params_for_row(row),
            )
            if row.uuid != prev_uuid:
                logger.info(
                    f"DV display  Step {dotted_id} {row.name!r} "
                    f"({len(msg.electrodes)} electrodes, "
                    f"{len(msg.routes)} routes)"
                )
                self.actuated_channels = set(
                    self.electrode_ids_channels_map[id] for id in row.electrodes
                )

            self._last_selected_uuid = row.uuid
        publish_message(
            topic=PROTOCOL_TREE_DISPLAY_STATE,
            message=msg.serialize(),
        )

        if publish_row_selected:
            self._publish_row_selected(row)

    def _insert_free_mode_as_new_step(self) -> None:
        """Reentrancy-guarded RowManager.add_step for the free-mode capture.
        Sets _suppress_publish around the mutation so the model-change
        cascade (which can fire selectionModel.currentChanged) does not
        trigger a duplicate publish from this same click."""
        stash = self._free_mode_stash
        if stash is None:
            return
        values = {
            "name": "Step (free-mode capture)",
            "electrodes": list(stash["electrodes"]),
            "routes": stash["routes"],
        }
        # Seed the sidebar's execution params into the new step (legacy
        # protocol_grid parity) — the DV carries them on free-mode state
        # messages for exactly this purpose.
        if stash.get("execution_params"):
            values.update(_col_values_from_execution_params(stash["execution_params"]))
        self._suppress_publish = True
        try:
            self.row_manager.add_step(parent_path=(), index=None, values=values)
        finally:
            self._suppress_publish = False

    @observe("_protocol_running_changed_event", dispatch="ui")
    def _on_protocol_running(self, event) -> None:
        # dispatch="ui" keeps this serialized on the GUI thread with the
        # row-mutating handlers that read _protocol_running (matches the prior
        # single-bridge ordering).
        self._protocol_running = bool(event.new)

    def _on_current_changed(self, current, _previous) -> None:
        """Qt slot wired to selectionModel().currentChanged. Resolves the
        QModelIndex to a row and publishes the device-viewer display for
        it now; its PROTOCOL_TREE_ROW_SELECTED follows one event-loop turn
        later (`_schedule_row_selected`), once the click's selection has
        settled."""
        if self._suppress_publish:
            return
        # Race guard: signal can fire after detach() clears _tree_widget.
        if self._tree_widget is None:
            return

        self._current_change_in_progress = True

        try:
            self._publish_for_row(
                self._row_for_index(current), publish_row_selected=False
            )
        finally:
            self._current_change_in_progress = False

        self._schedule_row_selected(forced=True)

    def _row_for_index(self, index):
        """The row at QModelIndex ``index``; None for an invalid or stale
        index."""
        if not index.isValid():
            return None

        try:
            return self.row_manager.get_row(self._tree_widget.index_to_path(index))
        except IndexError:
            return None

    def _on_selection_changed(self, _selected, _deselected):
        """Qt slot wired to selectionModel().selectionChanged. Selection
        changes that keep the current row (Ctrl+A, Ctrl-click deselect)
        fire no currentChanged, yet change row_selected's
        ``selected_step_ids`` — schedule a publish-only broadcast (no
        device-viewer redisplay, no free-mode prompt)."""
        if self._suppress_publish:
            return

        self._schedule_row_selected()

    def _schedule_row_selected(self, forced=False):
        """Queue ONE PROTOCOL_TREE_ROW_SELECTED broadcast for the next
        event-loop turn. Deferred because a mouse click moves the current
        index BEFORE it updates the selection (keyboard moves the reverse):
        a broadcast from inside currentChanged would carry the previous
        selection. Coalesced so one click — currentChanged plus
        selectionChanged — still yields a single broadcast. ``forced``
        (a current-row change) publishes even when the selection identity
        repeats, e.g. a protocol reload re-selecting a same-uuid step."""
        self._row_selected_forced = self._row_selected_forced or forced

        if self._row_selected_pending:
            return

        self._row_selected_pending = True
        GUI.invoke_later(self._flush_row_selected)

    def _flush_row_selected(self):
        """Publish the scheduled PROTOCOL_TREE_ROW_SELECTED for the current
        row; a selection-only change is skipped when its (step_id,
        group_id, selected_step_ids) repeats the last broadcast."""
        forced = self._row_selected_forced
        self._row_selected_pending = False
        self._row_selected_forced = False

        # The free-mode prompt's nested event loop can run this mid-
        # currentChanged; that slot schedules a forced flush once it
        # returns. Also guards a queued call landing after detach().
        if self._current_change_in_progress or self._tree_widget is None:
            return

        row = self._row_for_index(self._tree_widget.tree.currentIndex())

        if forced or self._row_selected_key(row) != self._last_row_selected_key:
            self._publish_row_selected(row)
