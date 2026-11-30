# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Whether this process joined another machine's running MicroDrop.

A joined frontend mirrors a portable DropBot's own MicroDrop over the Pi's
Redis: it shows and drives what runs there, but never writes this
computer's preference values into the Pi's app_globals. The launch sets the
flag before any plugin module is imported; the places that seed
preferences into app_globals check it.
"""

# Enthought library imports.
from traits.api import HasTraits, Int, Str

# Microdrop utils imports.
from microdrop_utils.remote_join_keys import now_text

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class JoinedRemote(HasTraits):
    """The portable DropBot this process joined, as the join recorded it."""

    #: The saved connection's name for the Pi.
    name = Str()

    #: The Pi's host name or address.
    host = Str()

    #: The ssh forward's port on this computer's loopback.
    local_port = Int()

    #: ``git describe`` of this computer's and of the Pi's MicroDrop; ""
    #: when git could not say.
    local_version = Str()
    remote_version = Str()

    #: When the join started, as the join lease's ``since`` reads.
    since = Str()


#: The joined machine; None when this process runs on its own Redis.
_joined_remote = None


def set_joined_host(name, host="", local_port=0, local_version="", remote_version=""):
    """Mark this process as joined to ``name``'s running MicroDrop."""
    global _joined_remote

    _joined_remote = JoinedRemote(
        name=name,
        host=host,
        local_port=local_port,
        local_version=local_version,
        remote_version=remote_version,
        since=now_text(),
    )


def joined_remote():
    """Return the joined machine's JoinedRemote, or None when not joined."""
    return _joined_remote


def joined_host_name():
    """Return the joined machine's name, or "" when not joined."""
    return "" if _joined_remote is None else _joined_remote.name


def is_joined_remote():
    """Return True when this process joined another machine's MicroDrop."""
    return _joined_remote is not None


def skip_app_globals_write_when_joined(what):
    """Return True, logging why, when ``what`` must not reach app_globals.

    Seeding points call it before writing a preference value: a joined
    frontend reads the Pi's values instead of overwriting them.
    """

    if _joined_remote is None:
        return False

    logger.info(f"Joined {_joined_remote.name}: not writing {what} to its app_globals")

    return True
