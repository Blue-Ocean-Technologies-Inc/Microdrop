# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Filesystem locations for plugin management.

Provides helpers for the app-data cache that stores the last-fetched channel
package index, and for the file holding the user's added channels."""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.etsconfig.api import ETSConfig


def _application_home():
    """ETSConfig.application_home as a Path, created if missing."""
    home = Path(ETSConfig.application_home)
    home.mkdir(parents=True, exist_ok=True)

    return home


def plugin_index_file() -> Path:
    """App-data file caching the last fetched channel package list (JSON).
    Lives under ETSConfig.application_home; the dir is created if missing."""
    return _application_home() / "plugin_index.json"


def plugin_channels_file() -> Path:
    """The added channels' own preferences file. Not ``preferences.ini``:
    every frontend and backend process saves its start-time copy of that
    file when it stops, which would undo a channel added meanwhile."""
    return _application_home() / "plugin_channels.ini"
