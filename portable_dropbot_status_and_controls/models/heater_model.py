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
import time

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Callable,
    Float,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Range,
    Str,
    Union,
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
from ..consts import (
    DEFAULT_TEMPERATURE_PRESETS,
    HEATER_PRESET_MATCH_TOLERANCE_C,
    HEATER_REQUEST_PENDING_S,
    PORTABLE_DROPBOT_IMAGE,
)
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
    #: Fired to send ``temp_target_c`` to the board.
    set_target_button = Button("Set Target")
    #: Target quick picks (°C); the pane model keeps them in step with
    #: the Portable DropBot Settings preferences.
    temperature_presets = List(Float)

    #: The preset equal to the target (within a tolerance), or None when
    #: the target matches no preset; the card highlights that button.
    active_preset_c = Property(
        Union(None, Float), observe="temp_target_c, temperature_presets.items"
    )

    #: Whether the heater loop is on; synced from the board's STATUS
    #: ``temp_onoff`` and toggled by the card's flame tab.
    enabled = Bool()
    #: True while ``enabled`` is being set to a state the board already
    #: reports, so the controller does not publish it as a request.
    resetting = Bool()

    #: Last reading (°C) of this heater; None until the board reports one.
    current_temp_c = Union(None, Float)
    #: Loop output (PWM %); None until the board reports one.
    output_pct = Union(None, Float)
    #: The on/off state the user asked for and the board has not yet
    #: reported; None when no request is in flight. Until the deadline the
    #: stream's stale (old) state is ignored, so it cannot flicker the card back.
    pending_on = Union(None, Bool)
    #: The ``clock`` time after which the board's report wins over ``pending_on``.
    pending_on_deadline = Float()
    #: The target (°C) the user asked for and the board has not yet reported;
    #: None when no request is in flight. Same rules as ``pending_on``.
    pending_target_c = Union(None, Float)
    #: The ``clock`` time after which the board's report wins over
    #: ``pending_target_c``.
    pending_target_deadline = Float()
    #: Monotonic seconds; replaced by a controllable one in tests.
    clock = Callable(time.monotonic)

    #: The reading as the card shows it.
    reading_display = Property(Str, observe="current_temp_c")
    #: The output power as the card shows it.
    power_display = Property(Str, observe="output_pct")

    def _get_active_preset_c(self):
        return next(
            (
                preset
                for preset in self.temperature_presets
                if abs(preset - self.temp_target_c) < HEATER_PRESET_MATCH_TOLERANCE_C
            ),
            None,
        )

    def _get_reading_display(self):
        if self.current_temp_c is None:
            return "-"

        return f"{self.current_temp_c:.1f} °C"

    def _get_power_display(self):
        if self.output_pct is None:
            return "PWM -"

        return f"PWM {self.output_pct:.0f}%"

    def request_target(self, target_c):
        """Set the target and send it to the board at once."""
        self.temp_target_c = target_c
        self.set_target_button = True

    @observe("enabled")
    def _await_requested_on(self, event):
        # A change not applied from a board report is the user's request.
        if self.resetting:
            return

        self.pending_on = event.new
        self.pending_on_deadline = self.clock() + HEATER_REQUEST_PENDING_S

    @observe("set_target_button")
    def _await_requested_target(self, event):
        self.pending_target_c = self.temp_target_c
        self.pending_target_deadline = self.clock() + HEATER_REQUEST_PENDING_S

    def _is_old_target(self, target_c):
        """Whether ``target_c`` is the stale value of a request in flight;
        settles the request once the board reports it or the deadline passes."""
        if self.pending_target_c is None:
            return False

        reported_requested = (
            abs(target_c - self.pending_target_c) < HEATER_PRESET_MATCH_TOLERANCE_C
        )

        if reported_requested or self.clock() >= self.pending_target_deadline:
            self.pending_target_c = None

            return False

        return True

    def _is_old_on(self, on):
        """Whether ``on`` is the stale state of a request in flight; settles
        the request once the board reports it or the deadline passes."""
        if self.pending_on is None:
            return False

        if on == self.pending_on or self.clock() >= self.pending_on_deadline:
            self.pending_on = None

            return False

        return True

    def apply_board_report(
        self, current_c=None, target_c=None, output_pct=None, on=None
    ):
        """Take what the board reports for this heater; ``None`` fields keep
        their value. The on/off state and target are set without being
        re-published, and a stale report of one the user just changed is
        ignored until the board confirms it or the request times out."""
        if current_c is not None:
            self.current_temp_c = current_c

        if output_pct is not None:
            self.output_pct = output_pct

        if (
            target_c is not None
            and TEMP_TARGET_C_BOUNDS[0] <= target_c <= TEMP_TARGET_C_BOUNDS[1]
            and not self._is_old_target(target_c)
        ):
            self.temp_target_c = target_c

        if on is not None and not self._is_old_on(bool(on)):
            self.resetting = True
            self.enabled = bool(on)
            self.resetting = False

    def forget_board_report(self):
        """Drop the readings and switch off, as the board does with the link."""
        self.resetting = True
        self.enabled = False
        self.resetting = False

        self.pending_on = None
        self.pending_target_c = None

        self.current_temp_c = None
        self.output_pct = None


class PortableDropbotHeaterModel(BaseStatusModel):
    """Qt-free state for the Heater pane: the Main and Aux heaters.
    (PID tuning and auto-tune live in the Advanced Controls pane.)
    Mutated only on the GUI thread."""

    DEFAULT_ICON_PATH = PORTABLE_DROPBOT_IMAGE

    #: Underneath the chip.
    main = Instance(HeaterChannelModel)
    #: On the side of the chip.
    aux = Instance(HeaterChannelModel)
    #: Both heaters.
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
        # The board turns its heaters off with the link; the last state
        # would otherwise keep a card lit and invert the next click.
        if event.new:
            return

        for heater in self.heaters:
            heater.forget_board_report()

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
