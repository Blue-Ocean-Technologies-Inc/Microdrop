# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portable's camera as a device-viewer camera source (client).

``RemoteCameraSourceProvider`` is the joined computer's
``CAMERA_SOURCES`` provider: one dropdown entry, "Portable camera
(<name>)". Opening it gives a ``RemoteCameraFeed``, the Qt face of the
contract (signals the camera panel connects to), over a
``RemoteCameraStreamController`` that runs a ``CameraFrameReader`` and
keeps the model current.
"""

# Enthought library imports.
from pyface.api import GUI
from pyface.qt.QtCore import QObject, Signal
from pyface.qt.QtGui import QImage
from traits.api import Any, Callable, HasTraits, Instance, Str, observe

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import (
    portable_camera_label,
    request_for_preset,
)
from microdrop_utils.remote_join import JoinedRemote, joined_remote

# Local imports.
from ..consts import SOURCE_KEY, STATUS_WAITING
from ..models.remote_camera_stream import RemoteCameraStreamModel
from ..services.frame_reader import CameraFrameReader
from ..views.stream_controls_view import stream_controls_view

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class RemoteCameraStreamController(HasTraits):
    """Run a frame reader for the model's preset; reader -> model."""

    #: The preset asked for and the status shown.
    model = Instance(RemoteCameraStreamModel)

    #: Called on the reader thread with each frame's QImage, with whether
    #: frames arrive, and with why the stream cannot work at all.
    on_frame = Callable()
    on_streaming = Callable()
    on_fatal = Callable()

    #: The running reader; None while stopped.
    reader = Instance(CameraFrameReader)

    #: The portable this computer joined, whose relinks the reader follows.
    joined = Instance(JoinedRemote)

    def start(self):
        """Ask the portable for its camera and pull the frames."""

        if self.reader is not None:
            return

        self.joined = joined_remote()
        self.model.status = STATUS_WAITING
        self.reader = CameraFrameReader(
            request=request_for_preset(self.model.preset),
            on_frame=self.on_frame,
            on_streaming=self.on_streaming,
            on_status=self._status_changed,
            on_fatal=self.on_fatal,
        )

        logger.info(
            f"Portable camera stream started: {self.model.preset} "
            f"({self.reader.request.describe()})"
        )
        self.reader.start()

    def stop(self):
        """Stop pulling; the portable stops streaming at its next poll."""

        if self.reader is None:
            return

        self.reader.stop()
        self.reader = None

        logger.info("Portable camera stream stopped")

    @observe("model:preset")
    def _ask_for_preset(self, event):
        reader = self.reader

        if reader is None:
            return

        reader.request = request_for_preset(event.new, viewer=reader.request.viewer)
        reader.refresh_now()

        logger.info(
            f"Portable camera stream preset: {event.new} ({reader.request.describe()})"
        )

    @observe("joined:link:relinked")
    def _read_anew_after_a_restart(self, event):
        """The portable's Redis was wiped, and its camera stream with it."""
        reader = self.reader

        if event.new and reader is not None:
            reader.read_from_new_entries()

    def _status_changed(self, status):
        # Reader thread: the model, and the view on it, change on the GUI
        # thread.
        GUI.invoke_later(self._show_status, status)

    def _show_status(self, status):
        if self.reader is not None:
            self.model.status = status


class RemoteCameraFeed(QObject):
    """One open "Portable camera" source, as the camera panel's
    CAMERA_SOURCES feed contract wants it. The signals are emitted on the
    reader thread; the panel's receivers are QObject methods, so they run
    queued on the GUI thread."""

    frame = Signal(QImage)
    streaming = Signal(bool)
    started = Signal()
    error = Signal(str)

    def __init__(self, model):
        super().__init__()

        self._started_sent = False
        self._controls_ui = None
        self.controller = RemoteCameraStreamController(
            model=model,
            on_frame=self.frame.emit,
            on_streaming=self._streaming_changed,
            on_fatal=self.error.emit,
        )

    def start(self):
        self._started_sent = False
        self.controller.start()

    def stop(self):
        self.controller.stop()

        if self._controls_ui is not None:
            # The panel removes the row itself; the UI only lets go of the
            # model (its control is deleted later).
            try:
                self._controls_ui.dispose()

            except RuntimeError as exc:
                logger.debug(f"Portable camera controls already deleted: {exc}")

            self._controls_ui = None

    def create_controls(self, parent):
        """Return the preset and status row shown under the camera panel."""
        self._controls_ui = self.controller.model.edit_traits(
            parent=parent, kind="subpanel", view=stream_controls_view
        )

        return self._controls_ui.control

    def _streaming_changed(self, active):
        # The first frame is the source delivering.
        if active and not self._started_sent:
            self._started_sent = True
            self.started.emit()

        self.streaming.emit(active)


class RemoteCameraSourceProvider(HasTraits):
    """The joined computer's CAMERA_SOURCES provider: the portable's
    camera."""

    #: The joined portable's name, in the source's label.
    portable_name = Str()

    #: The stream's preset and status, kept across camera on/off.
    model = Instance(RemoteCameraStreamModel, ())

    #: The feed last opened; stopped when the plugin stops.
    _feed = Any()

    def source_label(self):
        """Return the dropdown entry of the portable's camera."""
        return portable_camera_label(self.portable_name)

    def list_sources(self):
        return [(self.source_label(), SOURCE_KEY)]

    def open(self, key):

        if key != SOURCE_KEY:
            raise ValueError(f"No portable camera source {key!r}")

        self.close()
        self._feed = RemoteCameraFeed(self.model)

        return self._feed

    def close(self):
        """Stop the open feed, if any (plugin stop)."""

        if self._feed is not None:
            self._feed.stop()
            self._feed = None
