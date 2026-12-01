# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""SSH steps of the portal: adding a connection and checking one.

Every function here blocks on the network, so callers run them off the GUI
thread. Paramiko is heavy; import this module only when a step runs.

Adding a connection never sends a credential to an unconfirmed host:

1. :func:`fetch_host_key` reads the Pi's host key without logging in;
2. the user confirms its fingerprint;
3. :func:`install_key` logs in once, accepting only that host key — with the
   key file the user chose, else with the first key the Pi accepts from
   ssh-agent or ``~/.ssh`` (passphrase-protected files are skipped, and at
   most MAX_KEY_ATTEMPTS distinct keys are offered), else
   with the password — then installs a new key pair named after the
   connection and pins the host key;
4. :func:`check_connection` proves the new key works against the pinned
   known_hosts with a RejectPolicy.

Before a join, :func:`check_connection` also reads the Pi's join lease
through the same login, so a Pi another computer already mirrors is
refused on its card. That read is advisory: the join's own atomic claim is
what keeps a second computer out.

The key or password that bootstraps the login is never copied or stored.
"""

# Standard library imports.
import base64
import hashlib
import re
import socket
from itertools import islice
from pathlib import Path

# Third-party imports.
import paramiko
from cryptography.exceptions import UnsupportedAlgorithm

# Microdrop utils imports.
from microdrop_utils import broker_server_helpers
from microdrop_utils.paramiko_helpers import generate_ssh_keypair, upload_public_key
from microdrop_utils.remote_join_keys import JOIN_LEASE_KEY, lease_held_message

# Local imports.
from .consts import (
    CONNECT_TIMEOUT_S,
    LEASE_READ_TIMEOUT_S,
    LOOPBACK_HOST,
    MAX_KEY_ATTEMPTS,
)
from .store import known_hosts_entry

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: ``IdentityFile <path>`` or ``IdentityFile=<path>`` in an OpenSSH config.
IDENTITY_FILE_PATTERN = re.compile(
    r"^\s*IdentityFile\s*[=\s]\s*\"?([^\"#]+?)\"?\s*$", re.IGNORECASE | re.MULTILINE
)

#: What reading a private key file can raise. cryptography raises TypeError
#: for an encrypted key read without its passphrase (see
#: :func:`is_passphrase_error`).
KEY_LOAD_ERRORS = (
    paramiko.SSHException,
    paramiko.UnknownKeyType,
    UnsupportedAlgorithm,
    OSError,
    TypeError,
    ValueError,
)

#: Words in cryptography's TypeError for a key read without its passphrase.
PASSPHRASE_ERROR_WORDS = ("password", "passphrase")

#: What reaching a running ssh-agent can raise.
SSH_AGENT_ERRORS = (paramiko.SSHException, OSError)

#: paramiko's SSHException text when ssh-agent declines to sign with a key.
AGENT_SIGNING_FAILURE_TEXT = "cannot be used for signing"

#: What reading a key off the Pi's Redis through the login can raise.
REDIS_READ_ERRORS = (paramiko.SSHException, OSError, ValueError)

#: The line ending of the Redis protocol (RESP).
RESP_CRLF = b"\r\n"


class RemoteSetupError(Exception):
    """A portal step failed for a reason the message explains to the user."""


class PasswordNeeded(RemoteSetupError):
    """No key on this computer logs in; the add dialog asks for the password."""


class JoinLeaseHeld(RemoteSetupError):
    """Another computer already mirrors the Pi; the message names it."""


class SshAgent(paramiko.Agent):
    """paramiko's ssh-agent client, which also closes the agent's socket when
    the agent does not answer with its keys (paramiko leaves it open)."""

    def _connect(self, conn):
        try:
            super()._connect(conn)

        except Exception:
            conn.close()
            raise


def key_blob_fingerprint(key_blob):
    """Return a public key blob's SHA256 fingerprint, as ``ssh-keygen -l``
    prints it."""
    digest = hashlib.sha256(key_blob).digest()

    return f"SHA256:{base64.b64encode(digest).decode().rstrip('=')}"


def host_key_fingerprint(key):
    """Return a key's SHA256 fingerprint, as ``ssh-keygen -l`` prints it."""
    return key_blob_fingerprint(key.asbytes())


def public_key_file_fingerprint(path):
    """Return the fingerprint of the ``.pub`` beside the private key file
    ``path``, or None when there is none to read."""
    public_path = Path(path).with_name(f"{Path(path).name}.pub")

    try:
        return key_blob_fingerprint(paramiko.PublicBlob.from_file(public_path).key_blob)

    except KEY_LOAD_ERRORS as exc:
        logger.debug(f"Could not read the public key {public_path}: {exc}")

        return None


def is_passphrase_error(exc):
    """Return True when loading a key file raised ``exc`` for want of its
    passphrase."""

    if isinstance(exc, paramiko.PasswordRequiredException):
        return True

    if isinstance(exc, TypeError):
        message = str(exc).lower()

        return any(word in message for word in PASSPHRASE_ERROR_WORDS)

    return False


def fetch_host_key(host, port):
    """Return the Pi's host key, read before any authentication."""
    sock = socket.create_connection((host, port), timeout=CONNECT_TIMEOUT_S)
    transport = paramiko.Transport(sock)

    try:
        transport.start_client(timeout=CONNECT_TIMEOUT_S)

        return transport.get_remote_server_key()

    finally:
        transport.close()


def find_ssh_private_keys():
    """Return the private keys on this computer worth trying, best first.

    The ``IdentityFile`` entries of ``~/.ssh/config`` come first, in file
    order, then every other file in ``~/.ssh`` that has a matching ``.pub``.
    """
    ssh_dir = Path.home() / ".ssh"
    config_path = ssh_dir / "config"
    candidates = []

    if config_path.is_file():
        config_text = config_path.read_text(encoding="utf-8", errors="replace")

        for value in IDENTITY_FILE_PATTERN.findall(config_text):
            value = value.replace("%d", "~")

            # Other tokens (%h, %r, …) name per-host files we cannot resolve.
            if "%" in value:
                continue

            path = Path(value).expanduser()
            candidates.append(path if path.is_absolute() else Path.home() / path)

    if ssh_dir.is_dir():
        candidates.extend(
            public_key.with_suffix("") for public_key in sorted(ssh_dir.glob("*.pub"))
        )

    keys = []

    for path in candidates:
        if path.is_file() and path not in keys:
            keys.append(path)

    return keys


def load_private_key(path):
    """Return the key in ``path``, or raise a RemoteSetupError saying why not."""

    try:
        return paramiko.PKey.from_path(path)

    except KEY_LOAD_ERRORS as exc:
        if is_passphrase_error(exc):
            raise RemoteSetupError(
                f"{Path(path).name} is protected by a passphrase, which the "
                "portal cannot unlock: add it to ssh-agent and clear the key "
                "file, or choose a key without one."
            ) from exc

        raise RemoteSetupError(f"Could not read the key file {path}: {exc}") from exc


def _login(form, host_key, pkey=None, password=None):
    """Return a client logged in with exactly the one credential given,
    accepting only the confirmed host key."""
    client = paramiko.SSHClient()
    client.get_host_keys().add(
        known_hosts_entry(form.host, form.port), host_key.get_name(), host_key
    )
    client.set_missing_host_key_policy(paramiko.RejectPolicy())

    try:
        client.connect(
            hostname=form.host,
            port=form.port,
            username=form.username,
            pkey=pkey,
            password=password,
            timeout=CONNECT_TIMEOUT_S,
            look_for_keys=False,
            allow_agent=False,
        )

    except Exception:
        client.close()
        raise

    return client


def _login_with_key_file(form, host_key):
    pkey = load_private_key(form.key_file)

    try:
        return _login(form, host_key, pkey=pkey)

    except paramiko.BadAuthenticationType as exc:
        raise RemoteSetupError(
            "This Pi does not accept SSH keys: clear the key file and use its password."
        ) from exc

    except paramiko.AuthenticationException as exc:
        raise RemoteSetupError("The Pi rejected that key.") from exc


def _connect_ssh_agent():
    """Return a client of the running ssh-agent, or None when none answers."""

    try:
        return SshAgent()

    except SSH_AGENT_ERRORS as exc:
        logger.debug(f"Not using ssh-agent: {exc}")

        return None


def _candidate_ssh_keys(agent, locked_key_paths):
    """Yield ``(source, pkey, from_agent)`` for every distinct key worth
    trying, best first.

    The agent's keys come first — they include the passphrase-protected keys
    the user has unlocked — then the files :func:`find_ssh_private_keys`
    finds. A key already yielded is not yielded again, the agent's copy
    winning over a file's. A file that cannot be loaded is skipped; one
    skipped for its passphrase is appended to ``locked_key_paths``, unless
    its ``.pub`` shows the agent holds that key.
    """
    fingerprints = set()

    if agent is not None:
        for pkey in agent.get_keys():
            fingerprint = host_key_fingerprint(pkey)

            if fingerprint in fingerprints:
                continue

            fingerprints.add(fingerprint)

            yield f"ssh-agent key {fingerprint}", pkey, True

    for path in find_ssh_private_keys():
        try:
            pkey = paramiko.PKey.from_path(path)

        except KEY_LOAD_ERRORS as exc:
            if not is_passphrase_error(exc):
                logger.debug(f"Skipping SSH key {path}: {exc}")

            elif public_key_file_fingerprint(path) in fingerprints:
                logger.debug(f"Skipping SSH key {path}: ssh-agent holds it")

            else:
                logger.debug(f"Skipping SSH key {path}: passphrase-protected")
                locked_key_paths.append(path)

            continue

        fingerprint = host_key_fingerprint(pkey)

        if fingerprint in fingerprints:
            logger.debug(f"Skipping SSH key {path}: already tried")
            continue

        fingerprints.add(fingerprint)

        yield f"SSH key {path}", pkey, False


def _login_with_any_ssh_key(form, host_key):
    """Log in with the first key on this computer the Pi accepts, one key
    per connection and at most MAX_KEY_ATTEMPTS keys.

    Returns
    -------
    tuple
        ``(client, locked_key_paths, key_refused)``: the logged-in client,
        or None when the Pi accepts none of the keys; the key files skipped
        for their passphrase; and whether the Pi refused any key.

    Raises
    ------
    paramiko.BadHostKeyException
        When the Pi's host key is not the one the user confirmed.
    paramiko.SSHException, OSError
        When the connection itself fails, not a key.
    """
    agent = _connect_ssh_agent()
    locked_key_paths = []
    key_refused = False

    try:
        if agent is not None:
            logger.info(
                f"ssh-agent holds {len(agent.get_keys())} identities; trying at "
                f"most {MAX_KEY_ATTEMPTS} keys on {form.host}"
            )

        candidates = islice(
            _candidate_ssh_keys(agent, locked_key_paths), MAX_KEY_ATTEMPTS
        )

        for source, pkey, from_agent in candidates:
            try:
                client = _login(form, host_key, pkey=pkey)

            # A host key that changed since the user confirmed it ends the add.
            except paramiko.BadHostKeyException:
                raise

            except paramiko.BadAuthenticationType as exc:
                if "publickey" not in exc.allowed_types:
                    logger.info(f"{form.host} does not accept SSH keys")

                    return None, [], False

                logger.info(f"{form.host} rejected {source}")
                key_refused = True
                continue

            # A refused key: the next key gets a connection of its own.
            except paramiko.AuthenticationException as exc:
                logger.info(f"{form.host} rejected {source}: {exc}")
                key_refused = True
                continue

            # Only the agent declining to sign moves on; any other SSH error
            # (a banner or protocol failure, a source the Pi now drops) is the
            # connection's, not the key's.
            except paramiko.SSHException as exc:
                if not (from_agent and AGENT_SIGNING_FAILURE_TEXT in str(exc)):
                    raise

                logger.info(f"ssh-agent would not sign with {source}: {exc}")
                continue

            logger.info(f"Logged in to {form.host} with {source}")

            return client, locked_key_paths, key_refused

    finally:
        if agent is not None:
            agent.close()

    return None, locked_key_paths, key_refused


def _password_needed_message(locked_key_paths, key_refused):
    """Return why the add dialog now asks for the Pi password."""

    # A refused key, not a locked one, is why no key logged in.
    if locked_key_paths and not key_refused:
        names = ", ".join(path.name for path in locked_key_paths)
        them = "it" if len(locked_key_paths) == 1 else "them"

        return (
            f"Your SSH keys ({names}) are passphrase-protected. Enter the Pi "
            f"password instead, or add {them} to ssh-agent and press "
            "Try keys again."
        )

    return (
        "No key on this computer logs in to the Pi. Enter the Pi password "
        "to generate a key and install it."
    )


def _login_with_password(form, host_key):
    try:
        return _login(form, host_key, password=form.password)

    except paramiko.BadAuthenticationType as exc:
        if "password" in exc.allowed_types:
            raise

        raise RemoteSetupError(
            "This Pi has password login turned off. Install a key on it once "
            "from the Pi itself (or enable password login temporarily), then "
            "try again."
        ) from exc

    except paramiko.AuthenticationException as exc:
        raise RemoteSetupError("Wrong username or password.") from exc


def bootstrap_login(form, host_key):
    """Log in once to install the connection's own key; return the client.

    Uses the form's key file when set; otherwise every key held by
    ssh-agent or in ``~/.ssh`` (until the form has switched to asking for
    the password), then the password. Raises :class:`PasswordNeeded` when no
    key logs in and no password is given.
    """
    locked_key_paths = []
    key_refused = False

    if form.key_file:
        return _login_with_key_file(form, host_key)

    if not form.needs_password:
        client, locked_key_paths, key_refused = _login_with_any_ssh_key(form, host_key)

        if client is not None:
            return client

    if not form.password:
        raise PasswordNeeded(_password_needed_message(locked_key_paths, key_refused))

    return _login_with_password(form, host_key)


def install_key(form, host_key, store):
    """Install a new key pair on the Pi over a one-time bootstrap login.

    Parameters
    ----------
    form : AddConnectionModel
        The add-connection form; read only.
    host_key : paramiko.PKey
        The host key the user confirmed; the login accepts no other.
    store : ConnectionStore
        Where the key pair and the pinned host key go.

    Returns
    -------
    str
        The private key's path.
    """
    client = bootstrap_login(form, host_key)

    try:
        # Named by uuid: generate_ssh_keypair derives the .pub path with
        # with_suffix, which a name containing dots would truncate.
        public_key, private_key_path, _ = generate_ssh_keypair(
            form.connection_id, str(store.keys_dir)
        )

        if upload_public_key(client, public_key) != 0:
            raise RemoteSetupError(
                f"Could not add the key to {form.host}'s ~/.ssh/authorized_keys."
            )

    finally:
        client.close()

    store.pin_host_key(form.host, form.port, host_key.get_name(), host_key.get_base64())

    return private_key_path


def check_connection(connection, store, probe_redis_port=True):
    """Log in with the connection's key against the pinned host key only.

    Returns
    -------
    bool or None
        With ``probe_redis_port``, whether the Pi's Redis port is taken: its
        own MicroDrop holds it while running, so there is a MicroDrop to
        join. None when not probed.

    Raises
    ------
    JoinLeaseHeld
        When the probe finds MicroDrop running and another computer already
        holds its join lease.
    """

    port_in_use = None
    client = paramiko.SSHClient()
    client.load_host_keys(str(store.known_hosts_path))
    client.set_missing_host_key_policy(paramiko.RejectPolicy())

    try:
        client.connect(
            hostname=connection.host,
            port=connection.port,
            username=connection.username,
            key_filename=connection.key_path,
            timeout=CONNECT_TIMEOUT_S,
            look_for_keys=False,
            allow_agent=False,
        )

        if probe_redis_port:
            _stdin, stdout, _stderr = client.exec_command(
                "bash -c 'echo > /dev/tcp/127.0.0.1/"
                f"{broker_server_helpers.REDIS_PORT}' 2>/dev/null"
            )
            port_in_use = stdout.channel.recv_exit_status() == 0

        if port_in_use:
            holder_value = read_join_lease(client, connection.name)

            if holder_value is not None:
                raise JoinLeaseHeld(lease_held_message(connection.name, holder_value))

    finally:
        client.close()

    return port_in_use


def read_join_lease(client, name):
    """Return the Pi's join lease value through ``client``'s login, or None
    when no computer holds it or it cannot be read (logged, never raised)."""

    try:
        return read_remote_redis_key(client, JOIN_LEASE_KEY)

    except REDIS_READ_ERRORS as exc:
        logger.warning(f"Could not read {name}'s join lease; trying to join: {exc}")

        return None


def read_remote_redis_key(client, key, timeout_s=LEASE_READ_TIMEOUT_S):
    """Return ``GET key`` of the Pi's Redis, read over a ``direct-tcpip``
    channel of ``client``'s login; None when the key is absent.

    Raises
    ------
    paramiko.SSHException, OSError
        When the channel cannot be opened, or Redis does not answer in time.
    ValueError
        When the reply is an error or not a bulk string.
    """
    transport = client.get_transport()
    channel = transport.open_channel(
        "direct-tcpip",
        (LOOPBACK_HOST, broker_server_helpers.REDIS_PORT),
        (LOOPBACK_HOST, 0),
        timeout=timeout_s,
    )

    try:
        channel.settimeout(timeout_s)
        channel.sendall(resp_command("GET", key))

        reply = b""

        while True:
            value, complete = parse_resp_bulk_reply(reply)

            if complete:
                return value

            chunk = channel.recv(4096)

            if not chunk:
                raise ValueError("Redis closed the connection mid-reply")

            reply += chunk

    finally:
        channel.close()


def resp_command(*parts):
    """Return a Redis command in RESP, as an array of bulk strings."""
    encoded = [part.encode() for part in parts]
    lines = [f"*{len(encoded)}".encode()]

    for part in encoded:
        lines.extend([f"${len(part)}".encode(), part])

    return RESP_CRLF.join(lines) + RESP_CRLF


def parse_resp_bulk_reply(reply):
    """Return ``(value, complete)`` for the RESP reply received so far.

    ``value`` is the bulk string's bytes, or None for a nil reply; it means
    nothing until ``complete``. Raises ValueError for an error reply or any
    other reply type.
    """
    header, separator, rest = reply.partition(RESP_CRLF)

    if not separator:
        return None, False

    if header.startswith(b"-"):
        raise ValueError(f"Redis said: {header[1:].decode(errors='replace')}")

    if not header.startswith(b"$"):
        raise ValueError(f"Unexpected Redis reply: {header[:40]!r}")

    length = int(header[1:])

    if length < 0:
        return None, True

    if len(rest) < length + 2:
        return None, False

    return rest[:length], True


def is_expected_ssh_error(exc):
    """Return True for a failure the user is told about, not a bug to trace."""
    return isinstance(exc, (RemoteSetupError, paramiko.SSHException, OSError))


def describe_ssh_error(exc):
    """Return the one-line text a card or form shows for a failed step."""

    if isinstance(exc, RemoteSetupError):
        return str(exc)

    if isinstance(exc, paramiko.BadHostKeyException):
        return (
            "Host key mismatch: the Pi's key is not the one you confirmed "
            f"({host_key_fingerprint(exc.expected_key)}, now "
            f"{host_key_fingerprint(exc.key)}). Re-add the connection only "
            "if you trust the new key."
        )

    if isinstance(exc, paramiko.BadAuthenticationType):
        return (
            "The Pi refused this login method; it accepts only: "
            f"{', '.join(exc.allowed_types)}."
        )

    if isinstance(exc, paramiko.AuthenticationException):
        return "Authentication failed: the Pi rejected the login."

    if isinstance(exc, paramiko.SSHException) and "known_hosts" in str(exc):
        return "Host key unknown: re-add the connection to pin the Pi's key."

    if isinstance(exc, (TimeoutError, OSError)):
        return f"Unreachable: {exc}"

    return f"{type(exc).__name__}: {exc}"
