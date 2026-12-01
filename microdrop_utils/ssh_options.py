# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The ssh options MicroDrop reaches a remote host with, and the known_hosts
file holding the host keys it trusts.

The remote portal pins a connection's host key there when the connection is
saved; Sync Remote Experiments trusts an unknown host's key on first use and
keeps it in the same file. No ssh config file and no ``~/.ssh`` are read: an
entry there must not swap the key, port or host keys MicroDrop chose, and
the Cygwin ssh bundled for Windows has no home folder to keep them in.
"""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.etsconfig.api import ETSConfig

# Microdrop utils imports.
from microdrop_utils.application_home import configure_application_home

#: The remote portal's folder in the application home, and the known_hosts
#: file in it.
CONNECTIONS_DIRNAME = "remote_connections"
KNOWN_HOSTS_FILENAME = "known_hosts"

DEFAULT_SSH_PORT = 22

#: ``StrictHostKeyChecking`` values: only a key the known_hosts file holds,
#: or also an unknown host's key, added on first use. Both refuse a key that
#: differs from the one held.
HOST_KEY_PINNED = "yes"
HOST_KEY_TRUSTED_ON_FIRST_USE = "accept-new"


def known_hosts_path():
    """Return the known_hosts file of the default connection store."""
    configure_application_home()

    return Path(ETSConfig.application_home) / CONNECTIONS_DIRNAME / KNOWN_HOSTS_FILENAME


def known_hosts_entry(host, port):
    """Return how OpenSSH and paramiko name ``host`` in a known_hosts file."""
    if port == DEFAULT_SSH_PORT:
        return host

    return f"[{host}]:{port}"


def known_hosts_lines(path):
    """Return the host key lines of the known_hosts file ``path``; none when
    it is missing."""
    path = Path(path)

    if not path.exists():
        return []

    lines = path.read_text(encoding="utf-8").splitlines()

    return [line for line in lines if line.strip() and not line.startswith("#")]


def known_hosts_line_hosts(line):
    """Return the host names a known_hosts line is for, lowercase."""
    return line.split()[0].lower().split(",")


def known_hosts_line_is_for(line, host, port):
    """Return True when a known_hosts line holds the key of ``host`` on
    ``port``.

    Host names are compared without case, as OpenSSH does; the line keeps
    the spelling it was written with, the one paramiko looks it up by.
    """
    return known_hosts_entry(host, port).lower() in known_hosts_line_hosts(line)


def pinned_host_key(path, host, port):
    """Return the ``(key_type, key_base64)`` the known_hosts file ``path``
    holds for a host, or None."""
    for line in known_hosts_lines(path):
        if known_hosts_line_is_for(line, host, port):
            key_type, key_base64 = line.split()[1:3]

            return key_type, key_base64

    return None


def host_key_checking(path, host, port):
    """Return the ``StrictHostKeyChecking`` value for a host: pinned when the
    known_hosts file ``path`` holds its key, else trusted on first use."""
    if pinned_host_key(path, host, port) is None:
        return HOST_KEY_TRUSTED_ON_FIRST_USE

    return HOST_KEY_PINNED


def ssh_option_path(path):
    """Return ``path`` as the value of an OpenSSH ``-o Name=value`` option.

    Forward slashes, since OpenSSH reads backslashes as escapes. Unquoted:
    on Windows, quotes inside one argument reach ssh escaped and it rejects
    them ("invalid quotes"), so only a path with spaces is quoted.
    """
    text = Path(path).as_posix()

    return f'"{text}"' if " " in text else text


def key_only_ssh_options(
    port, key_path, known_hosts_file, host_key_policy=HOST_KEY_PINNED
):
    """Return the ssh options that log in on ``port`` with the key
    ``key_path`` alone, checking the host key against ``known_hosts_file``
    by ``host_key_policy``, and never asking a question."""
    return [
        "-F",
        "none",
        "-p",
        str(port),
        "-i",
        Path(key_path).as_posix(),
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "BatchMode=yes",
        "-o",
        f"StrictHostKeyChecking={host_key_policy}",
        "-o",
        f"UserKnownHostsFile={ssh_option_path(known_hosts_file)}",
        "-o",
        "GlobalKnownHostsFile=none",
    ]
