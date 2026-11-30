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

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The joined machine's name; empty when this process runs on its own Redis.
_joined_host_name = ""


def set_joined_host(name):
    """Mark this process as joined to ``name``'s running MicroDrop."""
    global _joined_host_name

    _joined_host_name = name


def joined_host_name():
    """Return the joined machine's name, or "" when not joined."""
    return _joined_host_name


def is_joined_remote():
    """Return True when this process joined another machine's MicroDrop."""
    return bool(_joined_host_name)


def skip_app_globals_write_when_joined(what):
    """Return True, logging why, when ``what`` must not reach app_globals.

    Seeding points call it before writing a preference value: a joined
    frontend reads the Pi's values instead of overwriting them.
    """

    if not _joined_host_name:
        return False

    logger.info(f"Joined {_joined_host_name}: not writing {what} to its app_globals")

    return True
