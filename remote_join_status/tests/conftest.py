# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A fake SSH enrollment helper: the service runs it instead of sudo."""

# Standard library imports.
import json
import subprocess

# Third-party imports.
import pytest

# Microdrop package imports.
from remote_join_status.services.ssh_enrollment_service import SshEnrollmentService

HOST_KEYS = ["ssh-ed25519 SHA256:abc"]
ADDRESSES = ["192.168.1.20"]


class FakeHelper:
    """Answer ``on``/``off``/``status`` like the root helper, recording calls."""

    def __init__(self):
        self.calls = []
        self.enabled = False
        self.remaining_s = None

        #: When set, the next call answers this (returncode, stderr) instead.
        self.failure = None

    def __call__(self, action):
        self.calls.append(action)

        if self.failure is not None:
            returncode, stderr = self.failure
            self.failure = None

            return subprocess.CompletedProcess(action, returncode, "", stderr)

        if action == "on":
            self.enabled, self.remaining_s = True, 600

        elif action == "off":
            self.enabled, self.remaining_s = False, None

        state = {"enabled": self.enabled, "remaining_s": self.remaining_s}

        return subprocess.CompletedProcess(action, 0, json.dumps(state) + "\n", "")


class FakeClock:
    """A monotonic clock the test moves."""

    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now


@pytest.fixture
def helper():
    return FakeHelper()


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def service(tmp_path, helper, clock):
    """A service whose helper is "installed" and answered by ``helper``."""
    helper_path = tmp_path / "microdrop-ssh-enrollment"
    helper_path.write_text("#!/bin/bash\n")

    return SshEnrollmentService(
        runner=helper,
        helper_path=str(helper_path),
        host_keys_reader=lambda: list(HOST_KEYS),
        addresses_reader=lambda: list(ADDRESSES),
        clock=clock,
    )
