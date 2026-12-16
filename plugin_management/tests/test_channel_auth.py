# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for signing in to a private channel without exposing the token."""

# Standard library imports.
import logging
import subprocess
from pathlib import Path
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import channel_auth, package_installer
from plugin_management.consts import BROWSER_SIGN_IN_TIMEOUT_S
from plugin_management.errors import (
    ChannelAccessError,
    ChannelNotFoundError,
    InstallError,
)

# Microdrop utils imports.
from microdrop_utils.threaded_progress import CancelHandle

LAB = "https://prefix.dev/lab"


class _FakePopen:
    def __init__(self, returncode=0, stdout="", stderr="", *, on_communicate=None):
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr
        self._on_communicate = on_communicate
        self.terminated = False
        self.killed = False
        self.timeout_seen = None

    def poll(self):
        return None if not (self.terminated or self.killed) else self.returncode

    def terminate(self):
        self.terminated = True

    def kill(self):
        self.killed = True

    def communicate(self, timeout=None):
        if timeout is not None:
            self.timeout_seen = timeout

        if self._on_communicate is not None and timeout is not None:
            return self._on_communicate(self, timeout)

        return self._stdout, self._stderr


@pytest.fixture
def fake_pixi(monkeypatch):
    """Record every pixi argv; each call answers ``fake_pixi.result``."""
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))

        return fake_pixi.result

    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(channel_auth.subprocess, "run", run)
    fake_pixi.calls = calls
    fake_pixi.result = SimpleNamespace(returncode=0, stdout="", stderr="")

    return fake_pixi


@pytest.fixture
def fake_popen(monkeypatch):
    """Record every Popen argv; each call returns ``fake_popen.proc``."""
    calls = []

    def popen(argv, **kwargs):
        calls.append((argv, kwargs))

        return fake_popen.proc

    monkeypatch.setattr(package_installer, "pixi_executable", lambda: "pixi")
    monkeypatch.setattr(channel_auth.subprocess, "Popen", popen)
    fake_popen.calls = calls
    fake_popen.proc = _FakePopen()

    return fake_popen


def test_sign_in_passes_the_token_as_one_argv_item(fake_pixi):
    channel_auth.sign_in_to_channel(LAB, "s3cret")

    argv, kwargs = fake_pixi.calls[0]
    assert argv[1:] == ["auth", "login", "prefix.dev", "--token", "s3cret"]
    assert not kwargs.get("shell")


def test_login_failure_never_exposes_the_token(fake_pixi, caplog):
    fake_pixi.result = SimpleNamespace(
        returncode=1, stdout="", stderr="bad token s3cret"
    )

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(InstallError) as excinfo:
            channel_auth.sign_in_to_channel(LAB, "s3cret")

    assert "s3cret" not in str(excinfo.value)
    assert str(excinfo.value) == "pixi auth login for prefix.dev failed (exit 1)"
    assert "bad token" not in caplog.text
    assert "s3cret" not in caplog.text


def test_browser_sign_in_runs_the_oauth_auth_code_flow_with_a_timeout(fake_popen):
    channel_auth.sign_in_to_channel_with_browser(LAB)

    argv, kwargs = fake_popen.calls[0]
    assert argv[1:] == [
        "auth",
        "login",
        "prefix.dev",
        "--oauth",
        "--oauth-flow",
        "auth-code",
    ]
    assert fake_popen.proc.timeout_seen == BROWSER_SIGN_IN_TIMEOUT_S == 120
    assert kwargs["stdin"] == subprocess.DEVNULL and not kwargs.get("shell")


def test_browser_sign_in_failure_raises(fake_popen):
    fake_popen.proc = _FakePopen(returncode=1, stderr="denied")

    with pytest.raises(InstallError, match=r"pixi auth login .*\(exit 1\)") as excinfo:
        channel_auth.sign_in_to_channel_with_browser(LAB)

    assert "denied" not in str(excinfo.value)


def test_browser_sign_in_timeout_kills_and_raises(fake_popen):
    def raise_timeout(proc, timeout):
        raise subprocess.TimeoutExpired(["pixi"], timeout)

    fake_popen.proc = _FakePopen(on_communicate=raise_timeout)

    with pytest.raises(InstallError, match="no answer within"):
        channel_auth.sign_in_to_channel_with_browser(LAB)

    assert fake_popen.proc.killed


def test_browser_sign_in_cancel_terminates_process(fake_popen):
    handle = CancelHandle()

    def cancel_mid_wait(proc, timeout):
        handle.cancel()

        return "", "terminated"

    fake_popen.proc = _FakePopen(returncode=1, on_communicate=cancel_mid_wait)

    assert channel_auth.sign_in_to_channel_with_browser(LAB, cancel=handle) is False
    assert fake_popen.proc.terminated


def test_browser_sign_in_reports_success_when_it_beats_cancel(fake_popen):
    handle = CancelHandle()

    def cancel_as_it_succeeds(proc, timeout):
        handle.cancel()

        return "", ""

    fake_popen.proc = _FakePopen(returncode=0, on_communicate=cancel_as_it_succeeds)

    assert channel_auth.sign_in_to_channel_with_browser(LAB, cancel=handle) is True


def test_browser_sign_in_skips_popen_when_already_cancelled(fake_popen):
    handle = CancelHandle()
    handle.cancel()

    channel_auth.sign_in_to_channel_with_browser(LAB, cancel=handle)

    assert fake_popen.calls == []


def test_sign_out_failure_is_only_a_warning(fake_pixi, caplog):
    fake_pixi.result = SimpleNamespace(returncode=1, stdout="", stderr="no entry")

    with caplog.at_level(logging.WARNING):
        channel_auth.sign_out_of_channel(LAB)

    assert fake_pixi.calls[0][0][1:] == ["auth", "logout", "prefix.dev"]
    assert "pixi auth logout for prefix.dev failed (exit 1)" in caplog.text
    assert "no entry" not in caplog.text


def test_verify_and_sign_in_checks_in_temp_file_before_saving(fake_pixi):
    seen_envs = []

    def fake_search(url, *, env=None):
        seen_envs.append((url, env))

        return [{"name": "lab-plugin"}]

    packages = channel_auth.verify_and_sign_in(LAB, "s3cret", fake_search)

    assert packages == [{"name": "lab-plugin"}]
    assert len(fake_pixi.calls) == 2

    step1_argv, step1_kwargs = fake_pixi.calls[0]
    step3_argv, step3_kwargs = fake_pixi.calls[1]
    temp_auth_file = step1_kwargs["env"][channel_auth.RATTLER_AUTH_FILE_ENV]

    assert step1_argv[1:] == ["auth", "login", "prefix.dev", "--token", "s3cret"]
    assert seen_envs[0][0] == LAB
    assert seen_envs[0][1][channel_auth.RATTLER_AUTH_FILE_ENV] == temp_auth_file
    assert step3_argv[1:] == ["auth", "login", "prefix.dev", "--token", "s3cret"]
    assert step3_kwargs.get("env") is None
    assert not Path(temp_auth_file).parent.exists()


@pytest.mark.parametrize(
    "exc",
    [
        ChannelAccessError("refused", 401),
        ChannelNotFoundError("not found"),
        InstallError("network error"),
    ],
)
def test_verify_and_sign_in_leaves_saved_credential_untouched_on_error(fake_pixi, exc):
    def fake_search(url, *, env=None):
        raise exc

    with pytest.raises(type(exc)):
        channel_auth.verify_and_sign_in(LAB, "s3cret", fake_search)

    assert len(fake_pixi.calls) == 1
    temp_auth_file = fake_pixi.calls[0][1]["env"][channel_auth.RATTLER_AUTH_FILE_ENV]
    assert not Path(temp_auth_file).parent.exists()


def test_verify_and_sign_in_redacts_token_and_temp_path(fake_pixi, caplog):
    leaked_path = []

    def fake_search(url, *, env=None):
        auth_file = env[channel_auth.RATTLER_AUTH_FILE_ENV]
        leaked_path.append(auth_file)
        raise InstallError(f"failed reading {auth_file} with token s3cret")

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(InstallError) as excinfo:
            channel_auth.verify_and_sign_in(LAB, "s3cret", fake_search)

    message = str(excinfo.value)

    assert "s3cret" not in message
    assert leaked_path[0] not in message
    assert str(Path(leaked_path[0]).parent) not in message
    assert "s3cret" not in caplog.text
    assert leaked_path[0] not in caplog.text
