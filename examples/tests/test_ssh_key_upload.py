# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The SSH Key Portal uploads the key in its own process: the password is
never published or logged, and no error text contains it."""

# Standard library imports.
import logging
import threading

# Third-party imports.
import paramiko
import pytest

# Enthought library imports.
from apptools.preferences.api import Preferences

# Microdrop package imports.
import ssh_controls_ui.view_model as view_model_module
from ssh_controls_ui import key_upload
from ssh_controls_ui.model import SSHControlModel
from ssh_controls_ui.preferences import SSHControlPreferences
from ssh_controls_ui.view_model import SSHControlViewModel, SSHControlViewModelSignals

# Microdrop utils imports.
from microdrop_utils import paramiko_helpers

PASSWORD = "s3cret-pw"

CONNECTION = {
    "host": "dropbot",
    "port": 22,
    "username": "user",
    "password": PASSWORD,
    "public_key": "ssh-rsa AAAA",
}


class FakeClient:
    closed = False

    def close(self):
        self.closed = True


@pytest.fixture
def client(monkeypatch):
    """A logged-in client whose upload succeeds."""
    client = FakeClient()

    monkeypatch.setattr(
        paramiko_helpers, "get_password_authenticated_client", lambda **kw: client
    )
    monkeypatch.setattr(paramiko_helpers, "upload_public_key", lambda *a: 0)

    return client


def test_upload_succeeds_and_closes_the_client(client):
    succeeded, text = key_upload.upload_key_with_password(**CONNECTION)

    assert succeeded and "authorized on dropbot" in text
    assert client.closed


def test_a_failed_close_keeps_the_outcome(client, monkeypatch):
    def fail():
        raise OSError("transport already gone")

    monkeypatch.setattr(client, "close", fail)

    succeeded, _ = key_upload.upload_key_with_password(**CONNECTION)

    assert succeeded


def test_remote_failure_is_reported(client, monkeypatch):
    monkeypatch.setattr(paramiko_helpers, "upload_public_key", lambda *a: 1)

    succeeded, text = key_upload.upload_key_with_password(**CONNECTION)

    assert not succeeded and text.startswith("The server failed")
    assert client.closed


@pytest.mark.parametrize(
    "error, expected",
    [
        (paramiko.AuthenticationException(PASSWORD), "Authentication Failed"),
        (paramiko.SSHException(f"refused {PASSWORD}"), "refused ***"),
        (OSError("timed out"), "timed out"),
        (ValueError(f"bad value {PASSWORD!r}"), "ValueError"),
    ],
)
def test_errors_never_contain_the_password(monkeypatch, caplog, error, expected):
    def refuse(**kwargs):
        raise error

    monkeypatch.setattr(paramiko_helpers, "get_password_authenticated_client", refuse)

    with caplog.at_level(logging.DEBUG):
        succeeded, text = key_upload.upload_key_with_password(**CONNECTION)

    assert not succeeded and expected in text
    assert PASSWORD not in text and PASSWORD not in caplog.text


@pytest.mark.parametrize("succeeded", [True, False])
def test_portal_uploads_on_a_worker_without_publishing(monkeypatch, succeeded):
    published, uploads, handed_over = [], [], []
    uploaded = threading.Event()

    def fake_upload(**connection):
        uploads.append((connection, threading.current_thread()))

        return succeeded, "outcome"

    def invoke_later(function, *args):
        handed_over.append((function, args))
        uploaded.set()

    monkeypatch.setattr(
        view_model_module, "publish_message", lambda *a, **kw: published.append(a)
    )
    monkeypatch.setattr(view_model_module, "upload_key_with_password", fake_upload)
    monkeypatch.setattr(view_model_module.GUI, "invoke_later", invoke_later)

    signals = SSHControlViewModelSignals()
    view_model = SSHControlViewModel(
        model=SSHControlModel(),
        # Its own empty node, so the saved preferences stay untouched.
        prefs=SSHControlPreferences(
            preferences=Preferences(), host="dropbot", port=22, username="user"
        ),
        view_signals=signals,
    )
    view_model.model.password = PASSWORD
    view_model.model.generated_pub_key = "ssh-rsa AAAA"

    statuses, buttons, boxes = [], [], []
    signals.key_upload_status_text_changed.connect(statuses.append)
    signals.enable_upload_button.connect(buttons.append)
    signals.show_message_box.connect(lambda *box: boxes.append(box))

    view_model.upload_key_command()

    assert uploaded.wait(5)
    [(connection, thread)] = uploads
    assert connection == CONNECTION
    assert thread is not threading.current_thread()
    assert published == []

    # Nothing about the outcome reaches the view before the GUI thread runs it.
    assert boxes == [] and buttons == [False]

    [(show_outcome, args)] = handed_over
    show_outcome(*args)

    assert buttons == [False, True]
    assert statuses[-1].endswith("outcome")
    assert boxes[0][0] == ("info" if succeeded else "error")
