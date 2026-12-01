# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free state of the portable camera stream on a joined computer."""

# Enthought library imports.
from traits.api import Enum, HasTraits, Str

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import (
    CAMERA_STREAM_PRESETS,
    DEFAULT_CAMERA_STREAM_PRESET,
)

# Local imports.
from ..consts import STATUS_WAITING


class RemoteCameraStreamModel(HasTraits):
    """What the joined computer asks of the portable's camera, and what it
    gets."""

    #: The stream preset asked of the portable (a CAMERA_STREAM_PRESETS
    #: name); kept across camera on/off within a session.
    preset = Enum(DEFAULT_CAMERA_STREAM_PRESET, list(CAMERA_STREAM_PRESETS))

    #: The stream's status line.
    status = Str(STATUS_WAITING)
