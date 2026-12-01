# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Turn the "Allow new computers to connect" switch into helper calls, and
the helper's answers into the model."""

# Enthought library imports.
from traits.api import HasTraits, Instance, observe

# Local imports.
from ..consts import SSH_ENROLLMENT_OFF, SSH_ENROLLMENT_ON
from ..models.new_computer_enrollment import NewComputerEnrollment
from ..services.ssh_enrollment_service import SshEnrollmentService

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class NewComputersController(HasTraits):
    """Service answers -> model; the model's switch -> service requests."""

    #: The state the details view shows.
    model = Instance(NewComputerEnrollment)

    #: Runs the helper off the GUI thread.
    service = Instance(SshEnrollmentService)

    def _service_default(self):
        return SshEnrollmentService(
            on_status=self.apply_status, on_tick=self.apply_tick
        )

    def start(self):
        """Read the helper's state, and keep it current."""
        self.service.start()

    def stop(self):
        """Stop the service; an open window closes on its own timer."""
        self.service.stop()

    def refresh(self):
        """Read the helper's state at once (the details just opened)."""
        self.service.request_refresh()

    def apply_status(self, status):
        """Take an answer of the helper into the model (GUI thread). One
        asked for before the last change may undo the switch: dropped."""

        if status.generation != self.service.generation:
            return

        self.model.apply_status(status)

    def apply_tick(self, now):
        """Advance the countdown to the monotonic time ``now``."""
        self.model.now = now

    @observe("model:allowed")
    def _turn_sign_in_on_or_off(self, event):
        model = self.model

        # The switch following the helper's answer.
        if event.new == model.enabled:
            return

        action = SSH_ENROLLMENT_ON if event.new else SSH_ENROLLMENT_OFF
        logger.info(f"Allow new computers to connect switched {action}")

        model.busy = True
        model.error = ""
        self.service.request_change(action)

    # --- State-change logs ---------------------------------------------------

    @observe("model:enabled")
    def _log_enabled(self, event):
        model = self.model

        if not model.enabled:
            logger.info("New computers can no longer sign in with a password")

            return

        left = (
            "no time limit"
            if model.remaining_s is None
            else f"{model.remaining_s} s left"
        )
        logger.info(
            f"New computers can sign in with a password ({left}); host keys "
            f"{', '.join(model.host_keys)}; address {model.address_text}"
        )

    @observe("model:error")
    def _log_error(self, event):
        if event.new:
            logger.info(f"Allow new computers to connect: {event.new}")

    @observe("model:available")
    def _log_available(self, event):
        state = "available" if event.new else "unavailable"
        logger.info(f"Allow new computers to connect is {state}")
