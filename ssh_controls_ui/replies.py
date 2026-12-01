# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The ssh service's replies, kept to the process that asked.

Every process on one Redis gets each reply, a joined portable's own
MicroDrop included; a reply carries the asking process's
SESSION_LISTENER_QUEUE as ``origin`` so only that process's dialogs act.
"""

# Standard library imports.
import json

# Microdrop utils imports.
from microdrop_utils.listener_queue import is_other_process


def own_reply(message):
    """Return the reply ``message`` as a dict, or None when it answers another
    process's request.

    A reply that is not a JSON object, from a service older than ``origin``,
    is returned as ``{"text": message}`` and answers every process.
    """

    try:
        reply = json.loads(message)

    except ValueError:
        reply = None

    if not isinstance(reply, dict):
        return {"text": str(message)}

    if is_other_process(reply.get("origin", "")):
        return None

    return reply
