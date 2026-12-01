# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for ssh_controls.models — ExperimentsSyncRequest validation."""

# Standard library imports.
import json
import subprocess

# Third-party imports.
import pytest
from pydantic import ValidationError

# Microdrop package imports.
from ssh_controls.models import ExperimentsSyncRequest, ExperimentsSyncRequestPublisher

VALID_PAYLOAD = {
    "host": "192.168.1.10",
    "port": 22,
    "username": "dropbot",
    "identity_path": "/home/user/.ssh/id_rsa_microdrop",
    "src": "dropbot@192.168.1.10:~/Documents/Sci-Bots/Microdrop/Experiments/",
    "dest": "/home/user/.microdrop/Remote-Experiments",
}


class TestExperimentsSyncRequest:
    def test_valid_payload_parses(self):
        model = ExperimentsSyncRequest.model_validate(VALID_PAYLOAD)
        assert model.host == "192.168.1.10"
        assert model.port == 22
        assert model.username == "dropbot"

    def test_missing_host_rejected(self):
        payload = dict(VALID_PAYLOAD)
        del payload["host"]
        with pytest.raises(ValidationError):
            ExperimentsSyncRequest.model_validate(payload)

    def test_missing_port_rejected(self):
        payload = dict(VALID_PAYLOAD)
        del payload["port"]
        with pytest.raises(ValidationError):
            ExperimentsSyncRequest.model_validate(payload)

    def test_missing_identity_path_rejected(self):
        payload = dict(VALID_PAYLOAD)
        del payload["identity_path"]
        with pytest.raises(ValidationError):
            ExperimentsSyncRequest.model_validate(payload)

    def test_missing_src_rejected(self):
        payload = dict(VALID_PAYLOAD)
        del payload["src"]
        with pytest.raises(ValidationError):
            ExperimentsSyncRequest.model_validate(payload)

    def test_missing_dest_rejected(self):
        payload = dict(VALID_PAYLOAD)
        del payload["dest"]
        with pytest.raises(ValidationError):
            ExperimentsSyncRequest.model_validate(payload)

    def test_non_int_port_rejected(self):
        payload = dict(VALID_PAYLOAD)
        payload["port"] = "not-a-number"
        with pytest.raises(ValidationError):
            ExperimentsSyncRequest.model_validate(payload)

    def test_json_round_trip(self):
        model = ExperimentsSyncRequest.model_validate(VALID_PAYLOAD)
        as_json = model.model_dump_json()
        restored = ExperimentsSyncRequest.model_validate_json(as_json)
        assert restored == model


class TestExperimentsSyncRequestPublisher:
    def test_publisher_subclass_has_validator(self):
        # validator_class is a Traits Type trait — its default is only
        # visible on an instance, not the class (Traits swallows
        # class-level trait defaults; same trap as Envisage's Plugin.id).
        publisher = ExperimentsSyncRequestPublisher(
            topic="ssh_service/request/sync_experiments"
        )
        assert publisher.validator_class is ExperimentsSyncRequest

    def test_publish_sends_validated_json(self, monkeypatch):
        """Publisher.publish should validate the payload and route it
        through publish_message."""
        captured = {}

        def fake_publish_message(message, topic, **kwargs):
            captured["message"] = message
            captured["topic"] = topic

        # Patch the symbol inside the module that publish() actually calls
        import microdrop_utils.dramatiq_pub_sub_helpers as pub_sub

        monkeypatch.setattr(pub_sub, "publish_message", fake_publish_message)

        publisher = ExperimentsSyncRequestPublisher(
            topic="ssh_service/request/sync_experiments"
        )
        publisher.publish(**VALID_PAYLOAD)

        assert captured["topic"] == "ssh_service/request/sync_experiments"
        parsed = json.loads(captured["message"])
        assert parsed["host"] == VALID_PAYLOAD["host"]
        assert parsed["port"] == VALID_PAYLOAD["port"]
        assert parsed["identity_path"] == VALID_PAYLOAD["identity_path"]

    def test_publish_raises_on_invalid_payload(self):
        publisher = ExperimentsSyncRequestPublisher(
            topic="ssh_service/request/sync_experiments"
        )
        with pytest.raises(ValidationError):
            publisher.publish(
                host="192.168.1.10",
                port="not-a-number",
                username="u",
                identity_path="/p",
                src="s",
                dest="d",
            )


class TestSyncRequestOrigin:
    """Every process on the Redis gets a sync request, a joined portable's own
    MicroDrop included; only the asking one may run rsync with its paths."""

    def test_origin_defaults_to_every_process(self):
        assert ExperimentsSyncRequest.model_validate(VALID_PAYLOAD).origin == ""

    def test_publish_carries_origin(self, monkeypatch):
        import microdrop_utils.dramatiq_pub_sub_helpers as pub_sub

        sent = []
        monkeypatch.setattr(
            pub_sub,
            "publish_message",
            lambda message, topic, **kw: sent.append(message),
        )

        ExperimentsSyncRequestPublisher(topic="sync").publish(
            **VALID_PAYLOAD, origin="_asker"
        )

        assert json.loads(sent[0])["origin"] == "_asker"

    @pytest.fixture
    def rsync_calls(self, tmp_path, monkeypatch):
        import ssh_controls.service as service

        from microdrop_utils import file_sync_helpers

        calls = []

        def fake_run(command, **kwargs):
            calls.append((command, kwargs))

            return subprocess.CompletedProcess(command, 0, "", "")

        monkeypatch.setattr(file_sync_helpers, "rsync_version", lambda rsync: (3, 2, 7))
        monkeypatch.setattr(service.subprocess, "run", fake_run)
        monkeypatch.setattr(service, "_ssh_port_reachable", lambda *a: (True, ""))
        monkeypatch.setattr(service, "publish_message", lambda *a, **kw: None)
        monkeypatch.setattr(
            service, "known_hosts_path", lambda: tmp_path / "known_hosts"
        )

        return calls

    def _request(self, origin, dest):
        from ssh_controls.service import SSHService

        payload = {**VALID_PAYLOAD, "dest": str(dest)}
        message = ExperimentsSyncRequest(**payload, origin=origin)
        SSHService._on_sync_experiments_request(None, message.model_dump_json())

    def test_another_process_request_runs_no_rsync(self, tmp_path, rsync_calls):
        self._request("_another_process", tmp_path / "dest")

        assert rsync_calls == []

    def test_own_request_runs_rsync_with_its_paths(self, tmp_path, rsync_calls):
        from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

        dest = tmp_path / "dest"

        self._request(SESSION_LISTENER_QUEUE, dest)

        [(command, kwargs)] = rsync_calls
        assert command[-2:] == [
            "dropbot@192.168.1.10:Documents/Sci-Bots/Microdrop/Experiments/",
            ".",
        ]
        assert kwargs["cwd"] == str(dest)
