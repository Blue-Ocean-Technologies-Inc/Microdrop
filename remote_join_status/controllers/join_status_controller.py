# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keep the remote-join model current and turn its toggle into lock actions."""

# Standard library imports.
import time

# Enthought library imports.
from traits.api import Callable, HasTraits, Instance, observe

# Local imports.
from ..consts import ROLE_HOST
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
