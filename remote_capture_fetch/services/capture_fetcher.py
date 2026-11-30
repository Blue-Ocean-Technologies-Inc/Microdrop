# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Copy the joined portable's files here, one at a time, on a thread of
their own: the join's one ssh link is better used by one copy at a time,
and the queue keeps a recording's sidecars ahead of the recording."""

# Standard library imports.
import queue
import threading
import time

# Enthought library imports.
from pyface.api import GUI
from traits.api import Callable, Float, HasTraits, Instance, Set, Str

# Microdrop utils imports.
from microdrop_utils.remote_join import IRemoteFileTransfer, RemoteFileTransferError

# Local imports.
from ..consts import PROGRESS_INTERVAL_S
from .mirror_paths import needs_fetch

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class CaptureFetcher(HasTraits):
    """Copies queued FetchJobs from the joined portable."""

    #: Copies the files over the join.
    transfer = Instance(IRemoteFileTransfer)

    #: The joined portable's name, for log lines.
    portable_name = Str()

    #: Called on the GUI thread: ``on_queued()`` for each job taken,
    #: ``on_started(job)``, ``on_progress(received_bytes)`` (at most every
    #: PROGRESS_INTERVAL_S) and ``on_finished(job, ok)``.
    on_queued = Callable()
    on_started = Callable()
    on_progress = Callable()
    on_finished = Callable()

    #: The jobs waiting; None ends the thread.
    _jobs = Instance(queue.Queue, ())

    #: Remote paths queued or being copied, so one announced twice is
    #: copied once.
    _pending = Set(Str)
    _pending_lock = Instance(threading.Lock, ())

    #: The copying thread while started.
    _thread = Instance(threading.Thread)

    #: ``time.monotonic()`` of the last progress handed to the GUI.
    _last_progress_at = Float()

    def start(self):
        self._thread = threading.Thread(
            target=self._run, name="remote-capture-fetch", daemon=True
        )
        self._thread.start()

    def stop(self, timeout):
        """End the thread after the copy under way; wait ``timeout`` s."""
        self._jobs.put(None)

        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None

    def enqueue(self, job):
        """Queue ``job``, unless its file is already queued; any thread."""

        with self._pending_lock:
            if job.remote_path in self._pending:
                logger.info(
                    f"Remote capture fetch: skip {job.remote_path}, already queued"
                )

                return

            self._pending.add(job.remote_path)

        self._jobs.put(job)
        GUI.invoke_later(self.on_queued)

    def _run(self):

        while (job := self._jobs.get()) is not None:
            GUI.invoke_later(self.on_started, job)
            ok = self._fetch(job)

            with self._pending_lock:
                self._pending.discard(job.remote_path)

            GUI.invoke_later(self.on_finished, job, ok)

    def _fetch(self, job):
        """Copy ``job``'s file here unless it already is; return whether it
        now is (a missing optional file counts as done)."""
        name = job.describe()

        try:
            sha256 = self.transfer.remote_sha256(job.remote_path)

            if not needs_fetch(job.local_path, sha256):
                logger.info(
                    f"Remote capture fetch: skip {name}, already here as "
                    f"{job.local_path}"
                )

                return True

            logger.info(
                f"Remote capture fetch: start {job.remote_path} from "
                f"{self.portable_name} to {job.local_path}"
            )

            self._last_progress_at = 0.0
            self.transfer.fetch(
                job.remote_path,
                sha256,
                local_path=job.local_path,
                on_progress=self._report_progress,
            )

        except (RemoteFileTransferError, OSError) as exc:
            return self._failed(job, exc)

        logger.info(f"Remote capture fetch: done {name} ({job.local_path})")

        return True

    @staticmethod
    def _failed(job, exc):
        """Log a failed copy; the error record is the user's notice (the
        notifications list it). An optional file is most likely just not
        there."""

        if job.optional:
            logger.info(f"Remote capture fetch: {job.describe()} not copied: {exc}")

            return True

        logger.error(f"Remote capture fetch failed for {job.describe()}: {exc}")

        return False

    def _report_progress(self, received_bytes):
        now = time.monotonic()

        if now - self._last_progress_at < PROGRESS_INTERVAL_S:
            return

        self._last_progress_at = now
        GUI.invoke_later(self.on_progress, received_bytes)
