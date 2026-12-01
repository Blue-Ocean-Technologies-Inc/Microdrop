# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Warnings about a device file's content, which every reload of that file
(a mirrored load on a joined GUI included) would otherwise repeat."""

# Standard library imports.
import threading

_warned_lock = threading.Lock()
_warned = set()


def warn_once_per_device(logger, device_path, message):
    """``logger.warning`` the first time ``message`` comes up for
    ``device_path`` in this process; ``logger.debug`` on every repeat."""
    state_key = (logger.name, str(device_path), message)

    with _warned_lock:
        first_time = state_key not in _warned
        _warned.add(state_key)

    log = logger.warning if first_time else logger.debug

    # stacklevel=2: attribute the record to the caller, not this helper.
    log(message, stacklevel=2)
