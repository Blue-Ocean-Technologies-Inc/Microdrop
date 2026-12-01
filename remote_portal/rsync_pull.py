# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pull files from a joined Pi with rsync over the join's ssh options.

One run copies a batch of files sharing a folder there and here
(``--files-from``), so a burst of captures costs one ssh login. Only files
are copied: a folder named in the batch is never walked. rsync skips a file
already here with the same size and modification time, and keeps the Pi's
times on the copies, so a later Sync Remote Experiments skips them too.
Each copy is written aside and renamed once complete; an interrupted one
waits in a hidden partial folder to be resumed by the next run.

A run ends early when its caller stops it or it runs past
PULL_RUN_LIMIT_S, so no rsync outlives the plugin that started it.
"""

# Standard library imports.
import subprocess
import threading
import time
from pathlib import Path, PurePosixPath

# Enthought library imports.
from traits.api import Any, Float, HasTraits, Instance, Str

# Microdrop utils imports.
from microdrop_utils.file_handler import is_unsafe_path_part
from microdrop_utils.file_sync_helpers import rsync_over_ssh
from microdrop_utils.remote_join import RemoteFileTransferError

# Local imports.
from .consts import (
    CONNECT_TIMEOUT_S,
    PULL_KILL_GRACE_S,
    PULL_PARTIAL_DIRNAME,
    PULL_RUN_LIMIT_S,
    PULL_TIMEOUT_S,
    PULL_WATCH_INTERVAL_S,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: rsync's exit codes for a run that copied some files but not all (one
#: missing on the Pi, or gone while copying): the rest may come later.
PARTIAL_TRANSFER_EXIT_CODES = (23, 24)

#: The length of the change code ``--itemize-changes`` starts a line with.
ITEMIZE_CODE_LENGTH = 11


def pulled_files(output):
    """Return the files rsync's ``-ii`` output lists: to be copied, or
    already the same here.

    rsync itemizes a file before its data lands, so a listed file is not
    yet a copied one (see :func:`copied_files`).
    """
    files = set()

    # A code is space-padded (".f" and nine spaces for a file left as it
    # was), so it is cut by length, not at the first space.
    for line in output.splitlines():
        code, name = line[:ITEMIZE_CODE_LENGTH], line[ITEMIZE_CODE_LENGTH + 1 :]

        if name and code[1:2] == "f" and line[ITEMIZE_CODE_LENGTH] == " ":
            files.add(name)

    return files


def failed_files(error_lines, relative_paths):
    """Return those of ``relative_paths`` that rsync's ``error_lines`` name.

    rsync quotes a name in an error: the sender's absolute path on the Pi
    (``link_stat "/…/exp/a.png" failed``, ``file has vanished``) or the
    receiver's relative one (``rename … -> "exp/a.png"``).
    """
    return {
        path
        for path in relative_paths
        if any(f'"{path}"' in line or f'/{path}"' in line for line in error_lines)
    }


def copied_files(output, error_lines, relative_paths, local_root):
    """Return those of ``relative_paths`` a run left here complete: listed
    in its ``-ii`` ``output``, named in none of its ``error_lines``, and a
    file under ``local_root`` now."""
    listed = pulled_files(output)
    failed = failed_files(error_lines, relative_paths)

    return [
        path
        for path in relative_paths
        if path in listed and path not in failed and (Path(local_root) / path).is_file()
    ]


def is_unsafe_relative_path(relative_path):
    """Whether ``relative_path`` is absolute or has a part that could leave
    the folder it is under."""
    path = PurePosixPath(relative_path)

    return path.is_absolute() or any(is_unsafe_path_part(part) for part in path.parts)


class PullWatchdog(HasTraits):
    """Ends a pull's rsync once ``cancel`` is set or it ran ``limit_s``."""

    #: The rsync process to end.
    process = Any()

    #: Set by the caller to stop the run; None when it never stops one.
    cancel = Instance(threading.Event)

    #: How long (s) the run may take in all.
    limit_s = Float(PULL_RUN_LIMIT_S)

    #: Why the watchdog ended the run; "" when it did not.
    reason = Str()

    #: Set once the run is over, to end the watch.
    _finished = Instance(threading.Event, ())

    def start(self):
        threading.Thread(
            target=self._watch, name="rsync-pull-watchdog", daemon=True
        ).start()

    def stop(self):
        self._finished.set()

    def _watch(self):
        deadline = time.monotonic() + self.limit_s

        while not self._finished.wait(PULL_WATCH_INTERVAL_S):
            if self.cancel is not None and self.cancel.is_set():
                self._end("stopped")

                return

            if time.monotonic() >= deadline:
                self._end(f"still running after {self.limit_s:g} s")

                return

    def _end(self, reason):
        """Terminate the process; kill it if it has not exited in
        PULL_KILL_GRACE_S."""
        self.reason = reason
        logger.info(f"Ending rsync pull: {reason}")

        try:
            self.process.terminate()

            if not self._finished.wait(PULL_KILL_GRACE_S):
                self.process.kill()

        except OSError as exc:
            # It exited on its own meanwhile: nothing left to end.
            logger.debug(f"rsync pull already ended: {exc}")


def rsync_pull(
    destination,
    ssh_options,
    remote_root,
    relative_paths,
    local_root,
    cancel=None,
    limit_s=PULL_RUN_LIMIT_S,
):
    """Copy each of ``relative_paths`` (POSIX) under ``destination``'s
    ``remote_root`` to the same path under ``local_root``, in one rsync run.

    Parameters
    ----------
    cancel : threading.Event, optional
        Set from another thread to end the run (its rsync terminated).
    limit_s : float
        How long the run may take in all before it is ended.

    Returns
    -------
    list of str
        The relative paths now here, complete. One the run could not copy
        (missing on the Pi, say: rsync exit 23 or 24) is left out, to be
        tried again.

    Raises
    ------
    RemoteFileTransferError
        When a path could leave ``local_root``, rsync cannot run, the run
        failed as a whole, or it was ended early.
    """
    unsafe = [path for path in relative_paths if is_unsafe_relative_path(path)]

    if unsafe:
        raise RemoteFileTransferError(f"Refused to copy unsafe paths: {unsafe!r}")

    local_root = Path(local_root)

    # Made here rather than by rsync, so they are this computer's own
    # folders whatever rsync's platform would set on them.
    for relative_path in relative_paths:
        (local_root / relative_path).parent.mkdir(parents=True, exist_ok=True)

    # No --recursive: a folder in the list is made, never walked.
    # --protect-args sends the remote root past the Pi's shell, which would
    # split it at a space.
    command = [
        *rsync_over_ssh([*ssh_options, "-o", f"ConnectTimeout={CONNECT_TIMEOUT_S}"]),
        "--protect-args",
        "--times",
        f"--partial-dir={PULL_PARTIAL_DIRNAME}",
        f"--timeout={PULL_TIMEOUT_S}",
        "--files-from=-",
        "--from0",
        "--itemize-changes",
        "--itemize-changes",
        "--8-bit-output",
        f"{destination}:{PurePosixPath(remote_root)}/",
        # Relative to the working directory: rsync reads "C:" as a host.
        ".",
    ]

    try:
        process = subprocess.Popen(
            command,
            cwd=local_root,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )

    except OSError as exc:
        raise RemoteFileTransferError(f"rsync could not run ({exc}).") from exc

    watchdog = PullWatchdog(process=process, cancel=cancel, limit_s=limit_s)
    watchdog.start()

    try:
        stdout, stderr = process.communicate("\0".join(relative_paths).encode())

    finally:
        watchdog.stop()

    if watchdog.reason:
        raise RemoteFileTransferError(f"rsync ended early: {watchdog.reason}")

    errors = stderr.decode(errors="replace").strip().splitlines()

    if process.returncode not in (0, *PARTIAL_TRANSFER_EXIT_CODES):
        detail = errors[-1] if errors else f"rsync exit {process.returncode}"

        raise RemoteFileTransferError(detail)

    if process.returncode:
        logger.warning(
            f"Pull from {destination}: some files not copied (rsync exit "
            f"{process.returncode}): {' | '.join(errors)}"
        )

    return copied_files(
        stdout.decode(errors="replace"), errors, relative_paths, local_root
    )
