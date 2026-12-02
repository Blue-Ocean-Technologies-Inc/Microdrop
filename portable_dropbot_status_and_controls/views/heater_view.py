# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Heater pane: a clickable schematic of the two heaters on top, and
below it one mirrored column of controls per heater, Main on the left and
Aux on the right. Clicking a heater's schematic box toggles its ``enabled``
trait, the only on/off control."""

# Enthought library imports.
from traitsui.api import (
    HGroup,
    InstanceEditor,
    Item,
    Spring,
    UItem,
    VGroup,
    View,
)

# Microdrop package imports.
from portable_dropbot_controller.consts import (
    AUX_HEATER_CHANNEL,
    HEATER_CHANNEL_LABELS,
    MAIN_HEATER_CHANNEL,
    TEMP_TARGET_C_BOUNDS,
)

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_CHECK, ICON_REFRESH

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import (
    DoubleSpinBoxEditor,
    IconButtonEditor,
    PresetButtonsEditor,
)

# Local imports.
from .heater_schematic import HeaterSchematicEditor

_target_spin_box = DoubleSpinBoxEditor(
    low=TEMP_TARGET_C_BOUNDS[0],
    high=TEMP_TARGET_C_BOUNDS[1],
    decimals=1,
    step=0.5,
)

#: One heater's controls; shown for the Main and the Aux model alike.
HeaterChannelView = View(
    VGroup(
        HGroup(
            Item("temp_target_c", label="Target (°C)", editor=_target_spin_box),
            UItem(
                "set_target_button",
                editor=IconButtonEditor(glyph=ICON_CHECK, tooltip="Set target"),
            ),
        ),
        # In an HGroup: a bare item among groups gets a wrapper QWidget
        # with Qt's default 9px margins, indenting the row.
        HGroup(
            UItem(
                "temperature_presets",
                editor=PresetButtonsEditor(
                    target="temp_target_c",
                    fire="set_target_button",
                    unit="°C",
                    decimals=1,
                ),
                tooltip="Set this heater's target to this temperature now",
            ),
        ),
        # Reading and refresh share one row.
        HGroup(
            Item("temp_info_display", style="readonly", label="Reading"),
            UItem(
                "read_info_button",
                editor=IconButtonEditor(glyph=ICON_REFRESH, tooltip="Read now"),
            ),
        ),
    ),
)

main_column = VGroup(
    UItem("main", style="custom", editor=InstanceEditor(view=HeaterChannelView)),
    label=HEATER_CHANNEL_LABELS[MAIN_HEATER_CHANNEL],
    show_border=True,
)

aux_column = VGroup(
    UItem("aux", style="custom", editor=InstanceEditor(view=HeaterChannelView)),
    label=HEATER_CHANNEL_LABELS[AUX_HEATER_CHANNEL],
    show_border=True,
)

HeaterView = View(
    VGroup(
        UItem(
            "heaters",
            editor=HeaterSchematicEditor(),
            tooltip="Click to start/stop heating Main (centre) or Aux (right); "
            "the board does not report it back",
        ),
        HGroup(main_column, aux_column),
        # Keeps the content hugging the top however tall the pane is.
        Spring(),
        enabled_when="connected",
    ),
    resizable=True,
    scrollable=True,
)
