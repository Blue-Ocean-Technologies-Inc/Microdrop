# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Run a portable DropBot's half of MicroDrop over ssh, Redis staying here.

The Pi runs on a mirror of this checkout (its commit plus uncommitted edits)
in a side worktree, so whatever branch its own checkout is on stays
untouched. An ssh reverse tunnel maps the Pi's Redis port onto this
machine's, so the Pi's app connects to "its" local Redis and lands on the one
this machine owns: no ``redis_settings.json`` change, no firewall rule.

Stopping sends a Ctrl+C through the Pi's terminal, so its backend shuts the
board down cleanly. Used by :func:`remote_session_context` for the portal and
by ``examples/demos/remote_portables.py`` for several Pis at once.
"""

# Standard library imports.
import os
import subprocess
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

# Microdrop utils imports.
from microdrop_utils.broker_server_helpers import REDIS_HOST, REDIS_PORT
from microdrop_utils.source_update_startup import SKIP_GIT_UPDATE_ENV_VAR

# Local imports.
from .consts import (
    CTRL_C,
    MODE_MIRROR,
    PORTAL_ENV_VAR,
    REMOTE_WORKTREE,
    STOP_TIMEOUT_S,
)
from .store import ConnectionStore

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The checkout the Pis mirror.
SRC = Path(__file__).resolve().parents[1]

#: ssh's own exit status for a failure of its own (options, login, link).
SSH_FAILURE_EXIT = 255

#: The mirror script's exit status when the Pi cannot reach the commit.
COMMIT_UNREACHABLE_EXIT = 3


class RemoteSessionError(RuntimeError):
    """A Pi's half could not be prepared or started."""


def git(*args, env=None):
    """Run git in this checkout and return its raw output."""
    return subprocess.run(
        ["git", *args], cwd=SRC, check=True, capture_output=True, env=env
    ).stdout


def ssh_command(destination, remote_command, *options):
    """Build an ssh invocation of ``remote_command`` on ``destination``."""
    return ["ssh", "-o", "ConnectTimeout=10", *options, destination, remote_command]


def checkout_snapshot():
    """Return this checkout's HEAD commit and its uncommitted edits as a patch.

    Untracked, non-ignored files are included. They are staged in a throwaway
    index, so the real index is never touched.
    """
    commit = git("rev-parse", "HEAD").decode().strip()

    # mkstemp creates the file; git needs the index path to not hold garbage.
    descriptor, temp_index = tempfile.mkstemp(prefix="microdrop-snapshot-index-")
    os.close(descriptor)
    os.unlink(temp_index)
    env = {**os.environ, "GIT_INDEX_FILE": temp_index}

    try:
        git("read-tree", "HEAD", env=env)
        git("add", "-A", env=env)
        patch = git("diff", "--cached", "--binary", "HEAD", env=env)

    finally:
        Path(temp_index).unlink(missing_ok=True)

    return commit, patch


def last_output_line(output):
    """Return the last non-empty line of a process's raw output, or ""."""
    lines = output.decode(errors="replace").strip().splitlines()

    return lines[-1].strip() if lines else ""


def sync_remote_worktree(destination, remote_launcher, commit, patch, *options):
    """Mirror ``commit`` plus ``patch`` onto a Pi's worktree.

    Raises
    ------
    RemoteSessionError
        Saying what failed — ssh itself, a commit the Pi cannot fetch, or a
        git step — with the last line ssh or git printed.
    """

    # The fetch may fail (no network); the second check then says so.
    script = (
        f"set -e; cd {remote_launcher}/src; "
        f"git cat-file -e {commit}^{{commit}} 2>/dev/null || "
        "git fetch -q origin || true; "
        f"git cat-file -e {commit}^{{commit}} 2>/dev/null || "
        f"exit {COMMIT_UNREACHABLE_EXIT}; "
        f"[ -d ../{REMOTE_WORKTREE} ] || "
        f"git worktree add -q --detach ../{REMOTE_WORKTREE} {commit}; "
        f"cd ../{REMOTE_WORKTREE}; git reset -q --hard {commit}; git clean -fdq; "
        f"{'git apply --binary --whitespace=nowarn' if patch else 'true'}"
    )

    result = subprocess.run(
        ssh_command(destination, script, *options), input=patch, capture_output=True
    )

    if not result.returncode:
        return

    error_output = result.stderr.decode(errors="replace").strip()

    if error_output:
        logger.error(f"Mirroring on {destination} failed:\n{error_output}")

    said = last_output_line(result.stderr)
    detail = f": {said}" if said else ""

    if result.returncode == SSH_FAILURE_EXIT:
        raise RemoteSessionError(f"ssh to {destination} failed{detail}")

    if result.returncode == COMMIT_UNREACHABLE_EXIT:
        raise RemoteSessionError(
            f"{destination} cannot reach commit {commit[:9]}: it is not in the "
            f"Pi's checkout and fetching origin did not bring it{detail} — push "
            "it, or check the Pi's network."
        )

    raise RemoteSessionError(
        f"Could not mirror {commit[:9]} on {destination} (exit "
        f"{result.returncode}){detail}"
    )


def remote_app_command(remote_launcher, remote_pixi, mirror):
    """Return a Pi's half: the headless backend, or the full app on its screen.

    The full app finds the tunnelled Redis already listening, so it starts no
    server of its own and joins this machine's. Its remote portal stays shut:
    nobody is at the Pi to answer it.
    """
    if mirror:
        plugins = "frontend backend"
        qt_env = "DISPLAY=:0 XDG_RUNTIME_DIR=/run/user/$(id -u)"

    else:
        plugins = "backend"
        qt_env = "QT_QPA_PLATFORM=offscreen"

    return (
        f"cd {remote_launcher}/{REMOTE_WORKTREE} && "
        f"{SKIP_GIT_UPDATE_ENV_VAR}=1 {PORTAL_ENV_VAR}=0 {qt_env} "
        f"exec {remote_pixi} run --manifest-path ../pyproject.toml python -m "
        f"examples.run_device_viewer_pluggable --device portable --plugins {plugins}"
    )


def echo_output(host, process):
    """Print a Pi's console output, each line tagged with its host."""
    for line in process.stdout:
        text = line.decode(errors="replace").rstrip()

        if text:
            print(f"[{host}] {text}", flush=True)


def start_remote_app(host, destination, remote_command, *options, echo=echo_output):
    """Start a Pi's half over ssh, its Redis port tunnelled back here.

    ``echo(host, process)`` runs on a daemon thread to relay its output.
    """
    # -tt gives the Pi's app a terminal we can Ctrl+C through; ssh exits when
    # the Pi's own Redis holds the port or the link drops for 15 s.
    command = ssh_command(
        destination,
        remote_command,
        *options,
        "-tt",
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=5",
        "-o",
        "ServerAliveCountMax=3",
        "-R",
        f"{REDIS_PORT}:{REDIS_HOST}:{REDIS_PORT}",
    )

    # Its own process group keeps a console Ctrl+C away from ssh, so the
    # Pi's app is always stopped through its terminal, never by a hangup.
    process = subprocess.Popen(
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )

    threading.Thread(target=echo, args=(host, process), daemon=True).start()

    return process


def stop_remote_apps(processes):
    """Ctrl+C every Pi's app at once, so each shuts its board down cleanly."""
    running = [process for process in processes if process.poll() is None]

    for process in running:
        try:
            process.stdin.write(CTRL_C)
            process.stdin.flush()

        except OSError:
            # Its ssh is already closing; the wait below settles it.
            pass

    deadline = time.monotonic() + STOP_TIMEOUT_S

    # Any exit from the waits, a second Ctrl+C included, must not leave an ssh
    # (its own process group) alive holding the Pi's board.
    try:
        for process in running:
            try:
                process.wait(timeout=max(0.0, deadline - time.monotonic()))

            except subprocess.TimeoutExpired:
                process.terminate()
                process.wait()

    finally:
        for process in running:
            if process.poll() is None:
                process.terminate()


def connection_ssh_options(connection, known_hosts_path):
    """Return the ssh options that reach a saved connection with its own key,
    accepting only the host key pinned in the portal's known_hosts."""
    return [
        "-p",
        str(connection.port),
        "-i",
        Path(connection.key_path).as_posix(),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"UserKnownHostsFile={ssh_option_path(known_hosts_path)}",
    ]


def ssh_option_path(path):
    """Return ``path`` as the value of an OpenSSH ``-o Name=value`` option.

    Forward slashes, since OpenSSH reads backslashes as escapes. Unquoted:
    on Windows, quotes inside one argument reach ssh escaped and it rejects
    them ("invalid quotes"), so only a path with spaces is quoted.
    """
    text = Path(path).as_posix()

    return f'"{text}"' if " " in text else text


def log_output(host, process):
    """Log a Pi's console output, then say when its app goes away."""
    for line in process.stdout:
        text = line.decode(errors="replace").rstrip()

        if text:
            logger.info(f"[{host}] {text}")

    logger.warning(
        f"{host}'s app stopped (ssh exit {process.wait()}) — "
        "this GUI no longer drives its board."
    )


@contextmanager
def remote_session_context(connection, store=None):
    """Run a saved connection's half of MicroDrop for the duration of the block.

    Enter it once this machine's Redis is up: the Pi's app joins it through
    the reverse tunnel. On exit the Pi's app is stopped before Redis is.

    Parameters
    ----------
    connection : RemoteConnection
        The portable DropBot; its ``mode`` picks mirror or takeover.
    store : ConnectionStore, optional
        Where the pinned host keys are; the default store when omitted.
    """

    if store is None:
        store = ConnectionStore()

    destination = f"{connection.username}@{connection.host}"
    options = connection_ssh_options(connection, store.known_hosts_path)
    commit, patch = checkout_snapshot()

    logger.info(
        f"Mirroring {commit[:9]} (+{len(patch)} bytes of edits) on "
        f"{connection.name} ({destination})"
    )
    sync_remote_worktree(
        destination, connection.remote_repo_dir, commit, patch, *options
    )

    remote_command = remote_app_command(
        connection.remote_repo_dir,
        connection.remote_pixi,
        mirror=connection.mode == MODE_MIRROR,
    )

    logger.info(f"Starting {connection.name}'s app ({connection.mode})")
    process = start_remote_app(
        connection.name, destination, remote_command, *options, echo=log_output
    )

    try:
        yield process

    finally:
        logger.info(f"Stopping {connection.name}'s app")
        stop_remote_apps([process])
