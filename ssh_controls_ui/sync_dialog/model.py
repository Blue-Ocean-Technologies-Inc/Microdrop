# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Transient per-session state for the Sync Remote Experiments dialog.

Persisted fields (host, port, username, key_name, remote_experiments_path,
device_id) live on ``SSHControlPreferences`` — see
``ssh_controls_ui/preferences.py``.
"""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import Bool, Directory, HasTraits, Int, Str
from traits.etsconfig.api import ETSConfig


class SyncDialogModel(HasTraits):
    """Runtime state of the Sync Remote Experiments dialog."""

    status = Str("Idle")
    in_progress = Bool(False)

    host = Str
    port = Int
    username = Str
    key_name = Str
    remote_path = Directory
    local_dest = Directory
    remote_experiments_path = Directory

    def resolve_dest(self, device_id: str) -> str:
        """Build the local destination path, qualified by device_id."""
        base = Path(ETSConfig.user_data) / "Remote-Experiments"
        if device_id:
            return str(base / device_id)
        return str(base)

    def resolve_identity_path(self, key_name: str) -> str:
        return str(Path.home() / ".ssh" / key_name)

    def resolve_src(self, username: str, host: str, remote_path: str) -> str:
        """Build ``user@host:path`` form expected by rsync."""
        return f"{username}@{host}:{remote_path}"
