# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The copies from the joined portable: one queued file, and the progress
the status-bar icon shows."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import Bool, HasTraits, Instance, Int, Property, Str

# Local imports.
from ..consts import FETCHING_GLYPH, FETCHING_GLYPH_COLOR

#: Bytes in a megabyte, for the tooltip.
BYTES_PER_MB = 1024 * 1024


class FetchJob(HasTraits):
    """One file of the portable's to copy here."""

    #: The file's absolute path on the portable.
    remote_path = Str()

    #: Where its copy goes here.
    local_path = Instance(Path)

    #: What it is (consts.MEDIA_TYPE_*); empty for a file copied only to
    #: go with the next one (a recording's sidecars).
    media_type = Str()

    #: Whether this computer's user asked for it, so its card pops up.
    pop_up = Bool()

    #: Copied if there, best effort: missing is no failure to report.
    optional = Bool()

    def describe(self):
        """Return the file's name, for log lines and the tooltip."""
        return self.local_path.name


class FetchStatus(HasTraits):
    """The copies under way, as the status-bar icon shows them."""

    #: The joined portable's name.
    portable_name = Str()

    #: Files waiting or being copied.
    queued = Int()

    #: Files copied, already here, or failed since the queue last emptied.
    done = Int()
    failed = Int()

    #: The file being copied, and the bytes of it received so far.
    current_name = Str()
    received_bytes = Int()

    #: Shown while any copy is waiting or under way.
    visible = Property(Bool, observe="queued")

    #: The status-bar glyph and its colour.
    glyph = Str(FETCHING_GLYPH)
    glyph_color = Str(FETCHING_GLYPH_COLOR)

    #: Count and progress, on hover.
    tooltip = Property(
        Str,
        observe=[
            "portable_name",
            "queued",
            "done",
            "failed",
            "current_name",
            "received_bytes",
        ],
    )

    def _get_visible(self):
        return self.queued > 0

    def _get_tooltip(self):
        lines = [
            f"Copying captures from {self.portable_name}: "
            f"{self.queued} file(s) left, {self.done} done"
        ]

        if self.failed:
            lines.append(f"{self.failed} failed (see the notifications)")

        if self.current_name:
            received_mb = self.received_bytes / BYTES_PER_MB
            lines.append(f"{self.current_name}: {received_mb:.1f} MB received")

        return "\n".join(lines)

    def job_queued(self):
        self.queued += 1

    def job_started(self, job):
        self.current_name = job.describe()
        self.received_bytes = 0

    def job_progress(self, received_bytes):
        self.received_bytes = received_bytes

    def job_finished(self, ok):
        """Count a finished job; an emptied queue starts the counts over."""

        if ok:
            self.done += 1

        else:
            self.failed += 1

        self.current_name = ""
        self.received_bytes = 0
        self.queued = max(self.queued - 1, 0)

        if not self.queued:
            self.done = 0
            self.failed = 0
