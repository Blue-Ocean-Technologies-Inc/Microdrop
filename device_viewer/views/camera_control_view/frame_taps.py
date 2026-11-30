# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The camera panel's frame taps (``CAMERA_FRAME_TAPS`` contributions)."""

# Enthought library imports.
from traits.api import Callable, HasTraits, List

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class CameraFrameTaps(HasTraits):
    """Offer the camera panel's preview frames to the contributed taps."""

    #: Returns the taps other plugins contribute; None for none.
    tap_source = Callable()

    #: The taps frames are offered to, as of the last refresh.
    taps = List()

    def refresh(self):
        """Take the taps contributed now (e.g. after a hot plugin load)."""
        taps = self.tap_source() if self.tap_source is not None else []

        self.taps = [tap for tap in taps if tap is not None]

        if self.taps:
            logger.info(f"Camera frame taps: {len(self.taps)}")

    def offer(self, to_image):
        """Hand one frame to every tap that wants one now.

        ``to_image`` makes the frame's QImage: it is called at most once,
        and only when a tap is due, so an idle tap costs one bool read per
        frame. Runs on the GUI thread. A tap that raises is dropped, so a
        broken one cannot fail every preview frame.
        """

        if not self.taps:
            return

        due = [tap for tap in list(self.taps) if self._wants_frame(tap)]

        if not due:
            return

        image = to_image()

        if image.isNull():
            return

        for tap in due:
            try:
                tap.offer(image)

            except Exception:
                self._drop(tap)

    def _wants_frame(self, tap):
        try:
            return bool(tap.wanted)

        except Exception:
            self._drop(tap)

            return False

    def _drop(self, tap):
        logger.error(f"Camera frame tap {tap!r} failed; dropped", exc_info=True)

        if tap in self.taps:
            self.taps.remove(tap)
