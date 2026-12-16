# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A view of the DropBot proxy that a safety stop can close mid-test."""


class SelfTestStopped(RuntimeError):
    """The running test was cut short by a safety stop."""


class StoppableProxy:
    """Passes every access to the proxy until ``stop`` is set, then raises.

    The driver's tests have no stop of their own, and each voltage they set
    switches the high voltage on again. Their state restore goes through this
    view as well, so a stopped test cannot switch it back on either.
    """

    def __init__(self, proxy, stop):
        object.__setattr__(self, "_proxy", proxy)
        object.__setattr__(self, "_stop", stop)

    def __getattr__(self, name):
        self._raise_if_stopped()

        return getattr(self._proxy, name)

    def __setattr__(self, name, value):
        self._raise_if_stopped()
        setattr(self._proxy, name, value)

    def _raise_if_stopped(self):
        if self._stop.is_set():
            raise SelfTestStopped("stopped before the test ended")
