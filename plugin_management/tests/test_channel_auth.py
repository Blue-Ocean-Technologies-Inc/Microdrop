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
from types import SimpleNamespace

# Third-party imports.
import pytest

# Microdrop package imports.
from plugin_management import channel_auth, package_installer
from plugin_management.consts import BROWSER_SIGN_IN_TIMEOUT_S

LAB = "https://prefix.dev/lab"


@pytest.fixture
def fake_pixi(monkeypatch):
    """Record every pixi argv; each call answers ``fake_pixi.result``."""
    calls = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))

        return fake_pixi.result

    monkeypatch.setattr(package_installer, "_pixi_executable", lambda: "pixi")
    monkeypatch.setattr(channel_auth.subprocess, "run", run)
    fake_pixi.calls = calls
    fake_pixi.result = SimpleNamespace(returncode=0, stdout="", stderr="")

    return fake_pixi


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
        with pytest.raises(package_installer.InstallError) as excinfo:
            channel_auth.sign_in_to_channel(LAB, "s3cret")

    assert "s3cret" not in str(excinfo.value)
    assert channel_auth.REDACTED in str(excinfo.value)
    assert "s3cret" not in caplog.text


def test_browser_sign_in_runs_the_oauth_auth_code_flow_with_a_timeout(fake_pixi):
    channel_auth.sign_in_to_channel_with_browser(LAB)

    argv, kwargs = fake_pixi.calls[0]
    assert argv[1:] == [
        "auth",
        "login",
        "prefix.dev",
        "--oauth",
        "--oauth-flow",
        "auth-code",
    ]
    assert kwargs["timeout"] == BROWSER_SIGN_IN_TIMEOUT_S == 120
    assert kwargs["stdin"] == subprocess.DEVNULL and not kwargs.get("shell")


def test_browser_sign_in_failure_raises(fake_pixi):
    fake_pixi.result = SimpleNamespace(returncode=1, stdout="", stderr="denied")

    with pytest.raises(package_installer.InstallError, match="denied"):
        channel_auth.sign_in_to_channel_with_browser(LAB)


def test_browser_sign_in_timeout_raises(monkeypatch):
    def run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    monkeypatch.setattr(package_installer, "_pixi_executable", lambda: "pixi")
    monkeypatch.setattr(channel_auth.subprocess, "run", run)

    with pytest.raises(package_installer.InstallError, match="no answer within"):
        channel_auth.sign_in_to_channel_with_browser(LAB)


def test_sign_out_failure_is_only_a_warning(fake_pixi, caplog):
    fake_pixi.result = SimpleNamespace(returncode=1, stdout="", stderr="no entry")

    with caplog.at_level(logging.WARNING):
        channel_auth.sign_out_of_channel(LAB)

    assert fake_pixi.calls[0][0][1:] == ["auth", "logout", "prefix.dev"]
    assert "no entry" in caplog.text
