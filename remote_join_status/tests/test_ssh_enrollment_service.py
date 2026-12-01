# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The enrollment service against a fake helper, one poll at a time."""

# Standard library imports.
import base64
import hashlib
import subprocess

# Third-party imports.
import pytest

# Microdrop package imports.
from remote_join_status.consts import SSH_ENROLLMENT_POLL_INTERVAL_S
from remote_join_status.services.ssh_enrollment_service import (
    TIMEOUT_ERROR,
    host_key_fingerprint_lines,
    parse_helper_output,
    run_helper,
)

# Local imports.
from .conftest import ADDRESSES, HOST_KEYS

ED25519_BLOB = b"\x00\x00\x00\x0bssh-ed25519" + bytes(range(36))
RSA_BLOB = b"\x00\x00\x00\x07ssh-rsa" + bytes(range(64))


def write_public_key(path, key_type, blob):
    path.write_text(f"{key_type} {base64.b64encode(blob).decode()} root@dropbot\n")

    return path


def expected_fingerprint(blob):
    digest = hashlib.sha256(blob).digest()

    return f"SHA256:{base64.b64encode(digest).decode().rstrip('=')}"


# --- Host keys and the helper's answer -----------------------------------------


def test_fingerprints_match_ssh_keygen_with_ed25519_first(tmp_path):
    rsa = write_public_key(tmp_path / "ssh_host_rsa_key.pub", "ssh-rsa", RSA_BLOB)
    ed25519 = write_public_key(
        tmp_path / "ssh_host_ed25519_key.pub", "ssh-ed25519", ED25519_BLOB
    )
    broken = tmp_path / "ssh_host_broken_key.pub"
    broken.write_text("ssh-dss not-base64!\n")

    lines = host_key_fingerprint_lines([rsa, broken, ed25519, tmp_path / "missing"])

    assert lines == [
        f"ssh-ed25519 {expected_fingerprint(ED25519_BLOB)}",
        f"ssh-rsa {expected_fingerprint(RSA_BLOB)}",
    ]


def test_parse_helper_output():
    assert parse_helper_output('{"enabled": true, "remaining_s": 597}\n') == (
        True,
        597,
    )
    assert parse_helper_output('{"enabled": false, "remaining_s": null}') == (
        False,
        None,
    )


@pytest.mark.parametrize(
    "stdout", ["", "not json", '{"enabled": "yes", "remaining_s": null}']
)
def test_parse_helper_output_rejects_anything_else(stdout):
    with pytest.raises((ValueError, KeyError, IndexError)):
        parse_helper_output(stdout)


# --- One helper call -------------------------------------------------------------


def test_missing_helper_is_unavailable_without_asking_sudo(service, helper):
    service.helper_path = "/nonexistent/microdrop-ssh-enrollment"

    status = service.call_helper("status")

    assert not status.available
    assert helper.calls == []


def test_sudo_refusal_is_unavailable(service, helper):
    helper.failure = (1, "sudo: a password is required\n")

    status = service.call_helper("status")

    assert not status.available
    assert not status.error


def test_helper_failure_is_an_error(service, helper):
    helper.failure = (1, "sshd -t output\nmicrodrop-ssh-enrollment: sshd -t rejected\n")

    status = service.call_helper("on")

    assert status.available
    assert status.error == "microdrop-ssh-enrollment: sshd -t rejected"


def test_sudo_warning_before_a_helper_failure_is_the_helper_failing(service, helper):
    helper.failure = (
        1,
        "sudo: unable to resolve host dropbot: Name or service not known\n"
        "microdrop-ssh-enrollment: sshd -t rejected\n",
    )

    status = service.call_helper("on")

    assert status.available
    assert status.error == "microdrop-ssh-enrollment: sshd -t rejected"


def test_sudo_warning_beside_the_helpers_answer_is_ignored(service):
    def answer_with_warning(action):
        return subprocess.CompletedProcess(
            action,
            0,
            '{"enabled": true, "remaining_s": 600}\n',
            "sudo: unable to resolve host dropbot: Name or service not known\n",
        )

    service.runner = answer_with_warning

    status = service.call_helper("status")

    assert status.available and status.state_known and not status.error
    assert status.enabled and status.remaining_s == 600


def time_out(action):
    raise subprocess.TimeoutExpired(action, 30)


def test_helper_timeout_is_an_error(service):
    service.runner = time_out

    status = service.call_helper("status")

    assert status.available and not status.state_known
    assert status.error == TIMEOUT_ERROR


def test_timeout_hidden_by_a_refused_kill_is_still_a_timeout(monkeypatch):
    def run_and_fail_to_kill_sudo(*args, **kwargs):
        try:
            raise subprocess.TimeoutExpired(args[0], 30)

        except subprocess.TimeoutExpired:
            raise PermissionError(1, "Operation not permitted")

    monkeypatch.setattr(subprocess, "run", run_and_fail_to_kill_sudo)

    with pytest.raises(subprocess.TimeoutExpired):
        run_helper("status")


def test_other_permission_errors_are_not_timeouts(monkeypatch):
    def refuse(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(subprocess, "run", refuse)

    with pytest.raises(PermissionError):
        run_helper("status")


# --- Polls -------------------------------------------------------------------------


def test_first_poll_reads_the_state_then_sleeps_while_off(service, helper):
    status = service.poll_once()

    assert status.available and not status.enabled
    assert status.host_keys == [] and status.addresses == []
    assert service.poll_once() is None
    assert helper.calls == ["status"]


def test_refresh_reads_the_state_again(service, helper):
    service.poll_once()

    service.request_refresh()

    assert service.poll_once() is not None
    assert helper.calls == ["status", "status"]


def test_turning_on_answers_with_keys_addresses_and_generation(service, helper):
    service.poll_once()

    service.request_change("on")
    status = service.poll_once()

    assert helper.calls == ["status", "on"]
    assert status.enabled and status.remaining_s == 600
    assert status.host_keys == HOST_KEYS and status.addresses == ADDRESSES
    assert status.generation == service.generation == 1


def test_while_on_the_state_is_read_every_interval(service, helper, clock):
    service.request_change("on")
    service.poll_once()

    clock.now += SSH_ENROLLMENT_POLL_INTERVAL_S - 1
    assert service.poll_once() is None

    clock.now += 1
    assert service.poll_once() is not None
    assert helper.calls == ["on", "status"]


def test_failed_change_reports_the_state_with_why(service, helper):
    helper.failure = (1, "microdrop-ssh-enrollment: sshd -t rejected\n")

    service.request_change("on")
    status = service.poll_once()

    assert helper.calls == ["on", "status"]
    assert not status.enabled
    assert status.error == "microdrop-ssh-enrollment: sshd -t rejected"


def test_failed_read_while_on_keeps_polling_without_a_state(service, helper, clock):
    service.request_change("on")
    service.poll_once()

    clock.now += SSH_ENROLLMENT_POLL_INTERVAL_S
    service.runner = time_out
    status = service.poll_once()

    assert not status.state_known and status.error == TIMEOUT_ERROR
    assert status.host_keys == []

    clock.now += SSH_ENROLLMENT_POLL_INTERVAL_S - 1
    assert service.poll_once() is None

    clock.now += 1
    service.runner = helper
    status = service.poll_once()

    assert status.state_known and status.enabled
    assert helper.calls == ["on", "status"]


def test_failed_off_without_a_state_says_why(service, helper):
    service.request_change("on")
    service.poll_once()

    service.runner = time_out
    service.request_change("off")
    status = service.poll_once()

    assert not status.state_known and status.error == TIMEOUT_ERROR
