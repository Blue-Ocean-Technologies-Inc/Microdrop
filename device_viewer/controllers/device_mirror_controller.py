# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Mirror the loaded device between frontends sharing one Redis — a laptop
joined to a portable DropBot and the Pi's own GUI.

A device the user loads is sent as DEVICE_VIEWER_DEVICE_MIRROR; a viewer
receiving one loads the same device without sending it back, unless it
already shows that content. The payload's path is on the machine whose
Redis this is, so only a joined laptop moves files, through the join's
IRemoteFileTransfer (``microdrop_utils.remote_join``): it copies its file
into the Pi's device folder before sending, and the Pi's file down before
loading it. Copies run on a thread of their own; a failure is logged and
shown to the user. Nothing is hashed or sent while no other frontend can be
mirroring this one (``microdrop_utils.mirror_peer``), except in answer to a
request.
"""

# Standard library imports.
import threading
from pathlib import Path

# Third-party imports.
from pydantic import ValidationError
from redis.exceptions import RedisError

# Enthought library imports.
from pyface.api import GUI
from traits.api import Callable, HasTraits, Instance, Str

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import error
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop utils imports.
from microdrop_utils.file_handler import file_sha256
from microdrop_utils.mirror_peer import MirrorPeerCheck
from microdrop_utils.remote_join import (
    RemoteFileTransferError,
    is_joined_remote,
    joined_file_transfer,
)

# Local imports.
from ..consts import (
    DEVICE_REPO_DIR_KEY,
    DeviceMirrorMessage,
    DeviceMirrorRequestMessage,
    device_mirror_publisher,
    device_mirror_request_publisher,
)
from ..interfaces.i_main_model import IDeviceViewMainModel
from ..services.svg_persistence_service import SvgPersistenceService

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()


class DeviceMirrorController(HasTraits):
    """Send this viewer's device loads to the other viewers and load theirs."""

    #: Device view model; its uuid marks this viewer's messages.
    model = Instance(IDeviceViewMainModel)

    #: Knows which device file this viewer has loaded.
    svg_persistence = Instance(SvgPersistenceService)

    #: Whether another frontend can be mirroring this viewer; the layout
    #: mirror asks it too.
    peer_check = Instance(MirrorPeerCheck, ())

    #: Loads a received device's local path into this viewer without
    #: sending it back; called on the GUI thread.
    apply_device = Callable()

    #: SHA-256 of the device this viewer shows, as loaded here or last
    #: exchanged through this mirror; "" with none. A save on either side
    #: leaves it, so two viewers that agreed on a device keep agreeing.
    device_sha256 = Str()

    def remember_loaded_device(self, svg_file):
        """Take ``svg_file``'s content as this viewer's device; ``None``
        (a failed load) leaves none."""

        if svg_file is None:
            self.device_sha256 = ""

            return

        try:
            self.device_sha256 = file_sha256(svg_file)

        except OSError as exc:
            logger.warning(f"Device mirror: cannot hash {svg_file}: {exc}")
            self.device_sha256 = ""

    # ---------------------------------------------------------- sending

    def publish_device(self, svg_file=None, sha256="", force=False):
        """Send the device in ``svg_file`` (default: the loaded one), whose
        content hashes to ``sha256`` ("" not known yet), to the other
        viewers; a joined laptop first copies it to the Pi. Without
        ``force``, only while another frontend can be mirroring this one."""
        svg_file = str(svg_file or self.svg_persistence.loaded_path)

        if not svg_file:
            return

        if not (force or self.peer_check.peer_present()):
            logger.debug(f"Device mirror not sent: {svg_file}, nobody mirrors")

            return

        transfer = joined_file_transfer()

        if transfer is not None:
            threading.Thread(
                target=self._push_and_publish,
                args=(transfer, svg_file, sha256),
                daemon=True,
            ).start()

            return

        try:
            sha256 = sha256 or file_sha256(svg_file)

        except OSError as exc:
            logger.error(f"Device mirror not sent: cannot read {svg_file}: {exc}")

            return

        self._publish(svg_file, sha256)

    def _push_and_publish(self, transfer, svg_file, sha256):
        """Copy ``svg_file`` into the Pi's device folder, then send the copy."""

        try:
            sha256 = sha256 or file_sha256(svg_file)
            remote_dir = app_globals.get(DEVICE_REPO_DIR_KEY)

            if not remote_dir:
                raise RemoteFileTransferError(
                    "the portable has not said where it keeps device files yet."
                )

            remote_path = transfer.push(svg_file, sha256, remote_dir)

        except (OSError, RedisError, RemoteFileTransferError) as exc:
            self._report_failure(
                f"Could not send {Path(svg_file).name} to the joined portable: {exc}"
            )

            return

        self._publish(remote_path, sha256)

    def _publish(self, path, sha256):
        file_name = Path(path).name

        # The receivers load this content: it is the device agreed on now.
        self.device_sha256 = sha256

        logger.info(
            f"Device mirror sent: {file_name} ({sha256[:8]}) at {path}, "
            f"origin {self.model.uuid}"
        )
        device_mirror_publisher.publish(
            {
                "origin": str(self.model.uuid),
                "file_name": file_name,
                "sha256": sha256,
                "path": str(path),
            }
        )

    def request_device(self):
        """Ask the other viewers for their device when this process joined
        a portable's MicroDrop, so the laptop opens the Pi's device."""

        if not is_joined_remote():
            return

        logger.info(f"Device mirror request sent: origin {self.model.uuid}")
        device_mirror_request_publisher.publish({"origin": str(self.model.uuid)})

    # -------------------------------------------------------- receiving

    def receive_device(self, message):
        """Load another viewer's device here, copying it down first on a
        joined laptop. Called on the Dramatiq worker thread."""

        try:
            mirror = DeviceMirrorMessage.model_validate_json(message)

        except ValidationError as exc:
            logger.warning(f"Device mirror refused: unsafe or malformed: {exc}")

            return

        if mirror.origin == str(self.model.uuid):
            logger.debug(f"Device mirror: own message for {mirror.file_name} ignored")

            return

        logger.info(
            f"Device mirror received: {mirror.file_name} ({mirror.sha256[:8]}) at "
            f"{mirror.path}, origin {mirror.origin}"
        )

        if self._already_loaded(mirror):
            return

        transfer = joined_file_transfer()

        if transfer is not None:
            threading.Thread(
                target=self._fetch_and_apply, args=(transfer, mirror), daemon=True
            ).start()

            return

        if not Path(mirror.path).is_file():
            logger.warning(
                f"Device mirror: {mirror.path} is not on this computer; not loaded"
            )

            return

        GUI.invoke_later(self._apply, mirror, mirror.path)

    def _fetch_and_apply(self, transfer, mirror):
        """Copy the Pi's device down, then load the local copy."""

        try:
            local_path = transfer.fetch(mirror.path, mirror.sha256)

        except RemoteFileTransferError as exc:
            self._report_failure(
                f"Could not copy {mirror.file_name} from the joined portable: {exc}"
            )

            return

        GUI.invoke_later(self._apply, mirror, str(local_path))

    def _apply(self, mirror, local_path):
        """Load ``local_path`` for ``mirror`` on the GUI thread, unless an
        earlier message already loaded that content: messages queue up
        behind a load, so the check made on receipt can be stale."""

        if self._already_loaded(mirror):
            return

        logger.info(
            f"Device mirror applied: loading {local_path} for {mirror.file_name} "
            f"({mirror.sha256[:8]}), not sent back"
        )
        self.apply_device(local_path)

    def answer_request(self, message):
        """Send this viewer's device to the viewer that asked for it."""
        request = DeviceMirrorRequestMessage.model_validate_json(message)

        if request.origin == str(self.model.uuid):
            return

        logger.info(f"Device mirror request answered: asked by {request.origin}")
        self.peer_check.note_peer()
        GUI.invoke_later(self.publish_device, None, "", True)

    # ---------------------------------------------------------- helpers

    def _already_loaded(self, mirror):
        """Return True, logging the skip, when this viewer already shows
        ``mirror``'s content."""

        if mirror.sha256 != self._loaded_sha256():
            return False

        self.device_sha256 = mirror.sha256

        logger.info(
            f"Device mirror skipped: {mirror.file_name} ({mirror.sha256[:8]}) is "
            "already loaded here"
        )

        return True

    def _loaded_sha256(self):
        """Return the SHA-256 of the loaded device file, "" when none."""
        loaded_path = self.svg_persistence.loaded_path

        if not loaded_path:
            return ""

        try:
            return file_sha256(loaded_path)

        except OSError:
            # Moved or deleted since it was loaded: whatever arrives differs.
            return ""

    def _report_failure(self, message):
        logger.error(f"Device mirror failed: {message}")
        GUI.invoke_later(error, None, message, title="Device Not Mirrored")
