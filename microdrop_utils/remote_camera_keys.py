# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The raw Redis keys a joined computer watches the portable's camera through.

Plain keys on the Pi's Redis, like those of ``remote_join_keys``: the Pi
writes the frames, the joined computer pulls them through its forward.

- ``CAMERA_FRAMES_KEY`` is a Redis stream capped at
  ``CAMERA_FRAMES_MAXLEN`` entries, so old frames drop out by construction.
  A frame entry holds ``jpeg`` (the encoded frame), ``seq``, ``w``/``h``
  (its size), ``src_w``/``src_h`` (the camera's) and ``t`` (unix time). A
  status entry holds only ``status``, e.g. ``CAMERA_OFF_STATUS`` while the
  Pi's camera delivers no frames.
- ``CAMERA_VIEWER_KEY`` exists while a joined computer shows the stream
  (JSON: host, viewer, width, fps, quality). It expires
  ``CAMERA_VIEWER_TTL_S`` after its holder's last refresh; the Pi streams
  only while it and the join lease both exist.
"""

# Standard library imports.
import json
import uuid

# Enthought library imports.
from traits.api import Bytes, Float, HasTraits, Int, Str

# Microdrop utils imports.
from microdrop_utils.remote_join_keys import parse_holder_value, this_host_name

#: The stream of frames on the Pi's Redis, and how many entries it keeps.
CAMERA_FRAMES_KEY = "microdrop:remote_join:camera_frames"
CAMERA_FRAMES_MAXLEN = 4

#: Exists while a joined computer shows the stream; how long it outlives
#: the viewer's last refresh, and how often (s) the viewer refreshes it.
CAMERA_VIEWER_KEY = "microdrop:remote_join:camera_viewer"
CAMERA_VIEWER_TTL_S = 6
CAMERA_VIEWER_REFRESH_S = 2

#: The ``status`` of an entry sent while the Pi's camera delivers nothing.
CAMERA_OFF_STATUS = "camera off"

#: Stream presets the viewer chooses from: (width px, fps, JPEG quality).
CAMERA_STREAM_PRESETS = {
    "Low": (480, 5, 60),
    "Default": (640, 10, 70),
    "High": (960, 15, 80),
}
DEFAULT_CAMERA_STREAM_PRESET = "Default"

#: The bounds a viewer's request is clamped to, whatever it asks for.
CAMERA_STREAM_WIDTH_RANGE = (160, 1920)
CAMERA_STREAM_FPS_RANGE = (1, 30)
CAMERA_STREAM_QUALITY_RANGE = (10, 95)

#: The joined computer's camera source of the portable's camera, as its
#: camera panel lists it; the device viewer tells the feed apart by it.
PORTABLE_CAMERA_LABEL_TEMPLATE = "Portable camera ({name})"


def portable_camera_label(name):
    """Return the camera-source label of portable ``name``'s camera."""
    return PORTABLE_CAMERA_LABEL_TEMPLATE.format(name=name)


def _clamped(value, bounds):
    low, high = bounds

    return min(max(int(value), low), high)


class CameraStreamRequest(HasTraits):
    """What a joined computer asks the Pi to stream."""

    #: The viewing computer's host name.
    host = Str()

    #: Tells this viewer's value apart from an earlier one of the same
    #: host, so a viewer only ever deletes its own key.
    viewer = Str()

    #: The frames' width (px); their height keeps the camera's aspect.
    width = Int(CAMERA_STREAM_PRESETS[DEFAULT_CAMERA_STREAM_PRESET][0])

    #: The most frames a second the Pi sends.
    fps = Int(CAMERA_STREAM_PRESETS[DEFAULT_CAMERA_STREAM_PRESET][1])

    #: The JPEG quality (0-100) of each frame.
    quality = Int(CAMERA_STREAM_PRESETS[DEFAULT_CAMERA_STREAM_PRESET][2])

    def settings(self):
        """Return (width, fps, quality): what a change of preset changes."""
        return self.width, self.fps, self.quality

    def describe(self):
        """Return the settings as the logs show them."""
        return f"{self.width} px, {self.fps} fps, JPEG q{self.quality}"

    def to_value(self):
        """Return the request as ``CAMERA_VIEWER_KEY`` holds it."""
        return json.dumps(
            {
                "host": self.host,
                "viewer": self.viewer,
                "width": self.width,
                "fps": self.fps,
                "quality": self.quality,
            }
        )


def request_for_preset(preset, viewer=""):
    """Return this computer's CameraStreamRequest for a named preset; an
    unknown name gets the default preset."""
    default = CAMERA_STREAM_PRESETS[DEFAULT_CAMERA_STREAM_PRESET]
    width, fps, quality = CAMERA_STREAM_PRESETS.get(preset, default)

    return CameraStreamRequest(
        host=this_host_name(),
        viewer=viewer or uuid.uuid4().hex,
        width=width,
        fps=fps,
        quality=quality,
    )


def parse_viewer_value(value):
    """Return the CameraStreamRequest a ``CAMERA_VIEWER_KEY`` value holds,
    clamped to the allowed bounds; None when it is absent or unreadable."""
    fields = parse_holder_value(value)

    if not fields:
        return None

    default = CAMERA_STREAM_PRESETS[DEFAULT_CAMERA_STREAM_PRESET]

    try:
        width = _clamped(fields.get("width", default[0]), CAMERA_STREAM_WIDTH_RANGE)
        fps = _clamped(fields.get("fps", default[1]), CAMERA_STREAM_FPS_RANGE)
        quality = _clamped(
            fields.get("quality", default[2]), CAMERA_STREAM_QUALITY_RANGE
        )

    except (TypeError, ValueError):
        return None

    return CameraStreamRequest(
        host=str(fields.get("host", "")),
        viewer=str(fields.get("viewer", "")),
        width=width,
        fps=fps,
        quality=quality,
    )


class CameraStreamEntry(HasTraits):
    """One entry of ``CAMERA_FRAMES_KEY``: a frame, or a status."""

    #: The JPEG-encoded frame; empty for a status entry.
    jpeg = Bytes()

    #: The Pi's frame counter for this stream.
    seq = Int()

    #: The frame's size, and the camera's it was scaled from (px).
    width = Int()
    height = Int()
    source_width = Int()
    source_height = Int()

    #: When the Pi sent it (unix time, s).
    timestamp = Float()

    #: Why no frame came, e.g. ``CAMERA_OFF_STATUS``; "" for a frame.
    status = Str()


def frame_entry_fields(jpeg, seq, size, source_size, timestamp):
    """Return the fields of a frame entry."""
    return {
        "jpeg": jpeg,
        "seq": seq,
        "w": size[0],
        "h": size[1],
        "src_w": source_size[0],
        "src_h": source_size[1],
        "t": f"{timestamp:.3f}",
    }


def status_entry_fields(status):
    """Return the fields of a status entry."""
    return {"status": status}


def parse_stream_entry(fields):
    """Return the CameraStreamEntry of an entry's fields as Redis returns
    them (bytes or str keys and values); unreadable numbers read 0."""
    text = {}
    jpeg = b""

    for key, value in fields.items():
        name = key.decode(errors="replace") if isinstance(key, bytes) else str(key)

        if name == "jpeg":
            jpeg = value if isinstance(value, bytes) else str(value).encode()

            continue

        text[name] = (
            value.decode(errors="replace") if isinstance(value, bytes) else str(value)
        )

    def number(name, kind):
        try:
            return kind(text.get(name, 0))

        except ValueError:
            return kind(0)

    return CameraStreamEntry(
        jpeg=jpeg,
        seq=number("seq", int),
        width=number("w", int),
        height=number("h", int),
        source_width=number("src_w", int),
        source_height=number("src_h", int),
        timestamp=number("t", float),
        status=text.get("status", ""),
    )
