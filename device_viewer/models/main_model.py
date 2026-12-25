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
from pathlib import Path

# Enthought library imports.
from pyface.undo.api import UndoManager
from traits.api import (
    UUID,
    Bool,
    DelegatesTo,
    Dict,
    Enum,
    Event,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Str,
    observe,
    provides,
)
from traits.observation.events import TraitChangeEvent

# Microdrop package imports.
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop utils imports.
from microdrop_utils.decorators import debounce
from microdrop_utils.remote_join import skip_app_globals_write_when_joined

# Local imports.
from ..consts import (
    BASE_INTERACTION_MODES,
    DEFAULT_ZONE_TYPES,
    DEVICE_REPO_DIR_KEY,
    DEVICE_SVG_PATH_KEY,
    ZONES_KEY,
)
from ..default_settings import (
    default_alphas,
    default_visibility,
    electrode_fill_key,
    electrode_outline_key,
    electrode_text_key,
)
from ..interfaces.i_main_model import IDeviceViewMainModel
from ..interfaces.i_route_execution_service import IRouteExecutionService
from ..preferences import DeviceViewerPreferences
from ..services.route_execution_service import RouteExecutionService
from ..utils.camera import qpointf_list_deserialize, qpointf_list_serialize
from .alpha import AlphaValue
from .calibration import CalibrationModel
from .electrodes import Electrodes
from .perspective import PerspectiveModel
from .route import RouteLayerManager
from .volume_estimate import VolumeEstimateModel
from .zones import ZoneLayerManager, ZoneType

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()


@provides(IDeviceViewMainModel)
class DeviceViewMainModel(HasTraits):
    # Compose device view model using components
    routes = Instance(RouteLayerManager)
    #: Electrode zones (#596): named, colored regions drawn on the device.
    zones = Instance(ZoneLayerManager)
    electrodes = Instance(Electrodes)
    preferences = Instance(DeviceViewerPreferences)
    calibration = Instance(CalibrationModel)

    #: Live droplet volume from the capacitance reading and actuated area.
    volume_estimate = Instance(VolumeEstimateModel, ())

    # add services
    route_execution_service = Instance(IRouteExecutionService)
    route_execution_service_executing = Bool(False)
    route_execution_service_paused = Bool(False)

    #: Commit sidebar edits to the selected step without a click (#969);
    #: seeded from, and saved to, the preference of the same name.
    auto_commit_to_step = Bool(True)

    #: What the one Commit to Step button shows, and what a press does:
    #: "unavailable" (no step: disabled), "auto" (auto-commit on: press
    #: turns it off), "pending" (edits to commit: press commits), "idle"
    #: (nothing to commit: press turns auto-commit on). A top-level trait,
    #: so the view's visible_when / enabled_when re-evaluate on it — they
    #: do not track nested paths like `object.routes.commit_enabled`.
    commit_button_state = Property(
        Enum("unavailable", "auto", "pending", "idle"),
        observe="auto_commit_to_step, step_id, routes.commit_enabled",
    )

    #: Fired by a press in the "pending" state; the dock pane publishes the
    #: sidebar's settings to the selected step.
    commit_requested = Event()

    #: True while a sidebar edit waits to be auto-committed: auto-commit is
    #: on, a step is selected, no protocol runs, and the sidebar differs
    #: from the step's stored values. Loading a step baselines the sidebar,
    #: so a step switch never makes it due.
    auto_commit_due = Property(
        Bool,
        observe="auto_commit_to_step, protocol_running, step_id, routes.commit_enabled",
    )

    # Mirror of routes.repeats_frozen at the top level so the sidebar's
    # Repetitions / Repeat Duration spinners re-evaluate `enabled_when`
    # reliably when a loop is added/removed or Lin Reps is toggled.
    routes_repeats_frozen = DelegatesTo("routes", prefix="repeats_frozen")

    # Mirror of routes.lanes_in_out so the lane spinners' labels switch
    # frame reliably (visible_when on a nested path does not re-evaluate).
    routes_lanes_in_out = DelegatesTo("routes", prefix="lanes_in_out")
    routes_rotation_lock = DelegatesTo("routes", prefix="rotation_lock")

    # route Execution status display
    execution_status = Str("")

    # ---------------- Device View Traits -----------------------

    undo_manager = Instance(UndoManager)  # Undo manager

    # Draw: User can draw a single segment. Switches to draw-edit for
    # extending the segment immediately
    # Edit: User can only extend selected segment
    # Edit-Draw: Same as edit except we switch to draw on mouserelease
    # Auto: Autorouting. User can only autoroute. Switches to edit once
    # path has been created
    # Merge: User can only merge paths. They cannot edit.
    # Channel-Edit: User can edit the channel of an electrode.
    # Display: User can only view the device. No editing allowed.
    # Camera-Edit: User can edit the perspective correction of the camera feed
    # Pan: User can pan svg device (useful when zoomed in)
    # Zone / Zone-Select: User draws electrode zones / picks a drawn zone region.
    # To change the mode, set the mode property and clean up any
    # references/inconsistencies

    #: Every value ``mode`` may take: the base modes, then those the
    #: attached device viewer layers (#650) add and remove at runtime.
    available_modes = List(Str, list(BASE_INTERACTION_MODES))

    mode = Enum(values="available_modes")
    last_mode = Enum(values="available_modes")

    # Editor related properties
    mode_name = Property(Str, observe="mode")
    editable = Property(Bool, observe="mode")
    message = Str("")  # Message to display in the table view

    last_capacitance = Property(Float, depends_on="calibration.last_capacitance")
    liquid_capacitance_over_area = Property(
        Float, depends_on="calibration.liquid_capacitance_over_area"
    )
    filler_capacitance_over_area = Property(
        Float, depends_on="calibration.filler_capacitance_over_area"
    )

    electrode_scale = Property(Float, observe="electrodes.svg_model.area_scale")

    #: The loaded device's key — its SVG file's stem, which keys per-device
    #: state such as the saved camera-alignment endpoints; "" with no device.
    device_key = Property(Str, observe="electrodes.svg_model.filename")

    # mode properties
    step_id = Instance(
        str, allow_none=True
    )  # The step_id of the current step, if any. If None, we are in free mode.
    step_label = Instance(
        str, allow_none=True
    )  # The label of the current step, if any.
    free_mode = Bool(True)  # Whether we are in free mode (no step_id)
    # Idle phase-navigation mode (#493): step through the selected step's
    # route phases while no protocol runs. Synced with the protocol tree
    # over PHASE_NAVIGATION_MODE.
    phase_navigation_mode = Bool(False)
    protocol_running = Bool(False)  # is protocol running
    realtime_mode = Bool(False)
    connected = Bool(False)  # is dropbot connected

    #: A Find Liquid started here awaits its reply: DROPLETS_DETECTED names no
    #: requester, and protocol columns report their own failures.
    find_liquid_pending = Bool(False)

    uuid = UUID(
        desc="The uuid of the model. Used to figure out if a state message is "
        "from this model or not."
    )

    # -------------------------------------- events ----------------------------------
    zoom_in_event = Event(desc="Increase device view scale -- zoom into device view")
    zoom_out_event = Event(desc="Decrease device view scale -- zoom out of device view")
    reset_view_event = Event(desc="Reset device view scaling -- reset zoom")

    # --------------------------- Alpha Color Model ---------------------------
    alpha_map = (
        List()
    )  # We store the dict as a list since TraitsUI doesnt support dicts

    #: key -> AlphaValue lookup over alpha_map. get_alpha runs inside the
    #: per-electrode recolor loop every protocol phase, so it must not be
    #: a linear scan of the list (the list stays the TraitsUI-editable
    #: source of truth; entries are mutated in place, so the index only
    #: rebuilds when list membership changes).
    _alpha_index = Dict()

    @observe("alpha_map")
    @observe("alpha_map.items")
    def _rebuild_alpha_index(self, event):
        self._alpha_index = {
            alpha_value.key: alpha_value for alpha_value in self.alpha_map
        }

    # ------------------ Camera Model --------------------
    camera_perspective = Instance(PerspectiveModel, PerspectiveModel())

    # ------------------ Device View Perspective --------------------
    # Cumulative device-view rotation in degrees (0/90/180/270). Persisted
    # via preferences and applied to the QGraphicsView at startup.
    device_rotation_deg = Int(0)

    def load_camera_perspective_from_preferences(self):
        _reference_rect = qpointf_list_deserialize(
            self.preferences.preferences.get("camera.reference_rect", "[]")
        )
        _transformed_reference_rect = qpointf_list_deserialize(
            self.preferences.preferences.get("camera.transformed_reference_rect", "[]")
        )

        if _reference_rect:
            self.camera_perspective.reference_rect = _reference_rect

        if _transformed_reference_rect:
            self.camera_perspective.transformed_reference_rect = (
                _transformed_reference_rect
            )

    def load_device_perspective_from_preferences(self):
        raw = self.preferences.preferences.get("device_view.rotation_deg", "0")
        try:
            self.device_rotation_deg = int(raw) % 360
        except (TypeError, ValueError):
            # Corrupt preference value -- fall back to the default (0).
            pass

    def load_calibration_data_from_preferences(self):
        """Restore the last measured calibration capacitances so the sidebar
        starts at the previous session's values. Data-only, mirroring the
        camera reference-rect persistence -- no preferences-pane view."""

        # The calibration observers publish to app_globals; a joined Pi keeps
        # its own calibration.
        if skip_app_globals_write_when_joined("this computer's calibration"):
            return

        saved = self.preferences.preferences
        l_cap_pref = str(saved.get("calibration.liquid_capacitance_over_area"))
        f_cap_pref = str(saved.get("calibration.filler_capacitance_over_area"))

        # Never calibrated on this machine (absent, or saved as None before a
        # first calibration): the normal state, not a failure.
        if l_cap_pref == f_cap_pref == "None":
            logger.info("No calibration data saved in preferences yet")

            return

        try:
            # Its date first, so the values do not briefly read as undated.
            self.calibration.calibrated_on = saved.get("calibration.calibrated_on", "")
            self.calibration.liquid_capacitance_over_area = float(l_cap_pref)
            self.calibration.filler_capacitance_over_area = float(f_cap_pref)

            logger.info(
                f"Loaded calibration data from preferences:\n"
                f"filler cap = {self.calibration.filler_capacitance_over_area}"
                f"pF / mm^2;\n"
                f"liquid cap = {self.calibration.liquid_capacitance_over_area}"
                f"pF / mm^2"
            )

        except (TypeError, ValueError):
            logger.warning(
                f"Failed to load calibration data from preferences: since "
                f"values were not floats: liquid cap preference = {l_cap_pref}, "
                f"filler capacitance preference = {f_cap_pref}"
            )

    # ------------------ Initialization --------------------
    def traits_init(self):
        """Initialize the model with default traits."""

        # A dynamic Enum computes its default on first read, so the first
        # mode change would report old=<undefined>; store the defaults
        # quietly so mode observers always see a real previous mode.
        self.trait_setq(mode=self.mode, last_mode=self.last_mode)

        self.electrodes = Electrodes()
        self.routes = RouteLayerManager(message=self.message, mode=self.mode)

        if self.preferences:
            self.routes.max_width = self.preferences.max_slug_width
            self.auto_commit_to_step = self.preferences.auto_commit_to_step

        self.calibration = CalibrationModel(electrodes=self.electrodes)
        self.zones = ZoneLayerManager(globals_key=ZONES_KEY)

        self.route_execution_service = RouteExecutionService(model=self)

        # Initialize the alpha map with default values
        if self.preferences:
            self.alpha_map = [
                self._saved_alpha_value(
                    key, default_alphas[key], default_visibility[key]
                )
                for key in default_alphas
            ]

        self._seed_zone_types_from_preferences()
        self._sync_volume_estimate()

    @observe("preferences:max_slug_width", post_init=True)
    def _max_slug_width_changed(self, event):
        """The sliders follow the preference as soon as it is applied."""
        if self.routes is not None and self.preferences is not None:
            self.routes.max_width = self.preferences.max_slug_width

    @observe("auto_commit_to_step", post_init=True)
    def _save_auto_commit_to_step(self, event):
        if self.preferences is not None:
            self.preferences.auto_commit_to_step = event.new

    @observe("routes:commit_to_step_btn")
    def _commit_button_pressed(self, event):
        state = self.commit_button_state

        if state == "auto":
            self.auto_commit_to_step = False

        elif state == "pending":
            self.commit_requested = True

        elif state == "idle":
            self.auto_commit_to_step = True

    # ------------------------- Properties ------------------------

    def _get_commit_button_state(self):
        if not self.step_id or self.routes is None:
            return "unavailable"

        if self.auto_commit_to_step:
            return "auto"

        if self.routes.commit_enabled:
            return "pending"

        return "idle"

    def _get_auto_commit_due(self):
        return bool(
            self.auto_commit_to_step
            and not self.protocol_running
            and self.step_id
            and self.routes is not None
            and self.routes.commit_enabled
        )

    def _get_electrode_scale(self):
        if self.electrodes.svg_model is not None:
            return self.electrodes.svg_model.area_scale
        return None

    def _set_electrode_scale(self, value):
        if self.electrodes.svg_model is not None:
            self.electrodes.svg_model.area_scale = value

    def _get_device_key(self):
        svg_model = self.electrodes.svg_model

        if svg_model is None or not svg_model.filename:
            return ""

        return Path(str(svg_model.filename)).stem

    def _get_mode_name(self):
        return self.mode.title().replace("-", " ")

    def _get_editable(self):
        return self.mode != "display"

    def _set_editable(self, value: bool):
        if not value:
            self.mode = "display"
        elif self.mode == "display":
            self.mode = "edit"  # Default to edit mode if editable is set to True

    def _get_last_capacitance(self):
        return self.calibration.last_capacitance

    def _get_liquid_capacitance_over_area(self):
        return self.calibration.liquid_capacitance_over_area

    def _get_filler_capacitance_over_area(self):
        return self.calibration.filler_capacitance_over_area

    def _set_last_capacitance(self, value):
        self.calibration.last_capacitance = value

    def _set_liquid_capacitance_over_area(self, value):
        self.calibration.liquid_capacitance_over_area = value

    def _set_filler_capacitance_over_area(self, value):
        self.calibration.filler_capacitance_over_area = value

    # ------------------------ Methods ---------------------------------

    def reset(self):
        self.electrodes.clear_electrode_states()
        self.routes.clear_routes()

    def _seed_zone_types_from_preferences(self):
        """Zone types are app-global: restore them from preferences, or seed
        the defaults on a fresh install."""
        names = dict(self.preferences.zone_type_names) if self.preferences else {}
        colors = dict(self.preferences.zone_type_colors) if self.preferences else {}
        if names:
            for zone_id, name in names.items():
                self.zones.zone_types.append(
                    ZoneType(
                        id=zone_id,
                        name=name,
                        color=colors.get(zone_id) or self.zones.next_color(),
                    )
                )
        else:
            for name, color in DEFAULT_ZONE_TYPES:
                self.zones.add_zone_type(name, color)
        if self.zones.zone_types:
            self.zones.selected_zone_type = self.zones.zone_types[0]

    def load_zones_from_device(self):
        """Point the zone manager at the freshly loaded device and restore
        the regions stored in its SVG.

        Returns
        -------
        int
            Number of records dropped or trimmed for referencing electrode
            ids missing from this device (see ``ZoneLayerManager.load_records``).
        """
        svg_model = self.electrodes.svg_model
        self.zones.set_device(
            svg_model.polygons,
            self.electrodes.electrode_ids_channels_map,
            svg_model.neighbours,
            device_path=svg_model.filename,
        )
        return self.zones.load_records(svg_model.zone_records)

    def _saved_alpha_value(self, key, alpha, visible):
        """Return the opacity row for ``key`` as last saved in preferences.

        ``alpha`` and ``visible`` are the first-run defaults, recorded in
        preferences for a key seen for the first time.
        """
        if key not in self.preferences.default_alphas:
            self.preferences.default_alphas[key] = alpha

        if key not in self.preferences.default_visibility:
            self.preferences.default_visibility[key] = visible

        return AlphaValue(
            key=key,
            alpha=self.preferences.default_alphas[key],
            visible=self.preferences.default_visibility[key],
        )

    def add_alpha_row(self, key, alpha, visible):
        """Append an opacity-table row; saved preferences beat the defaults."""
        if self.preferences:
            alpha_value = self._saved_alpha_value(key, alpha, visible)
        else:
            alpha_value = AlphaValue(key=key, alpha=alpha, visible=visible)

        self.alpha_map.append(alpha_value)

    def remove_alpha_row(self, key):
        """Drop the opacity-table row for ``key``; its saved values stay."""
        alpha_value = self._alpha_index.get(key)

        if alpha_value is not None:
            self.alpha_map.remove(alpha_value)

    def add_mode(self, mode):
        """Accept ``mode`` as a value of the ``mode`` trait."""
        self.available_modes.append(mode)

    def remove_mode(self, mode):
        """Withdraw ``mode``, first leaving it for display if it is active."""
        if self.mode == mode:
            self.mode = "display"

        # Set after leaving: the mode observer records the mode just left.
        if self.last_mode == mode:
            self.last_mode = "display"

        self.available_modes.remove(mode)

    def get_alpha(self, key: str) -> float:
        """Get the alpha value for a given key."""
        alpha_value = self._alpha_index.get(key)
        if alpha_value is None:
            return 1.0  # Default alpha if not found
        return alpha_value.alpha / 100 if alpha_value.visible else 0.0

    def set_alpha(self, key: str, alpha: float):
        """Set the alpha value for a given key."""
        alpha_value = self._alpha_index.get(key)
        if alpha_value is not None:
            alpha_value.alpha = alpha
            return
        # If not found, add a new alpha value (the items observer re-indexes)
        self.alpha_map.append(AlphaValue(key=key, alpha=alpha))

    @debounce(0.2)
    def set_visible(self, key: str, visible: bool):
        """Set the visibility of a given alpha value."""
        alpha_value = self._alpha_index.get(key)
        if alpha_value is not None:
            alpha_value.visible = visible

    def goto_last_mode(self):
        logger.debug(f"Going to last mode: {self.last_mode}")
        self.mode = self.last_mode

    def flip_mode_activation(self, mode):
        """
        Method to enter mode if it is different from the current mode.
        Exits mode to last mode if mode is current mode.
        """
        if self.mode == mode:
            logger.debug(
                f"Current mode is given mode ({mode}), reverting to last mode "
                f"({self.last_mode})."
            )
            self.goto_last_mode()
        else:
            logger.debug(
                f"Current mode ({self.mode}) is not given mode ({mode}), "
                f"setting given mode"
            )
            self.mode = mode

    def measure_filler_capacitance(self):
        """measuring filler capacitance."""
        self.calibration.measure_filler_capacitance()

    def measure_liquid_capacitance(self):
        """P measuring liquid capacitance."""
        self.calibration.measure_liquid_capacitance()

    # ------------------ Observers ------------------------------------

    @observe("mode")
    def mode_change(self, event):
        logger.debug(f"Mode change. New mode is: {event.new}")
        # Do not store last mode when moving between the two camera alignment modes.
        # They are one "super" mode.
        if not (event.old == "camera-edit" and event.new == "camera-place") and not (
            event.new == "camera-edit" and event.old == "camera-place"
        ):
            logger.debug(f"Setting last mode to {event.old}")
            self.last_mode = event.old  # for use in goto_last_mode method

        if event.old == "merge" and event.new != "merge":  # We left merge mode
            self.message = ""
            self.routes.layer_to_merge = None
        if (
            event.old == "channel-edit" and event.new != "channel-edit"
        ):  # We left channel-edit mode
            self.electrodes.electrode_editing = None
        if event.old != "camera-place" and event.new == "camera-place":
            # Reset the rectangles when entering camera-place mode
            self.camera_perspective.reset_rects()
            self.set_visible(
                electrode_fill_key, False
            )  # Set the fill alpha low for visibility
            self.set_visible(
                electrode_text_key, False
            )  # Set the text alpha low for visibility
            self.set_visible(
                electrode_outline_key, True
            )  # Keep the outline visible for editing
        # if (event.old == "camera-edit" or event.old == "camera-place") and event.new
        # != "camera-edit" and event.new != "camera-place": # We left camera-edit mode
        #     self.set_visible(electrode_fill_key, True)  # Restore fill visibility
        #     self.set_visible(electrode_text_key, True)  # Restore text

    @observe("routes.layers.items.route.route.items")
    @observe("electrodes.channels_electrode_ids_map.items")
    def update_route_label(self, event):
        """
        Update label for electrodes path based on channel for electrodes.
        """
        if self.routes is not None:
            for layer in self.routes.layers:
                if layer.route.route:
                    # Update the name of the route layer based on the
                    # current channel map
                    layer.name = layer.route.get_name(
                        self.electrodes.channels_electrode_ids_map
                    )
                else:
                    layer.name = "Null route"

    @observe("electrodes.svg_model.filename")
    def push_globals(self, event):
        logger.debug(f"push_globals: {event.name}: {event.new}")

        # Paths on this computer; a joined Pi's run report reads its own.
        if skip_app_globals_write_when_joined("the device SVG and repo paths"):
            return

        if self.electrodes.svg_model:
            filename = self.electrodes.svg_model.filename
            # Full path published to globals, so consumers (e.g. the protocol
            # logger's device heatmap) can load the file without reaching into
            # this model.
            app_globals[DEVICE_SVG_PATH_KEY] = str(filename)
            # Repo dir published alongside it, so consumers (e.g. the legacy
            # protocol import) can place a device SVG where Device > Load
            # will find it without reaching into this plugin's preferences.
            if self.preferences is not None:
                app_globals[DEVICE_REPO_DIR_KEY] = str(self.preferences.DEVICE_REPO_DIR)
        # Start-up order: the filename observer fires before the SVG is in.
        else:
            logger.debug(
                "Unable to push svg filename to globals yet. Need svg_model "
                "to fully initialize."
            )

    @observe("electrode_scale")
    def update_stored_capacitances_on_area_scale_change(self, event):
        # new_area = old_area * new_scale ==> cap/new_area =
        # cap/(old_area * new_scale) = old_cap_over_area / new_scale
        if event.new:
            if self.liquid_capacitance_over_area:
                self.liquid_capacitance_over_area /= event.new

            if self.filler_capacitance_over_area:
                self.filler_capacitance_over_area /= event.new

    ### update default alpha values with current values for persistence
    @observe("alpha_map.items.[alpha, visible]")
    def _alpha_values_changed(self, event):
        # Rows added or removed (by a device viewer layer) change no value.
        if not isinstance(event.object, AlphaValue):
            return

        change_type = event.name

        if change_type == "alpha":
            self.preferences.default_alphas[event.object.key] = event.new

        elif change_type == "visible":
            self.preferences.default_visibility[event.object.key] = event.new

    ### zone types are app-global: mirror them into preferences
    @observe("zones.zone_types.items, zones.zone_types.items.[name, color]")
    def _zone_types_changed(self, event):
        if self.preferences is None:
            return
        if isinstance(event, TraitChangeEvent) and event.name == "zones":
            # Fired when `self.zones` itself is (re)assigned in traits_init,
            # before _seed_zone_types_from_preferences populates it -- skip,
            # or this clobbers preferences with the not-yet-seeded empty list.
            return
        self.preferences.zone_type_names = {
            zone_type.id: zone_type.name for zone_type in self.zones.zone_types
        }
        self.preferences.zone_type_colors = {
            zone_type.id: zone_type.color for zone_type in self.zones.zone_types
        }

    ### regions travel with the device: keep the SVG model's records current
    @observe(
        "zones.regions.items, zones.regions.items.[zone_id, visible], "
        "zones.regions.items.electrode_ids.items"
    )
    def _zone_regions_changed(self, event):
        svg_model = self.electrodes.svg_model
        if svg_model is not None:
            svg_model.zone_records = self.zones.to_records()

    ### channel edits change what a zone resolves to
    @observe("electrodes.electrodes.items.channel", post_init=True)
    def _electrode_channel_changed_for_zones(self, event):
        if isinstance(event, TraitChangeEvent) and event.name == "electrodes":
            # Fired when `self.electrodes` itself is (re)assigned in
            # traits_init, before `self.zones` exists yet -- skip.
            return
        self.zones.update_channel_map(self.electrodes.electrode_ids_channels_map)

    @observe("camera_perspective:transformation")
    def _camera_perspective_changed(self, event=None):

        if not self.camera_perspective.persisted:
            return

        self.preferences.preferences.set(
            "camera.reference_rect",
            qpointf_list_serialize(self.camera_perspective.reference_rect),
        )
        self.preferences.preferences.set(
            "camera.transformed_reference_rect",
            qpointf_list_serialize(self.camera_perspective.transformed_reference_rect),
        )

    @observe("device_rotation_deg")
    def _device_perspective_changed(self, event=None):
        self.preferences.preferences.set(
            "device_view.rotation_deg", str(self.device_rotation_deg)
        )

    @observe(
        "calibration:liquid_capacitance_over_area, "
        "calibration:filler_capacitance_over_area, "
        "calibration:calibrated_on"
    )
    def _calibration_data_changed(self, event=None):
        """Persist the calibration capacitances so they survive a restart
        (loaded back via load_calibration_data_from_preferences)."""
        self.preferences.preferences.set(f"calibration.{event.name}", str(event.new))

        logger.info(f"Preferences: {event.name} changed to {event.new}")

    @observe(
        "calibration:[last_capacitance, liquid_capacitance_over_area, "
        "filler_capacitance_over_area]",
        post_init=True,
    )
    @observe("electrodes:actuated_channels.items", post_init=True)
    @observe("electrode_scale, preferences:gap_height_um", post_init=True)
    def _sync_volume_estimate(self, event=None):
        """Feed the volume estimate the latest reading, area and calibration."""

        # traits_init assigns ``electrodes`` (firing ``electrode_scale``)
        # before ``calibration`` exists; it syncs once both do.
        if self.calibration is None:
            return

        self.volume_estimate.trait_set(
            capacitance_pf=self.calibration.last_capacitance,
            actuated_area_mm2=self.electrodes.get_activated_electrode_area_mm2(),
            liquid_capacitance_over_area=self.liquid_capacitance_over_area,
            filler_capacitance_over_area=self.filler_capacitance_over_area,
        )

        if self.preferences is not None:
            self.volume_estimate.gap_um = self.preferences.gap_height_um

    @observe("protocol_running")
    def _protocol_running_changed(self, event=None):
        """
        First time protocol running toggled on, set model editable mode to false
        """
        if event.new:
            logger.info("Protocol running. Model is not not editable.")
            self.editable = False

            # From here a failed reply is taken for the protocol's; a refused
            # Find Liquid gets no reply and would leave this set.
            self.find_liquid_pending = False
