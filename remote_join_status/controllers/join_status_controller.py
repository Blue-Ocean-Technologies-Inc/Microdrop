# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keep the remote-join model current and turn its toggle into lock actions.

On a joined computer it also shows the link to the portable going and
coming back, and once it is back asks every mirror here for the portable's
state again.
"""

# Standard library imports.
import time

# Enthought library imports.
from traits.api import Callable, HasTraits, Instance, observe

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import information
from portable_dropbot_controller.consts import start_device_monitoring_publisher

# Microdrop utils imports.
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE
from microdrop_utils.remote_join import LINK_LOST

# Local imports.
from ..consts import (
    LINK_LOST_NOTICE_MS,
    ROLE_HOST,
    remote_join_resync_request_publisher,
)
from ..models.remote_join_status import RemoteJoinStatus
from ..services.join_status_poller import JoinStatusPoller

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class JoinStatusController(HasTraits):
    """Poller snapshots -> model; the model's lock toggle -> poller actions."""

    #: The state the views show.
    model = Instance(RemoteJoinStatus)

    #: Reads the keys and runs the lock actions off the GUI thread.
    poller = Instance(JoinStatusPoller)

    #: Returns the current unix time (s); injectable for tests.
    clock = Callable(time.time)

    def _poller_default(self):
        return JoinStatusPoller(role=self.model.role, on_snapshot=self.apply_snapshot)

    def start(self):
        """Start polling."""
        self.poller.start()

    def stop(self):
        """Stop polling; an input lock this computer holds is released."""
        self.poller.stop()

    def apply_snapshot(self, snapshot):
        """Take a poll into the model (GUI thread). The keys of a poll that
        started before the last action requested are dropped: they may undo
        what the action did."""
        keys_current = snapshot.generation == self.poller.generation

        self.model.apply_snapshot(snapshot, self.clock(), keys_current=keys_current)

    def override_lock(self):
        """Unlock this portable's inputs, whoever locked them (host)."""
        self.model.lock.clear()
        self.poller.request_override()

    # --- Link to the portable (client) ---------------------------------------

    @observe("model:joined:link:[state, detail, taken]", dispatch="ui")
    def _mirror_link(self, event):
        """Copy the supervisor's link state for the views, on the GUI
        thread. A takeover is copied before the state it brings, so the
        state's notice knows of it."""
        link = self.model.joined.link

        self.model.link_taken = link.taken
        self.model.trait_set(link_state=link.state, link_detail=link.detail)

    @observe("model:link_state")
    def _tell_link_lost(self, event):
        """Say once, without blocking, that the portable went away; the icon
        keeps saying so. A takeover is told by the join itself."""
        model = self.model

        if event.new != LINK_LOST or model.link_taken:
            return

        name = model.joined.name

        information(
            None,
            f"{name} has not answered for a while. This window keeps retrying "
            "and catches up once it is back.",
            title="Portable unreachable",
            cancel=False,
            timeout=LINK_LOST_NOTICE_MS,
        )

    @observe("model:joined:link:resubscribed")
    def _request_resync(self, event):
        """Ask the mirrors here, and the portable's status, for its state
        again: what changed during the outage never reached this computer.
        Runs on the join supervisor's thread."""
        logger.info(f"Asking {self.model.joined.name} for its state again")

        remote_join_resync_request_publisher.publish({"origin": SESSION_LISTENER_QUEUE})
        start_device_monitoring_publisher.publish({})

    # --- Input lock ----------------------------------------------------------

    @observe("model:lock_inputs")
    def _lock_or_unlock_inputs(self, event):
        state = "on" if event.new else "off"
        reason = f" ({self.model.lock_notice})" if self.model.lock_notice else ""

        logger.info(f"Remote join input lock toggled {state}{reason}")

        if event.new:
            self.model.lock_notice = ""
            self.poller.request_lock()

        else:
            self.poller.request_unlock()

    # --- State-change logs ---------------------------------------------------

    @observe("model:visible")
    def _log_icon_shown(self, event):
        model = self.model

        if model.role != ROLE_HOST:
            return

        if model.visible:
            logger.info(f"Remote join icon shown: mirrored by {model.lease.host}")

        else:
            logger.info("Remote join icon hidden: not joined")

    @observe("model:lease:host")
    def _log_lease_holder(self, event):
        if event.old and event.new:
            logger.info(f"Remote join lease moved from {event.old} to {event.new}")

    @observe("model:inputs_locked")
    def _log_inputs_locked(self, event):
        model = self.model

        if model.inputs_locked:
            logger.info(f"Remote join input lock set by {model.lock.host}")

        else:
            logger.info("Remote join input lock cleared")

    @observe("model:lock_notice")
    def _log_lock_notice(self, event):
        if event.new:
            logger.info(f"Remote join input lock lost: {event.new}")
