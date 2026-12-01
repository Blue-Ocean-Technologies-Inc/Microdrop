# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Join the MicroDrop a portable DropBot is already running.

The Pi keeps its full app and its own Redis on its 127.0.0.1. An ssh local
forward maps a free port here onto that Redis, and this process — frontend
only, no Redis server of its own — points every Redis client at the forward
before any plugin module is imported. Nothing is synced to the Pi but the
device SVGs the two GUIs load, which this computer copies either way over
the same ssh options (:mod:`.device_transfer`); a version different from
this checkout's is logged, not refused. This computer's
preferences stay out of the Pi's app_globals (see
:mod:`microdrop_utils.remote_join`).

Only one computer joins a Pi at a time. Joining claims a lease, the raw
Redis key ``JOIN_LEASE_KEY`` on the Pi (JSON: host, user, pid, since and
the listener queue), with ``SET NX EX``; a computer finding it taken does
not join. The link supervisor (:mod:`.join_link`) renews it while joined
and brings the join back after an outage; leaving deletes it — both only
while it is still this computer's. A crash leaves it to expire after
``JOIN_LEASE_TTL_S``, and the Pi then drops the listener queue it names.

Leaving also deletes the input lock this computer may have left on the Pi
(:mod:`microdrop_utils.remote_join_keys`), whether or not the plugin that
set it got to.
"""

# Standard library imports.
import getpass
import json
import os
import socket
import subprocess
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path

# Third-party imports.
import dramatiq
from redis import Redis
from redis.exceptions import RedisError

# Microdrop utils imports.
from microdrop_utils import broker_server_helpers
from microdrop_utils.child_process_lifetime import (
    kill_child_with_parent,
    parent_death_preexec_fn,
)
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE
from microdrop_utils.remote_join import set_joined_host
from microdrop_utils.remote_join_keys import (
    COMPARE_AND_DELETE_SCRIPT,
    LEASE_QUEUE_FIELD,
    lease_held_message,
    now_text,
    parse_holder_value,
    release_input_lock_held_by,
    this_host_name,
)

# Local imports.
from .consts import (
    CONNECT_TIMEOUT_S,
    JOIN_LEASE_KEY,
    JOIN_TIMEOUT_S,
    LOOPBACK_HOST,
)
from .device_transfer import SshFileTransfer
from .join_link import JoinLinkSupervisor
from .redis_outage import LinkOutageMuting
from .store import ConnectionStore

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: This computer's source checkout, whose version is compared with the Pi's.
SRC = Path(__file__).resolve().parents[1]

#: What the user is told when the ssh client is not installed here.
SSH_NOT_FOUND = (
    "OpenSSH client not found — install the Windows OpenSSH Client feature "
    "(Settings > System > Optional features)."
)


class RemoteSessionError(RuntimeError):
    """A portable DropBot's running MicroDrop could not be joined."""


def ssh_start_error(exc):
    """Return the RemoteSessionError for an ssh that could not be run at all."""

    if isinstance(exc, FileNotFoundError):
        return RemoteSessionError(SSH_NOT_FOUND)

    return RemoteSessionError(f"Could not run ssh: {exc}")


def connection_ssh_options(connection, known_hosts_path):
    """Return the ssh options that reach a saved connection with its own key,
    accepting only the host key pinned in the portal's known_hosts.

    No ssh config file is read: a ``~/.ssh/config`` entry for the same host
    must not swap the key, user, port or host keys the portal pinned.
    """
    return [
        "-F",
        "none",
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
        "-o",
        "GlobalKnownHostsFile=none",
    ]


def ssh_option_path(path):
    """Return ``path`` as the value of an OpenSSH ``-o Name=value`` option.

    Forward slashes, since OpenSSH reads backslashes as escapes. Unquoted:
    on Windows, quotes inside one argument reach ssh escaped and it rejects
    them ("invalid quotes"), so only a path with spaces is quoted.
    """
    text = Path(path).as_posix()

    return f'"{text}"' if " " in text else text


def free_local_port():
    """Return a loopback port nothing listens on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((LOOPBACK_HOST, 0))

        return sock.getsockname()[1]


def local_git_output(*args):
    """Return the output of ``git <args>`` in this checkout, or "" when git
    cannot say."""

    try:
        result = subprocess.run(
            ["git", *args],
            cwd=SRC,
            check=True,
            capture_output=True,
        )

    except (subprocess.CalledProcessError, OSError):
        return ""

    return result.stdout.decode(errors="replace").strip()


def local_source_version():
    """Return this checkout's ``(commit, describe)``, each "" when git
    cannot say."""
    return (
        local_git_output("rev-parse", "HEAD"),
        local_git_output("describe", "--tags", "--dirty"),
    )


def remote_source_version(destination, remote_launcher, *options):
    """Return a Pi's source checkout's ``(commit, describe)``, each "" when
    it cannot be read."""
    src = f"{remote_launcher}/src"
    command = [
        "ssh",
        "-o",
        f"ConnectTimeout={CONNECT_TIMEOUT_S}",
        *options,
        destination,
        f"git -C {src} rev-parse HEAD && "
        f"(git -C {src} describe --tags --dirty || true)",
    ]

    try:
        result = subprocess.run(
            command,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=2 * CONNECT_TIMEOUT_S,
        )

    except (subprocess.TimeoutExpired, OSError) as exc:
        logger.warning(f"Could not read the Pi's MicroDrop version: {exc}")

        return "", ""

    if result.returncode:
        return "", ""

    lines = result.stdout.decode(errors="replace").split()
    commit = lines[0] if lines else ""
    describe = lines[1] if len(lines) > 1 else ""

    return commit, describe


def warn_on_version_mismatch(connection, destination, options):
    """Log when the Pi runs another MicroDrop commit than this checkout.

    The commits are compared, not their ``git describe``: two clones may
    abbreviate the same commit to different lengths.

    Returns
    -------
    tuple of str
        This checkout's and the Pi's version to show, ``git describe`` (or
        the commit) of each, "" when git could not say; the same text for
        both when they run the same commit.
    """
    local_commit, local_describe = local_source_version()
    remote_commit, remote_describe = remote_source_version(
        destination, connection.remote_repo_dir, *options
    )

    local_version = local_describe or local_commit[:10]
    remote_version = remote_describe or remote_commit[:10]

    if not remote_commit:
        logger.warning(
            f"Could not read {connection.name}'s MicroDrop version; joining anyway."
        )

    elif remote_commit != local_commit:
        logger.warning(
            f"{connection.name} runs MicroDrop {remote_version}, this computer "
            f"{local_version or 'an unknown version'}: their messages may not "
            "match. Joining anyway."
        )

    else:
        logger.info(f"{connection.name} runs the same MicroDrop, {remote_version}")

        local_version = remote_version

    return local_version, remote_version


def start_redis_forward(destination, local_port, remote_port, *options):
    """Start ``ssh -N -L`` from ``local_port`` here to the Pi's Redis port;
    raise OSError when ssh cannot be run."""
    # ssh exits when the local port is taken or the link drops for 15 s.
    command = [
        "ssh",
        "-N",
        "-o",
        f"ConnectTimeout={CONNECT_TIMEOUT_S}",
        *options,
        "-o",
        "ExitOnForwardFailure=yes",
        "-o",
        "ServerAliveInterval=5",
        "-o",
        "ServerAliveCountMax=3",
        "-L",
        f"{LOOPBACK_HOST}:{local_port}:{LOOPBACK_HOST}:{remote_port}",
        destination,
    ]

    # Its own process group keeps a console Ctrl+C away from the forward, so
    # the app can still reach Redis while it shuts down.
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        preexec_fn=parent_death_preexec_fn(),
    )

    # A crash skips the teardown; the forward must not outlive this process.
    kill_child_with_parent(process)

    return process


def wait_for_redis(process, port, timeout_s=JOIN_TIMEOUT_S):
    """Return True once Redis answers PING on ``port``, False when the
    forward exits or ``timeout_s`` passes first."""
    client = Redis(
        host=LOOPBACK_HOST, port=port, socket_connect_timeout=1, socket_timeout=1
    )
    deadline = time.monotonic() + timeout_s

    try:
        while time.monotonic() < deadline and process.poll() is None:
            try:
                if client.ping():
                    return True

            except RedisError:
                # Not forwarding yet, or nothing answers on the Pi's side.
                time.sleep(0.2)

        return False

    finally:
        client.close()


def tunnel_redis_client(port):
    """Return a Redis client on the forward's end here."""
    return Redis(
        host=LOOPBACK_HOST,
        port=port,
        socket_connect_timeout=CONNECT_TIMEOUT_S,
        socket_timeout=CONNECT_TIMEOUT_S,
    )


def new_lease_value():
    """Return the join lease naming this computer, this process and its
    listener queue, which the Pi drops when the lease lapses."""
    return json.dumps(
        {
            "host": this_host_name(),
            "user": getpass.getuser(),
            "pid": os.getpid(),
            "since": now_text(),
            LEASE_QUEUE_FIELD: SESSION_LISTENER_QUEUE,
        }
    )


def report_join_lease_taken(name, holder_value):
    """Tell the user another computer took the Pi's join lease; this window
    keeps running, but no longer as the Pi's joined controller."""
    host = parse_holder_value(holder_value).get("host", "another computer")
    message = (
        f"{host} took over {name}; this window is no longer the joined controller."
    )

    logger.warning(f"Join lease lost on {name} to {host}; renewal stopped")

    # Lazy: this module is imported before any plugin or Qt module.
    from pyface.api import GUI

    from microdrop_application.dialogs.pyface_wrapper import warning

    GUI.invoke_later(warning, None, message, title="Join lease lost", cancel=False)


@contextmanager
def join_lease_context(name, supervisor):
    """Hold the Pi's join lease for the block, through ``supervisor``; on
    leaving, also delete the input lock this computer may have left on the
    Pi.

    Raises
    ------
    RemoteSessionError
        When another computer already holds it, or it cannot be claimed.
    """

    try:
        holder_value = supervisor.claim()

    except RedisError as exc:
        raise RemoteSessionError(
            f"Could not claim {name} for this computer: {exc}"
        ) from exc

    if holder_value is not None:
        message = lease_held_message(name, holder_value)

        logger.warning(f"Join lease already held: {message}")

        raise RemoteSessionError(message)

    try:
        yield

    finally:
        supervisor.stop()
        release_join_lease(name, supervisor.lease_value, supervisor.client_factory())


def release_join_lease(name, value, client):
    """Delete the input lock this computer left on the Pi, then the join
    lease while it is still ``value``."""

    if release_input_lock_held_by(client, this_host_name()):
        logger.info(f"Released the input lock this computer left on {name}")

    try:
        released = client.register_script(COMPARE_AND_DELETE_SCRIPT)(
            keys=[JOIN_LEASE_KEY], args=[value]
        )

    except RedisError as exc:
        logger.warning(f"Could not release the join lease on {name}: {exc}")

    else:
        if released:
            logger.info(f"Join lease released on {name}")

        else:
            logger.info(f"Join lease on {name} was no longer ours; left as is")

    finally:
        client.close()


def log_join_limits(name):
    """Log what joining a running MicroDrop does not handle yet."""
    logger.warning(
        f"Joined {name}'s MicroDrop. Known limit: this computer's preferences "
        f"are not applied to {name}."
    )


@contextmanager
def joined_session_context(connection, store=None):
    """Point this process at a Pi's running MicroDrop for the block.

    Enter it before any plugin module is imported, and instead of starting
    a Redis server here. A supervisor keeps the link up meanwhile (see
    :mod:`.join_link`). The join lease is released and the forward closed
    on exit.

    Parameters
    ----------
    connection : RemoteConnection
        The portable DropBot whose MicroDrop is running.
    store : ConnectionStore, optional
        Where the pinned host keys are; the default store when omitted.

    Yields
    ------
    JoinLink
        The link's state, as every plugin sees it.

    Raises
    ------
    RemoteSessionError
        When ssh cannot be run here, the Pi's Redis does not answer
        through the forward in time, or another computer already joined.
    """

    if store is None:
        store = ConnectionStore()

    name = connection.name
    destination = f"{connection.username}@{connection.host}"
    options = connection_ssh_options(connection, store.known_hosts_path)

    # The configured port, read before the endpoint below replaces it: the
    # Pi's MicroDrop listens on the same one.
    remote_port = broker_server_helpers.REDIS_PORT
    local_port = free_local_port()

    local_version, remote_version = warn_on_version_mismatch(
        connection, destination, options
    )

    logger.info(
        f"Joining {name}'s MicroDrop: forwarding {LOOPBACK_HOST}:{local_port} "
        f"to its Redis port {remote_port}"
    )
    supervisor = JoinLinkSupervisor(
        name=name,
        start_forward=partial(
            start_redis_forward, destination, local_port, remote_port, *options
        ),
        client_factory=partial(tunnel_redis_client, local_port),
        lease_value=new_lease_value(),
        on_lease_taken=partial(report_join_lease_taken, name),
    )
    muting = LinkOutageMuting(supervisor)

    try:
        supervisor.adopt(supervisor.start_forward())

    except OSError as exc:
        raise ssh_start_error(exc) from exc

    try:
        if not wait_for_redis(supervisor.process, local_port):
            detail = f" ssh said: {supervisor.last_output}"

            raise RemoteSessionError(
                f"{name}'s Redis did not answer through ssh within "
                f"{JOIN_TIMEOUT_S} s — is MicroDrop still running there?"
                f"{detail if supervisor.last_output else ''}"
            )

        with join_lease_context(name, supervisor):
            broker_server_helpers.set_redis_endpoint(LOOPBACK_HOST, local_port)
            dramatiq.get_broker().add_middleware(muting)
            muting.install()
            set_joined_host(
                name,
                host=connection.host,
                local_port=local_port,
                local_version=local_version,
                remote_version=remote_version,
                file_transfer=SshFileTransfer(
                    name=name,
                    destination=destination,
                    ssh_options=options,
                    cache_dir=store.device_cache_dir(connection),
                ),
                link=supervisor.link,
            )
            log_join_limits(name)
            supervisor.start()

            yield supervisor.link

    finally:
        muting.detach()
        logger.info(f"Closing the ssh forward to {name}")
        supervisor.stop_forward()
