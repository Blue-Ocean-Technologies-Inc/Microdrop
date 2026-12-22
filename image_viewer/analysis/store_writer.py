# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Serialized off-GUI persistence writer for ROI analysis JSON stores.

Snapshots are built on the GUI thread and handed here so JSON
serialization and disk writes never stall the viewer poll timer. Writes
run in order on one daemon thread; superseded pending snapshots for the
same ``(kind, directory)`` coalesce to the latest one, while writes for
different directories are never dropped. ``flush()`` blocks until every
queued and in-flight write has finished, for experiment switches and
shutdown."""

# Standard library imports.
import collections
import threading
import time

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class AsyncStoreWriter:
    """Single-thread, coalescing background writer for analysis files."""

    def __init__(self):
        self._condition = threading.Condition()
        self._pending = collections.OrderedDict()
        self._in_flight = False
        self._thread = None

    def submit(self, kind, directory, writer, payload):
        """Queue ``writer(directory, payload)`` for off-GUI execution.

        A pending write for the same ``(kind, str(directory))`` is
        replaced in place so rapid updates coalesce without losing
        writes queued for other directories."""
        key = (kind, str(directory))

        with self._condition:
            self._ensure_thread_locked()
            self._pending[key] = (directory, writer, payload)
            self._condition.notify_all()

    def flush(self, timeout=None):
        """Wait until every queued and in-flight write has finished.

        Returns True when all writes have completed, False on timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout

        with self._condition:
            while self._pending or self._in_flight:
                if deadline is None:
                    self._condition.wait()
                    continue

                remaining = deadline - time.monotonic()

                if remaining <= 0:
                    return False

                self._condition.wait(timeout=remaining)

            return True

    def _ensure_thread_locked(self):
        if self._thread is not None and self._thread.is_alive():
            return

        self._thread = threading.Thread(
            target=self._run,
            name="roi-store-writer",
            daemon=True,
        )
        self._thread.start()

    def _run(self):
        while True:
            with self._condition:
                while not self._pending:
                    self._condition.wait()

                (kind, _dir_key), (directory, writer, payload) = self._pending.popitem(
                    last=False
                )
                self._in_flight = True

            try:
                writer(directory, payload)
            except Exception as error:
                logger.warning(f"Could not save ROI {kind}: {error}")
            finally:
                with self._condition:
                    self._in_flight = False
                    self._condition.notify_all()
