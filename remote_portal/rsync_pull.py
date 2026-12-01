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
(``--files-from``), so a burst of captures costs one ssh login. rsync skips
a file already here with the same size and modification time, and keeps
the Pi's times on the copies, so a later Sync Remote Experiments skips them
too. Each copy is written aside and renamed once complete; an interrupted
one waits in a hidden partial folder to be resumed by the next run.
"""

# Standard library imports.
import subprocess
from pathlib import Path, PurePosixPath

# Microdrop utils imports.
from microdrop_utils.file_handler import is_unsafe_path_part
from microdrop_utils.file_sync_helpers import rsync_over_ssh
from microdrop_utils.remote_join import RemoteFileTransferError

# Local imports.
from .consts import (
    CONNECT_TIMEOUT_S,
    PULL_PARTIAL_DIRNAME,
    PULL_TIMEOUT_S,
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
    """Return the files rsync's ``-ii`` output lists: copied, or already the
    same here."""
    files = set()

    # A code is space-padded (".f" and nine spaces for a file left as it
    # was), so it is cut by length, not at the first space.
    for line in output.splitlines():
        code, name = line[:ITEMIZE_CODE_LENGTH], line[ITEMIZE_CODE_LENGTH + 1 :]

        if name and code[1:2] == "f" and line[ITEMIZE_CODE_LENGTH] == " ":
            files.add(name)

    return files


def is_unsafe_relative_path(relative_path):
    """Whether ``relative_path`` is absolute or has a part that could leave
    the folder it is under."""
    path = PurePosixPath(relative_path)

    return path.is_absolute() or any(is_unsafe_path_part(part) for part in path.parts)


def rsync_pull(destination, ssh_options, remote_root, relative_paths, local_root):
    """Copy each of ``relative_paths`` (POSIX) under ``destination``'s
    ``remote_root`` to the same path under ``local_root``, in one rsync run.

    Returns
    -------
    list of str
        The relative paths now here. One the run could not copy (missing
        on the Pi, say: rsync exit 23 or 24) is left out, to be tried again.

    Raises
    ------
    RemoteFileTransferError
        When a path could leave ``local_root``, rsync cannot run, or the
        run failed as a whole.
    """
    unsafe = [path for path in relative_paths if is_unsafe_relative_path(path)]

    if unsafe:
        raise RemoteFileTransferError(f"Refused to copy unsafe paths: {unsafe!r}")

    local_root = Path(local_root)

    # Made here rather than by rsync, so they are this computer's own
    # folders whatever rsync's platform would set on them.
    for relative_path in relative_paths:
        (local_root / relative_path).parent.mkdir(parents=True, exist_ok=True)

    command = [
        *rsync_over_ssh([*ssh_options, "-o", f"ConnectTimeout={CONNECT_TIMEOUT_S}"]),
        "--recursive",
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
        result = subprocess.run(
            command,
            cwd=local_root,
            input="\0".join(relative_paths).encode(),
            capture_output=True,
        )

    except OSError as exc:
        raise RemoteFileTransferError(f"rsync could not run ({exc}).") from exc

    errors = result.stderr.decode(errors="replace").strip().splitlines()

    if result.returncode not in (0, *PARTIAL_TRANSFER_EXIT_CODES):
        detail = errors[-1] if errors else f"rsync exit {result.returncode}"

        raise RemoteFileTransferError(detail)

    if result.returncode:
        logger.warning(
            f"Pull from {destination}: some files not copied (rsync exit "
            f"{result.returncode}): {' | '.join(errors)}"
        )

    copied = pulled_files(result.stdout.decode(errors="replace"))

    return [path for path in relative_paths if path in copied]
