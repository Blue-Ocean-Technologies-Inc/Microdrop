# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portable camera's settings row under the camera panel.

Standalone: ``RemoteCameraStreamModel().configure_traits(
view=stream_controls_view)``.
"""

# Enthought library imports.
from traitsui.api import EnumEditor, HGroup, Item, View

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import CAMERA_STREAM_PRESETS

#: The presets in their own order (EnumEditor sorts by the "n:" prefix).
_PRESET_LABELS = {
    name: f"{index}:{name}" for index, name in enumerate(CAMERA_STREAM_PRESETS, 1)
}

stream_controls_view = View(
    HGroup(
        Item(
            "preset",
            label="Stream",
            editor=EnumEditor(values=_PRESET_LABELS),
            tooltip="Picture size, frame rate and quality the portable sends",
        ),
        Item("status", style="readonly", show_label=False, springy=True),
    ),
)
