# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The ssh service acts only on its own process's requests, and only the
asking process's dialogs act on its replies (a joined portable's MicroDrop
shares the Redis)."""

# Standard library imports.
import json
import subprocess

# Third-party imports.
import pytest

# Microdrop package imports.
import ssh_controls.service as service
from ssh_controls.consts import (
    SSH_KEY_UPLOAD_ERROR,
    SSH_KEYGEN_SUCCESS,
    SYNC_EXPERIMENTS_STARTED,
    SYNC_EXPERIMENTS_SUCCESS,
)
from ssh_controls.service import SSHService
from ssh_controls_ui.replies import own_reply

# Microdrop utils imports.
import microdrop_utils.paramiko_helpers as paramiko_helpers
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

OTHER_PROCESS = "_another_process"

SYNC_REQUEST = {
    "host": "dropbot",
    "port": 22,
    "username": "user",
    "identity_path": "C:\\Users\\user\\.ssh\\id_rsa",
    "src": "user@dropbot:~/Documents/Sci-Bots/Microdrop/Experiments/",
    "dest": "C:\\Users\\user\\Documents\\Sci-Bots\\Microdrop\\Remote-Experiments",
}


@pytest.fixture
def replies(monkeypatch):
    """The (topic, reply) pairs the service publishes."""
    sent = []

    monkeypatch.setattr(
        service,
        "publish_message",
        lambda message, topic, **kw: sent.append((topic, json.loads(message))),
    )

    return sent


class TestOwnReply:
    def test_own_reply_is_returned(self):
        message = json.dumps({"text": "done", "origin": SESSION_LISTENER_QUEUE})

        assert own_reply(message)["text"] == "done"

    def test_another_process_reply_is_none(self):
        assert own_reply(json.dumps({"text": "x", "origin": OTHER_PROCESS})) is None

    def test_reply_without_origin_answers_every_process(self):
        assert own_reply(json.dumps({"text": "x"})) == {"text": "x"}

    def test_plain_text_reply_answers_every_process(self):
        assert own_reply("Authentication Failed.") == {"text": "Authentication Failed."}


class TestKeyGeneration:
    @pytest.fixture
    def keygen_calls(self, monkeypatch):
        calls = []

        def fake_generate(key_name, ssh_dir):
            calls.append((key_name, ssh_dir))

            return "ssh-rsa AAAA", "/k", "/k.pub"

        monkeypatch.setattr(paramiko_helpers, "generate_ssh_keypair", fake_generate)

        return calls

    def _request(self, origin):
        message = json.dumps({"key_name": "k", "ssh_dir": "C:\\x", "origin": origin})
        SSHService._on_generate_keypair_request(None, message)

    def test_another_process_request_is_ignored(self, keygen_calls, replies):
        self._request(OTHER_PROCESS)

        assert keygen_calls == [] and replies == []

    def test_own_request_replies_to_its_origin(self, keygen_calls, replies):
        self._request(SESSION_LISTENER_QUEUE)

        assert keygen_calls == [("k", "C:\\x")]
        assert [(topic, reply["origin"]) for topic, reply in replies] == [
            (SSH_KEYGEN_SUCCESS, SESSION_LISTENER_QUEUE)
        ]


class TestKeyUpload:
    def _request(self, origin):
        config = {
            "host": "dropbot",
            "port": 22,
            "username": "user",
            "password": "pw",
            "generated_pub_key": "",
            "origin": origin,
        }
        SSHService._on_key_upload_request(None, json.dumps(config))

    def test_another_process_request_is_ignored(self, replies):
        self._request(OTHER_PROCESS)

        assert replies == []

    def test_own_request_error_replies_to_its_origin(self, replies):
        self._request(SESSION_LISTENER_QUEUE)

        [(topic, reply)] = replies
        assert topic == SSH_KEY_UPLOAD_ERROR
        assert reply["origin"] == SESSION_LISTENER_QUEUE
        assert own_reply(json.dumps(reply))["text"].startswith("No key")


class TestSyncReplies:
    def test_own_sync_replies_carry_its_origin(self, tmp_path, monkeypatch, replies):
        monkeypatch.setattr(
            service.subprocess,
            "run",
            lambda command, **kw: subprocess.CompletedProcess(command, 0, "", ""),
        )
        monkeypatch.setattr(service, "_ssh_port_reachable", lambda *a: (True, ""))
        monkeypatch.setattr(
            service, "known_hosts_path", lambda: tmp_path / "known_hosts"
        )

        request = {**SYNC_REQUEST, "dest": str(tmp_path / "dest")}
        message = json.dumps({**request, "origin": SESSION_LISTENER_QUEUE})
        SSHService._on_sync_experiments_request(None, message)

        assert [(topic, reply["origin"]) for topic, reply in replies] == [
            (SYNC_EXPERIMENTS_STARTED, SESSION_LISTENER_QUEUE),
            (SYNC_EXPERIMENTS_SUCCESS, SESSION_LISTENER_QUEUE),
        ]
