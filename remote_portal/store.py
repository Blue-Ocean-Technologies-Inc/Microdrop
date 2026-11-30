# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The saved connections, their keys and their pinned host keys, in one
folder of the application home::

    remote_connections/
        connections.json    the connections, with a schema version
        known_hosts         pinned host keys, OpenSSH format
        keys/<id>, <id>.pub one key pair per connection
        devices/<id>/       device SVGs copied down from that Pi

Paramiko-free: host keys arrive as their type and base64 text.
"""

# Standard library imports.
import json
import os
from pathlib import Path

# Enthought library imports.
from traits.api import HasTraits, Instance, Property, TraitError
from traits.etsconfig.api import ETSConfig

# Microdrop utils imports.
from microdrop_utils.application_home import configure_application_home

# Local imports.
from .consts import (
    CONNECTIONS_DIRNAME,
    CONNECTIONS_FILENAME,
    CONNECTIONS_SCHEMA_VERSION,
    DEFAULT_SSH_PORT,
    DEVICES_DIRNAME,
    KEYS_DIRNAME,
    KNOWN_HOSTS_FILENAME,
)
from .models import RemoteConnection

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def known_hosts_entry(host, port):
    """Return how OpenSSH and paramiko name ``host`` in a known_hosts file."""
    if port == DEFAULT_SSH_PORT:
        return host

    return f"[{host}]:{port}"


def write_text_atomically(path, text):
    """Replace ``path`` with ``text`` so a crash never leaves half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = path.with_name(f"{path.name}.tmp")

    temporary_path.write_text(text, encoding="utf-8")
    os.replace(temporary_path, path)


class ConnectionStore(HasTraits):
    """Loads and saves the remote connections and what they need on disk."""

    #: The store's folder; ``<app_home>/remote_connections`` by default.
    root = Instance(Path)

    connections_path = Property(observe="root")
    known_hosts_path = Property(observe="root")
    keys_dir = Property(observe="root")

    def _root_default(self):
        configure_application_home()

        return Path(ETSConfig.application_home) / CONNECTIONS_DIRNAME

    def _get_connections_path(self):
        return self.root / CONNECTIONS_FILENAME

    def _get_known_hosts_path(self):
        return self.root / KNOWN_HOSTS_FILENAME

    def _get_keys_dir(self):
        return self.root / KEYS_DIRNAME

    def device_cache_dir(self, connection):
        """Return the folder device SVGs copied down from ``connection``'s
        Pi are kept in."""
        return self.root / DEVICES_DIRNAME / connection.id

    # --- Connections ---------------------------------------------------------

    def load(self):
        """Return the saved connections; none when the file is missing.

        An unreadable file is set aside as ``connections.json.bad`` so the
        next save cannot overwrite what the user may still want back.
        """

        if not self.connections_path.exists():
            return []

        try:
            data = json.loads(self.connections_path.read_text(encoding="utf-8"))
            entries = data["connections"]

        except (OSError, ValueError, KeyError, TypeError):
            bad_path = self.connections_path.with_name(f"{CONNECTIONS_FILENAME}.bad")
            logger.error(
                f"Could not read {self.connections_path}; set aside as {bad_path}",
                exc_info=True,
            )
            os.replace(self.connections_path, bad_path)

            return []

        if data.get("schema_version", 0) > CONNECTIONS_SCHEMA_VERSION:
            logger.warning(
                f"{self.connections_path} is from a newer MicroDrop; "
                "reading the fields this version knows"
            )

        connections = []

        for entry in entries:
            try:
                connections.append(RemoteConnection.from_dict(entry))

            except (TraitError, TypeError):
                logger.error(f"Skipping unreadable remote connection {entry!r}")

        return connections

    def save(self, connections):
        """Write ``connections`` to connections.json, atomically."""
        data = {
            "schema_version": CONNECTIONS_SCHEMA_VERSION,
            "connections": [connection.to_dict() for connection in connections],
        }

        write_text_atomically(self.connections_path, json.dumps(data, indent=2))

    def find(self, id_or_name):
        """Return the saved connection with this id, else this name, or None."""

        connections = self.load()

        for connection in connections:
            if connection.id == id_or_name:
                return connection

        for connection in connections:
            if connection.name.casefold() == id_or_name.casefold():
                return connection

        return None

    def forget(self, connection, remaining_connections):
        """Delete a removed connection's key pair, and its pinned host key
        when none of ``remaining_connections`` reaches the same host."""

        if connection.key_path:
            for path in (Path(connection.key_path), Path(f"{connection.key_path}.pub")):
                path.unlink(missing_ok=True)

        entry = known_hosts_entry(connection.host, connection.port)
        still_used = any(
            known_hosts_entry(other.host, other.port) == entry
            for other in remaining_connections
        )

        if not still_used:
            self._write_known_hosts(
                [
                    line
                    for line in self._known_hosts_lines()
                    if entry not in _hosts(line)
                ]
            )

    # --- Pinned host keys ----------------------------------------------------

    def pinned_host_key(self, host, port):
        """Return the pinned ``(key_type, key_base64)`` for a host, or None."""

        entry = known_hosts_entry(host, port)

        for line in self._known_hosts_lines():
            if entry in _hosts(line):
                key_type, key_base64 = line.split()[1:3]

                return key_type, key_base64

        return None

    def pin_host_key(self, host, port, key_type, key_base64):
        """Pin a host key, replacing any key pinned earlier for that host."""
        entry = known_hosts_entry(host, port)
        lines = [
            line for line in self._known_hosts_lines() if entry not in _hosts(line)
        ]

        self._write_known_hosts([*lines, f"{entry} {key_type} {key_base64}"])

    def _known_hosts_lines(self):
        if not self.known_hosts_path.exists():
            return []

        lines = self.known_hosts_path.read_text(encoding="utf-8").splitlines()

        return [line for line in lines if line.strip() and not line.startswith("#")]

    def _write_known_hosts(self, lines):
        write_text_atomically(
            self.known_hosts_path, "".join(f"{line}\n" for line in lines)
        )


def _hosts(known_hosts_line):
    """Return the host names a known_hosts line is for."""
    return known_hosts_line.split()[0].split(",")
