# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Process-wide lock serializing mutations to the pixi environment.

Both background plugin jobs and the in-app launcher/environment update rewrite
``pyproject.toml``, ``pixi.lock``, and the active conda environment. Acquiring
this lock ensures they never overlap.
"""

# Standard library imports.
import threading

_lock = threading.Lock()


def acquire():
    """Acquire the process-wide pixi environment lock, blocking until free."""
    _lock.acquire()


def try_acquire():
    """Acquire the pixi environment lock without blocking.

    Returns True if acquired, False if another operation already holds it.
    """
    return _lock.acquire(blocking=False)


def release():
    """Release the process-wide pixi environment lock."""
    _lock.release()


def is_busy():
    """True while an operation currently holds the pixi environment lock."""
    return _lock.locked()
