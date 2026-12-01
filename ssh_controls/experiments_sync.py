# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The rsync command Sync Remote Experiments runs, and the reply its exit
code is answered with.

rsync logs in over ssh with the request's key alone and MicroDrop's own
known_hosts (:mod:`microdrop_utils.ssh_options`): a host the remote portal
pinned must show that key, any other host's key is trusted on first use and
refused once it changes.
"""

# Standard library imports.
import re

# Microdrop utils imports.
from microdrop_utils.file_sync_helpers import (
    PARTIAL_TRANSFER_EXIT_CODES,
    rsync_copy_tree,
)
from microdrop_utils.ssh_options import (
    host_key_checking,
    key_only_ssh_options,
    known_hosts_path,
)

# Local imports.
from .consts import SYNC_EXPERIMENTS_ERROR, SYNC_EXPERIMENTS_SUCCESS

SSH_CONNECT_TIMEOUT_S = 15

#: How much of rsync's error output an error reply quotes, and how many of
#: the files a partial copy left out it lists.
RSYNC_ERROR_TAIL_CHARS = 500
PARTIAL_COPY_LISTED_FILES = 10

# rsync exit code 255 == SSH transport failure. The patterns below classify the
# stderr tail into a user-actionable title.
_HOST_KEY_CHANGED_PATTERN = re.compile(
    r"remote host identification has changed", re.IGNORECASE
)
_HOST_KEY_FAILED_PATTERN = re.compile(r"host key verification failed", re.IGNORECASE)
_AUTH_FAIL_PATTERN = re.compile(r"permission denied", re.IGNORECASE)
_UNREACHABLE_PATTERN = re.compile(
    r"connection timed out|connection refused|no route to host|"
    r"could not resolve hostname|network is unreachable",
    re.IGNORECASE,
)


def _classify_rsync_stderr(returncode: int, stderr_tail: str) -> tuple[str, str]:
    """Map an rsync failure into a user-facing (title, text) pair.

    The frontend's error dialog renders the title prominently and the text
    below it, so the title is what the user reads first.
    """
    if _HOST_KEY_CHANGED_PATTERN.search(stderr_tail):
        return (
            "The instrument's identity changed",
            "The instrument answered with a different host key than the one "
            "MicroDrop trusts for it, so nothing was copied. That is expected "
            "after its system was reinstalled; otherwise another computer may "
            "be answering at its address. If the change is expected, remove "
            f"the instrument's line from {known_hosts_path()} and Sync again."
            "\n\n" + stderr_tail,
        )

    if _HOST_KEY_FAILED_PATTERN.search(stderr_tail):
        return (
            "Could not verify the instrument's identity",
            "MicroDrop could not check the instrument's host key against "
            f"{known_hosts_path()}, so nothing was copied.\n\n" + stderr_tail,
        )

    if _AUTH_FAIL_PATTERN.search(stderr_tail):
        return (
            "SSH authentication failed",
            "The remote host rejected the SSH key. Re-upload your public "
            "key via the SSH Key Portal, or verify the Key Name preference "
            "matches a key the remote host trusts.\n\n" + stderr_tail,
        )

    if _UNREACHABLE_PATTERN.search(stderr_tail):
        return (
            "Could not reach remote host",
            "The remote host did not accept the SSH connection. Check that "
            "the host is online, the IP/hostname is correct, and the SSH "
            "port is reachable.\n\n" + stderr_tail,
        )

    return (f"rsync exit {returncode}", stderr_tail)


def remote_path(request):
    """Return the path on the host of a sync ``request``, whose ``src`` is
    ``user@host:path``; None when ``src`` names another login."""
    login = f"{request.username}@{request.host}:"

    if not request.src.startswith(login):
        return None

    return request.src.removeprefix(login)


def sync_command(request, known_hosts_file):
    """Return the rsync command a sync ``request`` runs from its local
    destination folder.

    Only the request's key logs in. A host key ``known_hosts_file`` holds
    must match; an unknown host's is added there on first use.
    """
    ssh_options = [
        *key_only_ssh_options(
            request.port,
            request.identity_path,
            known_hosts_file,
            host_key_checking(known_hosts_file, request.host, request.port),
        ),
        "-o",
        f"ConnectTimeout={SSH_CONNECT_TIMEOUT_S}",
        # ssh's notice that it added a key on first use would read as a
        # problem in rsync's output; the service logs that itself.
        "-o",
        "LogLevel=ERROR",
    ]

    return rsync_copy_tree(
        ssh_options, f"{request.username}@{request.host}", remote_path(request)
    )


def sync_reply(returncode, stderr):
    """Return the ``(topic, reply)`` a finished sync rsync is answered with.

    Exit 0 is success whatever rsync printed. A partial copy (some files
    unreadable or gone) is a success carrying a warning; anything else is
    an error quoting rsync.
    """
    if returncode == 0:
        return SYNC_EXPERIMENTS_SUCCESS, {"message": "Sync complete."}

    if returncode in PARTIAL_TRANSFER_EXIT_CODES:
        problems = [
            line
            for line in stderr.strip().splitlines()
            if not line.startswith(("rsync error:", "rsync warning:"))
        ]
        listed = "\n".join(problems[:PARTIAL_COPY_LISTED_FILES])
        message = (
            f"Sync finished, but rsync reported {len(problems)} file(s) it could "
            f"not copy. Sync again to retry them.\n\n{listed}"
        )

        return SYNC_EXPERIMENTS_SUCCESS, {"message": message, "level": "warning"}

    title, text = _classify_rsync_stderr(
        returncode, stderr.strip()[-RSYNC_ERROR_TAIL_CHARS:]
    )

    return SYNC_EXPERIMENTS_ERROR, {"title": title, "text": text}
