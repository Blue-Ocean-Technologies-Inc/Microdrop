# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The channel areas map holds real channels only: it goes to app_globals as
JSON, where an electrode without a channel would become the key "null"."""

# Standard library imports.
from pathlib import Path

# Third-party imports.
import pytest

# Microdrop package imports.
import device_viewer
from device_viewer.consts import CHANNEL_AREAS_KEY
from device_viewer.models import electrodes as electrodes_module
from device_viewer.models.electrodes import Electrodes

DEVICE_SVG = (
    Path(device_viewer.__file__).parent / "resources" / "devices" / "2x3device.svg"
)


@pytest.fixture
def electrodes():
    model = Electrodes()
    model.set_electrodes_from_svg_file(DEVICE_SVG)

    return model


def test_electrode_without_a_channel_is_left_out(electrodes):
    electrode = next(iter(electrodes))
    channel = electrode.channel
    area_before = electrodes.channel_electrode_areas_scaled_map[channel]

    electrode.channel = None

    areas = electrodes.channel_electrode_areas_scaled_map
    own_area = electrodes.svg_model.electrode_areas_scaled[electrode.id]

    assert None not in areas
    assert areas
    assert areas.get(channel, 0.0) == pytest.approx(area_before - own_area)


def test_device_without_channels_clears_the_stored_areas(electrodes):
    assert electrodes_module.app_globals[CHANNEL_AREAS_KEY]

    for electrode in electrodes:
        electrode.channel = None

    assert electrodes_module.app_globals[CHANNEL_AREAS_KEY] == {}
