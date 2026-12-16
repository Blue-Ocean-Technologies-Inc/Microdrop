# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure unit tests for channel probing, credential checks, and secret isolation."""

# Standard library imports.
import logging
import subprocess
import types
import urllib.error

# Microdrop package imports.
from plugin_access_controller.services.channel_probe import (
    AnonymousProbeOutcome,
    ChannelProbeService,
    repodata_probe_url,
)
from plugin_access_controller.services.credential_provider import (
    AuthCheckOutcome,
    CredentialCheckState,
    PixiCredentialProvider,
    _default_run_subprocess,
)


def test_anonymous_probe_outcomes():
    channel = "https://prefix.dev/org/lab/"

    assert (
        repodata_probe_url(channel) == "https://prefix.dev/org/lab/noarch/repodata.json"
    )

    for status, expected in [
        (200, AnonymousProbeOutcome.PUBLIC),
        (401, AnonymousProbeOutcome.PRIVATE),
        (403, AnonymousProbeOutcome.PRIVATE),
        (404, AnonymousProbeOutcome.NOT_FOUND),
        (500, AnonymousProbeOutcome.TRANSIENT_ERROR),
        (503, AnonymousProbeOutcome.TRANSIENT_ERROR),
    ]:
        probe = ChannelProbeService(anonymous_http_get=lambda _u, _t, s=status: s)

        assert probe.probe_anonymous(channel) is expected

    def raise_network(_url, _timeout):
        raise urllib.error.URLError("offline")

    offline_probe = ChannelProbeService(anonymous_http_get=raise_network)

    assert (
        offline_probe.probe_anonymous(channel) is AnonymousProbeOutcome.TRANSIENT_ERROR
    )


def test_authenticated_check_uses_isolated_cache_and_never_logs_secrets(caplog):
    secret_token = "px_super_secret_token_999"
    seen_calls = []

    def fake_run(args, *, timeout, env=None):
        seen_calls.append((args, env))

        if args[1:3] == ["auth", "token"]:
            return types.SimpleNamespace(
                returncode=0, stdout=f"{secret_token}\n", stderr=""
            )

        assert env is not None and env.get("PIXI_CACHE_DIR")

        return types.SimpleNamespace(
            returncode=1,
            stdout="",
            stderr=(
                "HTTP status client error (401 Unauthorized) "
                f"Authorization: Bearer {secret_token}"
            ),
        )

    provider = PixiCredentialProvider(
        run_subprocess=fake_run,
        pixi_finder=lambda: "/fake/pixi",
    )
    probe = ChannelProbeService(credential_provider=provider)

    with caplog.at_level(logging.DEBUG):
        outcome = probe.probe_authenticated("https://prefix.dev/org/private-lab")

    assert outcome is AuthCheckOutcome.DENIED
    assert len(seen_calls) == 2
    assert secret_token not in caplog.text


def test_authenticated_check_missing_credential_and_timeout():
    def no_token(args, *, timeout, env=None):
        return types.SimpleNamespace(returncode=1, stdout="", stderr="no token")

    provider = PixiCredentialProvider(
        run_subprocess=no_token,
        pixi_finder=lambda: "/fake/pixi",
    )

    assert (
        provider.check_channel_access("https://prefix.dev/org/lab")
        is AuthCheckOutcome.MISSING_CREDENTIAL
    )

    def timeout_on_search(args, *, timeout, env=None):
        if args[1:3] == ["auth", "token"]:
            return types.SimpleNamespace(returncode=0, stdout="tok\n", stderr="")

        raise subprocess.TimeoutExpired(cmd=args, timeout=timeout)

    timeout_provider = PixiCredentialProvider(
        run_subprocess=timeout_on_search,
        pixi_finder=lambda: "/fake/pixi",
    )

    assert (
        timeout_provider.check_channel_access("https://prefix.dev/org/lab")
        is AuthCheckOutcome.TRANSIENT_ERROR
    )


def test_pixi_failures_map_to_could_not_check_and_transient_error():
    missing_pixi = PixiCredentialProvider(pixi_finder=lambda: None)
    assert (
        missing_pixi.check_credential("prefix.dev")
        is CredentialCheckState.COULD_NOT_CHECK
    )
    assert (
        missing_pixi.check_channel_access("https://prefix.dev/org/lab")
        is AuthCheckOutcome.TRANSIENT_ERROR
    )

    def raise_timeout(args, *, timeout, env=None):
        raise subprocess.TimeoutExpired(cmd=args, timeout=timeout)

    timeout_auth = PixiCredentialProvider(
        run_subprocess=raise_timeout,
        pixi_finder=lambda: "/fake/pixi",
    )
    assert (
        timeout_auth.check_credential("prefix.dev")
        is CredentialCheckState.COULD_NOT_CHECK
    )
    assert (
        timeout_auth.check_channel_access("https://prefix.dev/org/lab")
        is AuthCheckOutcome.TRANSIENT_ERROR
    )

    def raise_oserror(args, *, timeout, env=None):
        raise OSError("spawn failed")

    oserror_auth = PixiCredentialProvider(
        run_subprocess=raise_oserror,
        pixi_finder=lambda: "/fake/pixi",
    )
    assert (
        oserror_auth.check_credential("prefix.dev")
        is CredentialCheckState.COULD_NOT_CHECK
    )
    assert (
        oserror_auth.check_channel_access("https://prefix.dev/org/lab")
        is AuthCheckOutcome.TRANSIENT_ERROR
    )


def test_pixi_search_discards_stdout_and_uses_utf8_replace(monkeypatch):
    captured = []

    def fake_subprocess_run(args, **kwargs):
        captured.append((args, kwargs))

        return types.SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(subprocess, "run", fake_subprocess_run)

    _default_run_subprocess(["pixi", "search"], timeout=5.0, discard_stdout=True)

    assert len(captured) == 1
    kwargs = captured[0][1]
    assert kwargs["stdout"] is subprocess.DEVNULL
    assert kwargs["encoding"] == "utf-8"
    assert kwargs["errors"] == "replace"

    discard_flags = []

    def recording_run(args, *, timeout, env=None, discard_stdout=False):
        discard_flags.append((args[1], discard_stdout))

        if args[1:3] == ["auth", "token"]:
            return types.SimpleNamespace(returncode=0, stdout="tok\n", stderr="")

        return types.SimpleNamespace(returncode=0, stdout=None, stderr="")

    provider = PixiCredentialProvider(
        run_subprocess=recording_run,
        pixi_finder=lambda: "/fake/pixi",
    )
    assert (
        provider.check_channel_access("https://prefix.dev/org/lab")
        is AuthCheckOutcome.AUTHORIZED
    )
    assert discard_flags == [("auth", False), ("search", True)]
