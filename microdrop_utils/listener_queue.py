# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""This process's own Dramatiq queue.

Every process on one Redis shares the ``"default"`` queue, so any of them
may take a message put there. The message router fans routed messages out
to each process's listener queue instead, which only that process
consumes; work a process sends to itself belongs there too.
"""

# Standard library imports.
import uuid

#: Prefix of the per-process router listener queues ("_" + uuid4). Only these
#: queues belong to a single session; every other queue is shared.
LISTENER_QUEUE_PREFIX = "_"

#: This process's listener queue. Queue names must start with a letter or
#: underscore, not a digit.
SESSION_LISTENER_QUEUE = LISTENER_QUEUE_PREFIX + str(uuid.uuid4())


def is_other_process(origin):
    """Return True when ``origin``, a message's SESSION_LISTENER_QUEUE, names
    another process.

    A message about one process's local files carries its queue as origin,
    so a process at the other end of a remote join, which cannot open them,
    ignores it. An empty origin names no process: every process acts on it.
    """
    return bool(origin) and origin != SESSION_LISTENER_QUEUE
