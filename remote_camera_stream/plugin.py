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
from envisage.api import Plugin
from traits.api import Instance, List

# Microdrop package imports.
from device_viewer.consts import CAMERA_FRAME_TAPS, CAMERA_SOURCES

# Microdrop utils imports.
from microdrop_utils.remote_join import joined_remote
from microdrop_utils.system_config import is_rpi

# Local imports.
from .consts import PKG, PKG_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class RemoteCameraStreamPlugin(Plugin):
    """Show a portable DropBot's camera on the computer joined to it.

    The role is decided as remote_join_status decides it. On a frontend
    joined to a portable's running MicroDrop (the client) the plugin
    contributes a "Portable camera (<name>)" device-viewer camera source,
    which pulls the portable's frames over the join. On any other frontend
    (the host) it contributes a device-viewer frame tap that streams the
    camera panel's frames, but only while a joined computer watches; only
    a portable (a Raspberry Pi) can be joined, so on any other host the
    publisher does not run and no thread polls Redis. See
    microdrop_utils.remote_camera_keys for the keys between them.
    """

    #: The plugin unique identifier.
    id = PKG + ".plugin"

    #: The plugin name (suitable for displaying to the user).
    name = f"{PKG_name} Plugin"

    #: The portable's camera as a camera source (client only).
    camera_sources = List(contributes_to=CAMERA_SOURCES)

    #: The frame publisher as a camera frame tap (host only).
    camera_frame_taps = List(contributes_to=CAMERA_FRAME_TAPS)

    #: Streams the camera panel's frames while watched (host). The Qt
    #: modules behind both roles load in start(), not at plugin import.
    publisher = Instance(
        "remote_camera_stream.services.frame_publisher.CameraFramePublisher"
    )

    #: The "Portable camera" source (client).
    provider = Instance(
        "remote_camera_stream.controllers.remote_camera_source."
        "RemoteCameraSourceProvider"
    )

    def _camera_sources_default(self):
        return [] if joined_remote() is None else [self._get_provider]

    def _camera_frame_taps_default(self):
        return [self._get_publisher] if joined_remote() is None else []

    def start(self):
        """Decide the role; a portable host starts watching for a viewer."""
        joined = joined_remote()

        if joined is None and not is_rpi():
            logger.debug(
                "Remote camera stream: not a portable, nothing to stream; idle"
            )

            return

        if joined is None:
            from .services.frame_publisher import CameraFramePublisher

            self.publisher = CameraFramePublisher()
            self.publisher.start()

            logger.info(
                "Remote camera stream: host role, streams the camera panel "
                "while a joined computer watches"
            )

            return

        from .controllers.remote_camera_source import RemoteCameraSourceProvider

        self.provider = RemoteCameraSourceProvider(portable_name=joined.name)

        logger.info(
            f"Remote camera stream: client role, camera source "
            f"'{self.provider.source_label()}'"
        )

    def stop(self):
        """Stop streaming or pulling (hot unload or app exit)."""

        if self.publisher is not None:
            self.publisher.stop()
            self.publisher = None

        if self.provider is not None:
            self.provider.close()
            self.provider = None

    # The contributions are factories called whenever the camera panel
    # enumerates; None before start and after stop, which the panel skips.
    def _get_provider(self):
        return self.provider

    def _get_publisher(self):
        return self.publisher
