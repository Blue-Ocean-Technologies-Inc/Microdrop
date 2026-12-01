# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""rsync between this computer and a remote host over ssh.

Sync Remote Experiments copies a host's experiments into
``remote_experiments_dir``; a computer joined to a portable pulls the
portable's captures into the same folder, so neither copies them twice.
"""

# Standard library imports.
import functools
import platform
import re
import shlex
import subprocess
from pathlib import Path

# Enthought library imports.
from traits.etsconfig.api import ETSConfig

#: The Cygwin rsync and ssh bundled for Windows. Its ``etc/fstab`` mounts
#: the drives without POSIX permissions, so a file rsync writes takes its
#: folder's ACL and ssh accepts a key whatever the key file's ACL.
RSYNC_WIN_DIR = Path(__file__).parent / "rsync-win"
CYGWIN_DIR = RSYNC_WIN_DIR / "cygwin64"

#: The folder, in the user data folder, holding one folder per remote host.
REMOTE_EXPERIMENTS_DIRNAME = "Remote-Experiments"

#: The hidden folder an interrupted copy waits in to be resumed, so no
#: half-copied file ever sits under its real name.
PULL_PARTIAL_DIRNAME = ".rsync-partial"

#: rsync's exit codes for a run that copied some files but not all (one
#: unreadable or missing there, or gone while copying).
PARTIAL_TRANSFER_EXIT_CODES = (23, 24)

#: The first rsync with ``--protect-args``; Apple's /usr/bin/rsync is 2.6.9.
PROTECT_ARGS_RSYNC_VERSION = (3, 0, 0)

#: How long (s) ``rsync --version`` may take.
RSYNC_VERSION_TIMEOUT_S = 10

#: The home folder spellings a remote path may start with, which no shell
#: expands once the path is protected.
REMOTE_HOME_PREFIXES = ("~", "$HOME", "${HOME}")


def sanitize_host(host):
    """Turn a hostname or IP into a filesystem-safe folder name.

    Replaces dots and colons (including IPv6) with underscores, drops
    anything else that isn't alphanumeric, underscore or hyphen.

    >>> sanitize_host("192.168.1.10")
    '192_168_1_10'
    >>> sanitize_host("lab-dropbot.local")
    'lab-dropbot_local'
    >>> sanitize_host("")
    ''
    """
    return re.sub(r"[^A-Za-z0-9_-]", "_", host)


def remote_experiments_dir(device_id):
    """Return the folder a remote host's experiments are copied into.

    ``device_id`` names the host's folder (``sanitize_host`` of its address
    unless the user chose another); "" returns the folder of all hosts.
    """
    return Path(ETSConfig.user_data) / REMOTE_EXPERIMENTS_DIRNAME / device_id


def rsync_over_ssh(ssh_options):
    """Return the start of an rsync command line whose remote shell is ssh
    with ``ssh_options``.

    On Windows it is the bundled Cygwin rsync with its own ssh: Cygwin rsync
    cannot run Windows OpenSSH as its remote shell. Paths in ``ssh_options``
    may be Windows paths with forward slashes, but local paths given to
    rsync itself must be relative: rsync reads ``C:`` as a host name.
    """

    if platform.system() == "Windows":
        rsync, ssh = str(CYGWIN_DIR / "rsync.exe"), (CYGWIN_DIR / "ssh.exe").as_posix()

    else:
        rsync, ssh = "rsync", "ssh"

    # rsync splits its remote shell on spaces, keeping a single-quoted word
    # whole; a quote inside one is doubled.
    remote_shell = " ".join(
        "'" + arg.replace("'", "''") + "'" for arg in (ssh, *ssh_options)
    )

    return [rsync, "--rsh", remote_shell]


@functools.cache
def rsync_version(rsync):
    """Return the ``(major, minor, patch)`` version of the rsync executable
    ``rsync``, or None when it cannot be run or does not say."""

    try:
        result = subprocess.run(
            [rsync, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=RSYNC_VERSION_TIMEOUT_S,
        )

    except (OSError, subprocess.SubprocessError):
        return None

    match = re.search(r"version\s+(\d+)\.(\d+)\.(\d+)", result.stdout)

    return tuple(int(part) for part in match.groups()) if match else None


def remote_operand(rsync, destination, path):
    """Return the options and the operand naming ``path`` on ``destination``
    for the rsync executable ``rsync``.

    rsync 3 sends the path past the remote shell (``--protect-args``), so a
    space stays in it. An older rsync, such as Apple's, lacks the option: the
    path is quoted for that shell instead. An rsync whose version cannot be
    told is taken as current; it fails the same way either way.
    """

    version = rsync_version(rsync)

    if version is None or version >= PROTECT_ARGS_RSYNC_VERSION:
        return ["--protect-args"], f"{destination}:{path}"

    return [], f"{destination}:{shlex.quote(path)}"


def remote_tree_path(remote_path):
    """Return ``remote_path`` with no home folder for a shell to expand.

    Protected or quoted, it reaches the remote rsync without a shell
    expanding ``~`` or ``$HOME``: a home-relative path is given relative
    instead, which the remote rsync reads from the home folder.

    Raises
    ------
    ValueError
        When the path starts with another user's home (``~user``) or another
        shell variable, which only that shell could resolve.
    """

    for prefix in REMOTE_HOME_PREFIXES:
        if remote_path == prefix:
            return "."

        if remote_path.startswith(f"{prefix}/"):
            return remote_path.removeprefix(f"{prefix}/")

    if remote_path.startswith(("~", "$")):
        raise ValueError(
            f"The remote folder {remote_path} names another user's home or a "
            "shell variable, which MicroDrop cannot resolve: give it from "
            "~/ or from / instead."
        )

    return remote_path


def rsync_copy_tree(ssh_options, destination, remote_path, timeout_s):
    """Return the rsync command copying everything under ``remote_path`` on
    ``destination`` (``user@host``) into the working directory, ended by
    rsync once no data moves for ``timeout_s`` seconds (exit 30).

    Files and folders keep their times, and a file already here with the
    same size and time is skipped, so the captures a joined computer pulled
    are not copied again. Nothing is deleted on either side. Run it with the
    destination folder, made beforehand, as the working directory: rsync
    reads ``C:`` as a host name.

    Raises
    ------
    ValueError
        When ``remote_path`` starts with a home or variable no shell will
        expand (:func:`remote_tree_path`).
    """
    rsync_command = rsync_over_ssh(ssh_options)
    protect_options, source = remote_operand(
        rsync_command[0], destination, remote_tree_path(remote_path)
    )

    return [
        *rsync_command,
        "--recursive",
        "--times",
        *protect_options,
        f"--partial-dir={PULL_PARTIAL_DIRNAME}",
        f"--timeout={timeout_s}",
        # Operands from here on, whatever they start with.
        "--",
        source,
        ".",
    ]
