# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Open the remote portal standalone on three fake connections, without SSH.

Everything lives in a temporary folder: the store, its connections.json and
the portal's preferences file. Connecting to "Bench Pi" joins its (fake)
running MicroDrop after a second, "Lab Pi" fails as unreachable and "Old Pi"
with a host key mismatch, so the inline card errors can be seen.
"Add connection…" is real: it does contact the host typed in. The chosen
LaunchChoice is printed on close.

From ``microdrop-py/src``::

    pixi run python -m examples.demos.remote_portal_demo
"""

# Standard library imports.
import tempfile
import time
from pathlib import Path

# Microdrop package imports.
from remote_portal.controller import PortalController
from remote_portal.models import PortalModel, RemoteConnection
from remote_portal.preferences import remote_portal_preferences
from remote_portal.ssh_setup import RemoteSetupError
from remote_portal.startup import run_portal
from remote_portal.store import ConnectionStore

#: How each fake host answers a check.
FAKE_FAILURES = {
    "lab-pi.local": "Unreachable: timed out",
    "old-pi.local": "Host key mismatch: the Pi's key is not the one you confirmed.",
}


def fake_check(connection, store):
    """Answer like a Pi would, after a moment, without any network."""
    time.sleep(1)

    if connection.host in FAKE_FAILURES:
        raise RemoteSetupError(FAKE_FAILURES[connection.host])

    # The Pi's MicroDrop is running, so there is something to join.
    return True


def fake_connections():
    """Return three connections that look saved."""
    return [
        RemoteConnection(
            name="Bench Pi", host="dropbot.local", last_used=time.time() - 3600
        ),
        RemoteConnection(name="Lab Pi", host="lab-pi.local"),
        RemoteConnection(name="Old Pi", host="old-pi.local", port=2222),
    ]


def main():
    """Show the portal on a throwaway store and print what was chosen."""
    with tempfile.TemporaryDirectory() as folder:
        store = ConnectionStore(root=Path(folder) / "remote_connections")
        store.save(fake_connections())

        preferences = remote_portal_preferences(Path(folder) / "remote_portal.ini")
        model = PortalModel(
            connections=store.load(), show_at_startup=preferences.show_at_startup
        )
        controller = PortalController(
            model=model,
            store=store,
            preferences=preferences,
            connection_checker=fake_check,
        )

        choice = run_portal(controller)
        name = choice.connection.name if choice.connection else "-"

        print(f"LaunchChoice: kind={choice.kind} connection={name}")


if __name__ == "__main__":
    main()
