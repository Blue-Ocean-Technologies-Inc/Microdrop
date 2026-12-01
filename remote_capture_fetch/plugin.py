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
from traitsui.api import UI

# Microdrop package imports.
from device_viewer.consts import DEVICE_VIEWER_RECORDING_ACTIVE_KEY
from message_router.consts import ACTOR_TOPIC_ROUTES
from microdrop_application.helpers import get_microdrop_redis_globals_manager
from microdrop_status_bar.consts import STATUS_BAR_ICONS

# Microdrop utils imports.
from microdrop_utils.file_sync_helpers import remote_experiments_dir, sanitize_host
from microdrop_utils.remote_join import joined_remote

# Local imports.
from .consts import (
    ACTOR_TOPIC_DICT,
    FETCHER_STOP_TIMEOUT_S,
    PKG,
    PKG_name,
    remote_capture_state,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()


class RemoteCaptureFetchPlugin(Plugin):
    """Copy a joined portable's captures, recordings and self-test results
    to this computer as the portable announces them.

    Only a frontend joined to a portable's running MicroDrop has a role: it
    listens for the portable's announcements, copies each file over the
    join's file transfer into the folder Sync Remote Experiments copies the
    portable's experiments into (see services.mirror_paths), shows a
    status-bar icon while copies run, and announces each finished capture
    or recording as a local one is. Any other frontend routes nothing and
    does nothing.
    """

    #: The plugin unique identifier.
    id = PKG + ".plugin"

    #: The plugin name (suitable for displaying to the user).
    name = f"{PKG_name} Plugin"

    #: The portable's announcements, routed only to a joined computer.
    actor_topic_routing = List(contributes_to=ACTOR_TOPIC_ROUTES)

    #: The copying icon while the plugin runs (joined only).
    status_bar_icons = List(contributes_to=STATUS_BAR_ICONS)

    #: Queues the announced files and announces the copies.
    controller = Instance(
        "remote_capture_fetch.controllers.remote_capture_controller."
        "RemoteCaptureController"
    )

    #: Copies the queued files; None when the join gave no file transfer.
    fetcher = Instance("remote_capture_fetch.services.capture_fetcher.CaptureFetcher")

    #: The contributed status-bar widget and its TraitsUI UI.
    _icon = Instance("pyface.qt.QtWidgets.QWidget")
    _icon_ui = Instance(UI)

    def _actor_topic_routing_default(self):
        return [] if joined_remote() is None else [ACTOR_TOPIC_DICT]

    def start(self):
        """On a joined computer, listen, copy and show the icon."""
        joined = joined_remote()

        if joined is None:
            logger.info("Remote capture fetch: not joined, nothing to copy")

            return

        from .controllers.remote_capture_controller import RemoteCaptureController
        from .models.fetch_status import FetchStatus
        from .services.capture_fetcher import CaptureFetcher
        from .views.fetch_status_icon_view import build_status_bar_icon

        status = FetchStatus(portable_name=joined.name)
        self.controller = RemoteCaptureController(
            status=status,
            state=remote_capture_state,
            mirror_root=remote_experiments_dir(sanitize_host(joined.host)),
        )

        if joined.file_transfer is None:
            logger.warning(
                f"Remote capture fetch: the join to {joined.name} gave no file "
                "transfer; its captures stay there"
            )

        else:
            self.fetcher = CaptureFetcher(
                transfer=joined.file_transfer,
                portable_name=joined.name,
                on_queued=status.job_queued,
                on_finished=self.controller.job_finished,
            )
            self.fetcher.start()
            self.controller.enqueue = self.fetcher.enqueue

        self.controller.set_portable_recording(
            bool(app_globals.get(DEVICE_VIEWER_RECORDING_ACTIVE_KEY, False))
        )

        self._icon, self._icon_ui = build_status_bar_icon(status)
        self.status_bar_icons.append(self._icon)

        logger.info(
            f"Remote capture fetch: copying {joined.name}'s captures into "
            f"{self.controller.mirror_root} as they are announced"
        )

    def stop(self):
        """Stop listening and copying, and withdraw the icon (hot unload or
        app exit)."""

        if self.controller is not None:
            self.controller.teardown()
            self.controller = None

        if self.fetcher is not None:
            self.fetcher.stop(FETCHER_STOP_TIMEOUT_S)
            self.fetcher = None

        if self._icon_ui is not None:
            self.status_bar_icons.remove(self._icon)

            # At app exit the window may already have deleted the widget.
            try:
                self._icon_ui.dispose()

            except RuntimeError as e:
                logger.debug(f"Remote capture fetch icon already deleted: {e}")

            self._icon = None
            self._icon_ui = None
