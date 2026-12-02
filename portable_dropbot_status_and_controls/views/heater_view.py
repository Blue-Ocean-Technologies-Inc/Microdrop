# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The Heater pane: the Main heater's preset row, the schematic of both
heaters with each one's reading and target field on its shape, and the Aux
heater's preset row under it, where the Aux band sits. Clicking a shape
toggles its heater's ``enabled`` trait, the only on/off control."""

# Enthought library imports.
from traitsui.api import (
    HGroup,
    InstanceEditor,
    Spring,
    UItem,
    VGroup,
    View,
)

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import PresetButtonsEditor

# Local imports.
from .heater_schematic import HeaterSchematicEditor

#: One heater's quick picks; shown for the Main and the Aux model alike. A
#: tap sets that heater's target and sends it at once.
HeaterPresetsView = View(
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
)


def _centred_presets_row(heater_name):
    """The preset row of one heater, centred over the schematic."""
    return HGroup(
        Spring(),
        UItem(
            heater_name,
            style="custom",
            editor=InstanceEditor(view=HeaterPresetsView),
        ),
        Spring(),
    )


HeaterView = View(
    VGroup(
        _centred_presets_row("main"),
        HGroup(
            Spring(),
            UItem(
                "heaters",
                editor=HeaterSchematicEditor(),
                tooltip="Click a shape to start/stop heating Main (top) or Aux "
                "(band); type a target in its field and press Enter; the board "
                "does not report on/off back",
            ),
            Spring(),
        ),
        _centred_presets_row("aux"),
        # Keeps the content hugging the top however tall the pane is.
        Spring(),
        enabled_when="connected",
    ),
    resizable=True,
    scrollable=True,
)
