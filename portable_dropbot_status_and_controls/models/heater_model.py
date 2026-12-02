# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Range,
    Str,
    observe,
)

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    AUX_HEATER_CHANNEL,
    HEATER_CHANNEL_LABELS,
    MAIN_HEATER_CHANNEL,
    TEMP_TARGET_C_BOUNDS,
)
from template_status_and_controls.base_model import BaseStatusModel

# Local imports.
from ..consts import DEFAULT_TEMPERATURE_PRESETS, PORTABLE_DROPBOT_IMAGE
from ..preferences import PortableDropbotSettingsPreferences
from .presets import parse_presets


class HeaterChannelModel(HasTraits):
    """Qt-free state of one heater (Main or Aux); the Heater pane holds
    one per heater so their views and controls are symmetric."""

    #: The board's heater loop this model drives; fixed at construction.
    channel = Int(MAIN_HEATER_CHANNEL)
    name = Str("Main")

    temp_target_c = Range(
        *TEMP_TARGET_C_BOUNDS,
        37.0,
        desc="heater target temperature (°C); the board refuses targets "
        "within 5 °C of its heater max temperature (120 °C by default)",
    )
    set_target_button = Button("Set Target")
    #: Target quick picks (°C); the pane model keeps them in step with
    #: the Portable DropBot Settings preferences.
    temperature_presets = List(Float)

    #: Requested heater-control state; the board does not report a
    #: per-channel on/off, so this shows what was last asked for.
    enabled = Bool()
    #: True while ``enabled`` is being reset to a state the board is
    #: already in, so the controller does not publish it as a request.
    resetting = Bool()

    read_info_button = Button("Read")
    #: Last reading, as the text drawn on this heater's schematic shape.
    temp_info_display = Str("-", desc="Last reading of this heater")


class PortableDropbotHeaterModel(BaseStatusModel):
    """Qt-free state for the Heater pane: the Main and Aux heaters.
    (PID tuning and auto-tune live in the Advanced Controls pane.)
    Mutated only on the GUI thread."""

    DEFAULT_ICON_PATH = PORTABLE_DROPBOT_IMAGE

    #: Underneath the chip.
    main = Instance(HeaterChannelModel)
    #: On the side of the chip.
    aux = Instance(HeaterChannelModel)
    #: Both heaters, for the schematic.
    heaters = Property(List(Instance(HeaterChannelModel)), observe="main, aux")

    #: Target quick picks (°C), from the Portable DropBot Settings
    #: preferences; a tap sets that target at once. Mirrored onto both
    #: heaters.
    temperature_presets = List(Float)

    #: Settings the temperature presets are parsed from; the dock pane
    #: binds it to the application's node, so applied edits reach a
    #: running pane.
    preferences = Instance(PortableDropbotSettingsPreferences)

    def _main_default(self):
        return HeaterChannelModel(
            channel=MAIN_HEATER_CHANNEL,
            name=HEATER_CHANNEL_LABELS[MAIN_HEATER_CHANNEL],
            temperature_presets=self.temperature_presets,
        )

    def _aux_default(self):
        return HeaterChannelModel(
            channel=AUX_HEATER_CHANNEL,
            name=HEATER_CHANNEL_LABELS[AUX_HEATER_CHANNEL],
            temperature_presets=self.temperature_presets,
        )

    def _get_heaters(self):
        return [self.main, self.aux]

    def _temperature_presets_default(self):
        return parse_presets(
            DEFAULT_TEMPERATURE_PRESETS, *TEMP_TARGET_C_BOUNDS, decimals=1
        )

    @observe("connected")
    def _reset_enabled_on_disconnect(self, event):
        # The board turns its heaters off with the link; the last request
        # would otherwise keep the schematic lit and invert the next click.
        if event.new:
            return

        for heater in self.heaters:
            heater.resetting = True
            heater.enabled = False
            heater.resetting = False

    def heater_for_channel(self, channel):
        """Return the heater model of a board channel, or None for an unknown one."""
        return next(
            (heater for heater in self.heaters if heater.channel == channel), None
        )

    @observe("temperature_presets")
    def _mirror_temperature_presets(self, event):
        for heater in self.heaters:
            heater.temperature_presets = event.new

    @observe("preferences, preferences:temperature_presets")
    def _parse_temperature_presets(self, event):
        if self.preferences is None:
            return

        self.temperature_presets = parse_presets(
            self.preferences.temperature_presets, *TEMP_TARGET_C_BOUNDS, decimals=1
        )
