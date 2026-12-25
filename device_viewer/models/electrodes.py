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
from collections import defaultdict

# Enthought library imports.
from traits.api import (
    Array,
    Bool,
    Dict,
    File,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Set,
    Str,
    String,
    cached_property,
    observe,
)

# Microdrop package imports.
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop utils imports.
from microdrop_utils.remote_join import (
    is_joined_remote,
    skip_app_globals_write_when_joined,
)

# Local imports.
from ..consts import CHANNEL_AREAS_KEY, user_disabled_channels_mirror
from ..utils.dmf_utils import SvgUtil

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()


def _update_app_globals_on_trait_change_event(event, value_units=""):
    app_globals[event.name] = event.new
    logger.info(f"App Globals Update: {event.name}: {event.new} {value_units}")


class Electrode(HasTraits):
    """
    Electrode class for managing individual electrodes
    """

    #: Channel number
    channel = Instance(
        int, allow_none=True
    )  # Int() doesn't seem to follow allow_none for some reason

    #: Electrode id
    id = String()

    #: NDArray path to electrode
    path = Array(dtype=Float, shape=(None, 2))

    #: Electrode area in mm^2
    area = Float(allow_none=True)

    #: Scaled Electrode area in mm^2
    area_scaled = Float(allow_none=True)


class Electrodes(HasTraits):
    """
    Electrodes class for managing multiple electrodes
    """

    #: Dictionary of electrodes with keys being an electrode id and values being the
    #: electrode object
    electrodes = Dict(
        Str,
        Instance(Electrode),
        desc="Dictionary of electrodes with keys being an electrode id and values "
        "being the electrode object",
    )
    electrode_editing = Instance(Electrode)
    electrode_right_clicked = Instance(Electrode)

    svg_model = Instance(
        SvgUtil, allow_none=True, desc="Model for the SVG file if given"
    )

    #: Map of the unique channels found amongst the electrodes, and various electrode
    #: ids associated with them
    # Note that channel-electrode_id is one-to-many! So there is meaningful difference
    # in acting on one or the other
    electrode_ids_channels_map = Property(
        Dict(Str, Int), observe="electrodes.items.channel"
    )
    channels_electrode_ids_map = Property(
        Dict(Int, List(Str)), observe="electrode_ids_channels_map"
    )

    #: Map of the unique channels and their states, True means actuated, anything else
    #: means not actuated
    actuated_channels = Set(Int, desc="actuated channel ids.")

    #: Channels the user disabled from the context menu: drawn grey, mirrored
    #: to app_globals so every backend refuses to actuate or scan them.
    user_disabled_channels = Set(Int, desc="user-disabled channel ids.")

    #: Channels the hardware reports disabled (DISABLED_CHANNELS_CHANGED):
    #: drawn red; the firmware itself refuses to actuate them.
    hardware_disabled_channels = Set(Int, desc="hardware-disabled channel ids.")

    #: Every disabled channel, of either kind: marked as bad, never actuated.
    #: Observe the two sets above for changes — this union emits no .items.
    disabled_channels = Property(
        Set(Int),
        observe=["user_disabled_channels.items", "hardware_disabled_channels.items"],
    )

    #: Map of channel areas: depends on electrode areas, and which electrodes associated
    #: with each channel
    channel_electrode_areas_scaled_map = Property(
        Dict(Int, Float),
        observe=["svg_model.electrode_areas_scaled", "channels_electrode_ids_map"],
    )

    #: Flag indicating electrode areas are being updated in bulk (true on init).
    # If False: change made on single electrode only.
    _is_bulk_updating_electrode_areas = Bool(True)

    # ------------------- Magic methods ------------------------------------------------
    def __getitem__(self, item: Str) -> Electrode:
        return self.electrodes[item]

    def __setitem__(self, key, value):
        self.electrodes[key] = value

    def __iter__(self):
        return iter(self.electrodes.values())

    def __len__(self):
        return len(self.electrodes)

    # ------------------- Initialization -------------------------------------------
    def traits_init(self):
        """Overwrite any user-disabled channels a previous session left in
        app_globals, so the backends block only what this model shows.
        Joined to a Pi's MicroDrop, show the Pi's set instead."""

        if is_joined_remote():
            self.user_disabled_channels = user_disabled_channels_mirror.read()

            return

        user_disabled_channels_mirror.write(self.user_disabled_channels)

    # -------------------Trait Property getters and setters ----------------------------

    @cached_property
    def _get_disabled_channels(self):
        return self.user_disabled_channels | self.hardware_disabled_channels

    @cached_property
    def _get_electrode_ids_channels_map(self):
        """
        Creates a map from each electrode ID to its corresponding channel.
        This is the base property that iterates through the raw data.
        """
        logger.debug("Building electrode_id -> channel map...")
        electrode_ids_channels_map = {}
        for electrode_id, electrode in self.electrodes.items():
            electrode_ids_channels_map[electrode_id] = electrode.channel

        return electrode_ids_channels_map

    @cached_property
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

    @cached_property
    def _get_channel_electrode_areas_scaled_map(self):
        """
        Get the areas of all electrode area in mm^2 affected by each channel:
        I.e. If a channel maps to multiple electrode_ids, sum areas and map to channel.
        Electrodes without a channel are left out.

        :return: Dictionary of channel to area in mm^2
        """
        channel_electrode_areas_map = {}

        if self.channels_electrode_ids_map and self.svg_model.electrode_areas_scaled:
            # We can iterate over the electrode ids for each channel
            for channel, electrode_ids in self.channels_electrode_ids_map.items():
                if channel is None:
                    logger.info(
                        f"{len(electrode_ids)} electrode(s) have no channel: "
                        f"left out of the channel areas"
                    )
                    continue

                # Aggregate the electrode_ids using their area values
                total_area_scaled = sum(
                    [
                        self.svg_model.electrode_areas_scaled[electrode_id]
                        for electrode_id in electrode_ids
                    ]
                )

                # Set channel id scaled area
                channel_electrode_areas_map[channel] = total_area_scaled

        return channel_electrode_areas_map

    # -------------------Trait change handlers -----------------------------------------
    def _svg_model_changed(self, new_model: SvgUtil):
        logger.debug(f"Setting new electrode models based on new svg model {new_model}")
        self.electrodes.clear()
        new_electrodes = {}
        for k, v in new_model.electrodes.items():
            new_electrodes[k] = Electrode(channel=v.channel, path=v.path, id=k)

        # self.electrode_scale = new_model.pixel_scale
        self.electrodes.update(new_electrodes)  # Single update to model = single draw

        logger.debug(f"Created electrodes from SVG file: {new_model.filename}")

    # -------------------Public methods ------------------------------------------------
    def set_electrodes_from_svg_file(self, svg_file: File):
        """
        Get electrodes from SVG file
        :param svg_file: Path to SVG file
        :return: Dictionary of electrodes
        """

        self.svg_model = SvgUtil(filename=svg_file)
        logger.debug(f"Setting electrodes from SVG file: {svg_file}")

    def clear_electrode_states(self):
        self.actuated_channels.clear()
        self.electrode_editing = None

    def any_electrode_on(self) -> bool:
        """
        Check if any electrode is on
        :return: True if any electrode is on, False otherwise
        """
        return len(self.actuated_channels) > 0

    def get_activated_electrode_area_mm2(self) -> float:
        """
        Get the areas of all activated electrodes in mm^2
        :return: Dictionary of electrode id to area in mm^2
        """
        if self.svg_model is not None:
            total_area = 0.0
            for channel in self.actuated_channels:
                electrodes = self.channels_electrode_ids_map[channel]

                for electrode_id in electrodes:
                    total_area += self.svg_model.electrode_areas_scaled.get(
                        electrode_id, 0
                    )

            return total_area

        return 0

    def svg_save_as(self, new_file):
        self.svg_model.save_to_file(new_file, self.electrode_ids_channels_map)

    def svg_save(self):
        self.svg_save_as(self.svg_model.filename)

    #### Observer methods ######
    @observe("svg_model.electrode_areas_scaled")
    def update_scaled_electrode_areas(self, event):
        logger.info(
            "Scaled electrode areas map changed. Updating electrode model with new area"
        )
        self._is_bulk_updating_electrode_areas = True
        try:
            for electrode_id, electrode in self.electrodes.items():
                electrode.area_scaled = self.svg_model.electrode_areas_scaled[
                    electrode_id
                ]

        finally:
            self._is_bulk_updating_electrode_areas = False

    @observe("svg_model.electrode_areas")
    def update_electrode_areas(self, event):
        logger.info(
            "Scaled electrode areas map changed. Updating electrode model with new area"
        )
        self._is_bulk_updating_electrode_areas = True
        try:
            for electrode_id, electrode in self.electrodes.items():
                electrode.area = self.svg_model.electrode_areas[electrode_id]

        finally:
            self._is_bulk_updating_electrode_areas = False

    @observe("electrodes:items:area_scaled", post_init=True)
    def electrode_area_scaled_changed(self, event):
        """
        Handle cases when the area information is changed at the electrode level
        post init.
        """

        if not self._is_bulk_updating_electrode_areas:
            electrode_id = event.object.id
            self.svg_model.electrode_areas_scaled[electrode_id] = event.new

            # find channel affected by this electrode.
            channel_affected = self.electrode_ids_channels_map[electrode_id]
            # apply change in area to this channel's area
            area_change = event.new - event.old
            self.svg_model.electrode_areas_scaled[channel_affected] += area_change

    @observe(CHANNEL_AREAS_KEY)
    def _channel_electrode_areas_scaled_map_changed(self, event):
        # A joined Pi keeps the channel areas of its own device load.
        if skip_app_globals_write_when_joined("this computer's channel areas"):
            return

        _update_app_globals_on_trait_change_event(event)

    @observe("user_disabled_channels.items, svg_model")
    def _mirror_user_disabled_channels_to_app_globals(self, event):
        """Keep the backends' copy current on every change and device load.

        Registered at construction, so it runs before any outside observer
        of the set — the publish controller's actuation republish included.
        """
        # A joined Pi writes its own copy, of the set the layout mirror sent.
        if skip_app_globals_write_when_joined("this computer's disabled channels"):
            return

        user_disabled_channels_mirror.write(self.user_disabled_channels)
