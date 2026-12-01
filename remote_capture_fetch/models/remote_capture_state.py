# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The joined portable's captures as the camera panel here needs them."""

# Enthought library imports.
from traits.api import Bool, Dict, Event, HasTraits


class RemoteCaptureState(HasTraits):
    """What a computer joined to a portable knows of the portable's camera.

    A singleton in ``remote_capture_fetch.consts``, as
    ``media_capture_event_model`` is in device_viewer's: the plugin sets
    it, the camera panel follows it. Changed on the GUI thread only.
    """

    #: The portable's camera is recording, as its recording state says.
    portable_recording = Bool()

    #: Fired with whether the portable's camera is on, on each of its camera
    #: states — repeats included, so a camera panel here that missed one
    #: still follows the next.
    portable_camera_active = Event(Bool)

    #: This computer's record button started the portable's recording, so
    #: the recording's card pops up here like a local one.
    recording_requested = Bool()

    #: Fired with ``{"path", "type", "pop_up"}`` once a capture or
    #: recording of the portable's is complete here: its local path, its
    #: media type, and whether this computer's user asked for it.
    capture_fetched = Event(Dict)
