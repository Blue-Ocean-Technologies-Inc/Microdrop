# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Copy the joined portable's files here, on a thread of their own.

Files announced close together are pulled as one batch, one rsync run per
pair of folders: after each file the fetcher waits FETCH_BATCH_DEBOUNCE_S
for more, but pulls a batch FETCH_BATCH_MAX_AGE_S after its first file at
the latest, or once it holds FETCH_BATCH_MAX_FILES, so steady captures
still flow. A file a run left out (not on the portable, so far) goes into
the next batch, until FETCH_PULL_ATTEMPTS runs have missed it. Stopping
ends the rsync under way.
"""

# Standard library imports.
import queue
import threading
import time

# Enthought library imports.
from pyface.api import GUI
from traits.api import Callable, HasTraits, Instance, Set, Str

# Microdrop utils imports.
from microdrop_utils.remote_join import IRemoteFileTransfer, RemoteFileTransferError

# Local imports.
from ..consts import (
    FETCH_BATCH_DEBOUNCE_S,
    FETCH_BATCH_MAX_AGE_S,
    FETCH_BATCH_MAX_FILES,
    FETCH_PULL_ATTEMPTS,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class CaptureFetcher(HasTraits):
    """Copies queued FetchJobs from the joined portable."""

    #: Copies the files over the join.
    transfer = Instance(IRemoteFileTransfer)

    #: The joined portable's name, for log lines.
    portable_name = Str()

    #: Called on the GUI thread: ``on_queued()`` for each job taken and
    #: ``on_finished(job, ok)`` once it is done.
    on_queued = Callable()
    on_finished = Callable()

    #: The jobs waiting; None ends the thread.
    _jobs = Instance(queue.Queue, ())

    #: Remote paths queued or being copied, so one announced twice is
    #: copied once.
    _pending = Set(Str)
    _pending_lock = Instance(threading.Lock, ())

    #: The copying thread while started.
    _thread = Instance(threading.Thread)

    #: Set by stop: ends the rsync under way.
    _stopping = Instance(threading.Event, ())

    def start(self):
        self._thread = threading.Thread(
            target=self._run, name="remote-capture-fetch", daemon=True
        )
        self._thread.start()

    def stop(self, timeout):
        """End the thread and the copy under way; wait ``timeout`` s."""
        self._stopping.set()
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
        missed = []

        while (batch := self._next_batch(missed)) is not None:
            try:
                missed = self._pull(batch)

            except Exception:
                # The thread outlives any one batch, so later captures
                # still come.
                logger.exception(
                    f"Remote capture fetch: a batch of {len(batch)} file(s) failed"
                )
                missed = []

                with self._pending_lock:
                    unfinished = [
                        job for job in batch if job.remote_path in self._pending
                    ]

                for job in unfinished:
                    self._finish(job, False)

    def _next_batch(self, missed):
        """Return ``missed`` and the jobs queued next, up to a pause of
        FETCH_BATCH_DEBOUNCE_S, FETCH_BATCH_MAX_AGE_S after the batch's
        first job or FETCH_BATCH_MAX_FILES jobs, whichever comes first;
        None once stopped. Without missed jobs it waits for the first one
        as long as it takes."""
        batch = list(missed)

        # Missed jobs alone fill it: wait before trying them again.
        if len(batch) >= FETCH_BATCH_MAX_FILES:
            return None if self._stopping.wait(FETCH_BATCH_DEBOUNCE_S) else batch

        deadline = time.monotonic() + FETCH_BATCH_MAX_AGE_S if batch else None

        while len(batch) < FETCH_BATCH_MAX_FILES:
            timeout = None

            if deadline is not None:
                timeout = min(
                    FETCH_BATCH_DEBOUNCE_S, max(0.0, deadline - time.monotonic())
                )

            try:
                job = self._jobs.get(timeout=timeout)

            except queue.Empty:
                return batch

            if job is None:
                return None

            batch.append(job)

            if deadline is None:
                deadline = time.monotonic() + FETCH_BATCH_MAX_AGE_S

        return batch

    def _pull(self, batch):
        """Copy ``batch`` here, one run per pair of folders; return the jobs
        to try again with the next batch."""
        groups = {}

        for job in batch:
            groups.setdefault((job.remote_root, job.local_root), []).append(job)

        missed = []

        for (remote_root, local_root), jobs in groups.items():
            if self._stopping.is_set():
                return []

            logger.info(
                f"Remote capture fetch: pulling {len(jobs)} file(s) from "
                f"{self.portable_name}:{remote_root} to {local_root}"
            )

            try:
                copied = self.transfer.pull(
                    remote_root,
                    [job.relative_path for job in jobs],
                    local_root,
                    cancel=self._stopping,
                )

            except (RemoteFileTransferError, OSError) as exc:
                if self._stopping.is_set():
                    logger.info(f"Remote capture fetch: stopped ({exc})")

                    return []

                for job in jobs:
                    self._finish(job, self._failed(job, exc))

                continue

            for job in jobs:
                if job.relative_path in copied:
                    logger.info(f"Remote capture fetch: done {job.local_path}")
                    self._finish(job, True)

                    continue

                job.misses += 1

                if job.optional or job.misses >= FETCH_PULL_ATTEMPTS:
                    reason = (
                        f"not on {self.portable_name} ({job.misses} pull(s) missed it)"
                    )
                    self._finish(job, self._failed(job, reason))

                else:
                    missed.append(job)

        return missed

    def _finish(self, job, ok):

        with self._pending_lock:
            self._pending.discard(job.remote_path)

        GUI.invoke_later(self.on_finished, job, ok)

    @staticmethod
    def _failed(job, reason):
        """Log a failed copy; the error record is the user's notice (the
        notifications list it). An optional file is most likely just not
        there."""

        if job.optional:
            logger.info(f"Remote capture fetch: {job.describe()} not copied: {reason}")

            return True

        logger.error(f"Remote capture fetch failed for {job.describe()}: {reason}")

        return False
