# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Single-worker FIFO queue for background plugin environment changes.

All pixi mutations (install, upgrade, reinstall, uninstall, bulk update,
manifest channel cleanup) serialize through one worker thread so two commands
never overlap on ``pyproject.toml`` / ``pixi.lock``. Every trait change and
completion callback runs on the GUI thread via ``dispatch`` (``GUI.invoke_later``
by default).
"""

# Standard library imports.
import queue
import threading
from dataclasses import dataclass

# Enthought library imports.
from pyface.api import GUI
from traits.api import Any, Bool, Callable, Event, HasTraits, Int, List, Str

# Microdrop utils imports.
from microdrop_utils import environment_lock

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

_SHUTDOWN = object()


@dataclass(frozen=True)
class JobCompleted:
    """Payload carried by ``PluginJobsModel.completed`` when a job finishes."""

    label: str
    succeeded: bool
    result: object = None
    error: object = None
    kind: str = "environment"


@dataclass
class _QueuedJob:
    """One item on the worker queue."""

    label: str
    work: object
    on_success: object = None
    on_error: object = None
    prepare: object = None
    kind: str = "environment"


def _format_status_text(current_label, pending_count):
    """Inline status line for dialogs while jobs are active."""
    if not current_label:
        return ""

    if pending_count > 0:
        return f"{current_label} ({pending_count} more queued)"

    return current_label


class PluginJobsModel(HasTraits):
    """Qt-free FIFO queue and single worker thread for plugin environment
    changes."""

    #: True while a plugin environment job is running or queued.
    busy = Bool(False)

    #: Human-readable description of the job currently running.
    current_label = Str()

    #: Number of jobs waiting in the queue behind the current one.
    pending_count = Int(0)

    #: Inline status line shown in plugin dialogs while ``busy`` is True.
    status_text = Str()

    #: Fired on the GUI thread when a job finishes, carrying a ``JobCompleted``.
    completed = Event()

    #: ``dispatch(callable, *args, **kwargs)`` schedules work on the GUI thread.
    #: Defaults to ``pyface.api.GUI.invoke_later``; tests may inject a sync stub.
    dispatch = Callable()

    #: Labels of jobs queued behind ``current_label`` (GUI-thread state only).
    _pending_labels = List(Str)

    #: FIFO queue feeding the single worker thread.
    _queue = Any()

    #: Background worker thread, started lazily on the first ``submit``.
    _worker = Any()

    #: Guards lazy creation of ``_worker``.
    _worker_lock = Any()

    #: Set once ``shutdown()`` has been called; stops further job starts.
    _stopped = Any()

    #: Guards ``_gui_wait_event`` so ``shutdown()`` can wake a waiting worker.
    _wait_lock = Any()

    #: Event the worker is currently blocked on waiting for the GUI thread.
    _gui_wait_event = Any()

    def _dispatch_default(self):
        return GUI.invoke_later

    def __queue_default(self):
        return queue.Queue()

    def __worker_lock_default(self):
        return threading.Lock()

    def __stopped_default(self):
        return threading.Event()

    def __wait_lock_default(self):
        return threading.Lock()

    def submit(
        self,
        label,
        work,
        on_success=None,
        on_error=None,
        prepare=None,
        *,
        kind="environment",
    ):
        """Enqueue ``work`` to run on the single background worker thread.

        ``prepare()`` (optional, run on the GUI thread when the job starts),
        ``on_success(result)`` or ``on_error(exc)``, and all trait updates run
        on the GUI thread via ``dispatch``. Call from the GUI thread.

        Returns False and ignores the job once ``shutdown()`` has been called.
        """
        if self._stopped.is_set():
            logger.warning(
                f"Ignoring plugin job '{label}': job queue is shutting down."
            )

            return False

        job = _QueuedJob(
            label=label,
            work=work,
            on_success=on_success,
            on_error=on_error,
            prepare=prepare,
            kind=kind,
        )

        if not self.busy:
            self.busy = True
            self.current_label = label
            self.pending_count = 0
        else:
            self._pending_labels.append(label)
            self.pending_count = len(self._pending_labels)

        self.status_text = _format_status_text(self.current_label, self.pending_count)
        self._ensure_worker()
        self._queue.put(job)

        return True

    def shutdown(self):
        """Stop starting queued jobs and release any worker waiting on the GUI.

        Safe to call more than once. Queued, not-yet-started jobs are dropped
        and reported in one warning log naming them.
        """
        if self._stopped.is_set():
            return

        self._stopped.set()

        dropped = []

        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break

            self._queue.task_done()

            if isinstance(item, _QueuedJob):
                dropped.append(item.label)

        if dropped:
            names = ", ".join(dropped)
            logger.warning(
                f"Dropping {len(dropped)} queued plugin job(s) on shutdown: {names}"
            )

        self._pending_labels = []
        self.pending_count = 0
        self.status_text = _format_status_text(self.current_label, 0)

        with self._wait_lock:
            if self._gui_wait_event is not None:
                self._gui_wait_event.set()

        self._queue.put(_SHUTDOWN)

    def _wait_for_gui(self, event):
        """Block until the GUI thread sets ``event`` or ``shutdown()`` fires.

        Returns True when ``event`` completed normally, False on shutdown.
        """
        with self._wait_lock:
            if self._stopped.is_set():
                return False

            self._gui_wait_event = event

        try:
            event.wait()
        finally:
            with self._wait_lock:
                self._gui_wait_event = None

        return not self._stopped.is_set()

    def _ensure_worker(self):
        """Start the single daemon worker thread if it is not running yet."""
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return

            thread = threading.Thread(
                target=self._worker_loop,
                name="plugin-management-jobs",
                daemon=True,
            )
            self._worker = thread
            thread.start()

    def _dispatch_to_gui(self, stage, job, fn, *args):
        """Schedule ``fn`` on the GUI thread without letting dispatch errors kill
        the worker. Returns True when scheduled, False if ``dispatch`` raised."""
        try:
            self.dispatch(fn, *args)
        except Exception as exc:
            logger.error(f"Failed to dispatch plugin job {stage} ({job.label}): {exc}")

            return False

        return True

    def _worker_loop(self):
        """Run queued jobs one at a time; never let an exception kill the thread."""
        while True:
            job = self._queue.get()

            if job is _SHUTDOWN or self._stopped.is_set():
                self._queue.task_done()

                break

            environment_lock.acquire()
            marked_done = False

            try:
                if self._stopped.is_set():
                    break

                result = None
                error = None

                if job.prepare is not None:
                    prepared = threading.Event()
                    prepare_error = [None]

                    if not self._dispatch_to_gui(
                        "prepare", job, self._run_prepare, job, prepared, prepare_error
                    ):
                        if self._stopped.is_set():
                            break

                        continue

                    if not self._wait_for_gui(prepared):
                        break

                    error = prepare_error[0]

                if error is None:
                    try:
                        result = job.work()
                    except Exception as exc:
                        logger.error(f"Plugin job failed ({job.label}): {exc}")
                        error = exc

                if self._stopped.is_set():
                    break

                finished = threading.Event()

                if not self._dispatch_to_gui(
                    "finish", job, self._finish_job, job, result, error, finished
                ):
                    if self._stopped.is_set():
                        break

                    continue

                self._queue.task_done()
                marked_done = True

                if not self._wait_for_gui(finished):
                    break
            finally:
                if not marked_done:
                    self._queue.task_done()

                environment_lock.release()

    def _run_prepare(self, job, prepared, error_box):
        """GUI thread: run ``job.prepare`` before the worker starts ``job.work``."""
        try:
            job.prepare()
        except Exception as exc:
            logger.exception(f"Plugin job prepare failed ({job.label})")
            error_box[0] = exc
        finally:
            prepared.set()

    def _finish_job(self, job, result, error, finished=None):
        """GUI thread: advance queue state, invoke callback, fire ``completed``."""
        try:
            if self._pending_labels:
                self.current_label = self._pending_labels.pop(0)
                self.pending_count = len(self._pending_labels)
                self.busy = True
            else:
                self.current_label = ""
                self.pending_count = 0
                self.busy = False

            self.status_text = _format_status_text(
                self.current_label, self.pending_count
            )

            if error is None and job.on_success is not None:
                try:
                    job.on_success(result)
                except Exception:
                    logger.exception(f"Plugin job on_success failed ({job.label})")

            if error is not None and job.on_error is not None:
                try:
                    job.on_error(error)
                except Exception:
                    logger.exception(f"Plugin job on_error failed ({job.label})")

            self.completed = JobCompleted(
                label=job.label,
                succeeded=error is None,
                result=result,
                error=error,
                kind=job.kind,
            )
        finally:
            if finished is not None:
                finished.set()
