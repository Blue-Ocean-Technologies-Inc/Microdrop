# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Sync Remote Experiments runs rsync over ssh with MicroDrop's own key and
known_hosts, and answers by rsync's exit code alone."""

# Standard library imports.
import json
import subprocess

# Third-party imports.
import pytest

# Microdrop package imports.
import ssh_controls.service as service
from ssh_controls.consts import (
    SYNC_EXPERIMENTS_ERROR,
    SYNC_EXPERIMENTS_STARTED,
    SYNC_EXPERIMENTS_SUCCESS,
)
from ssh_controls.experiments_sync import (
    SYNC_STALL_TIMEOUT_S,
    sync_command,
    sync_reply,
)
from ssh_controls.models import ExperimentsSyncRequest
from ssh_controls.service import SSHService

# Microdrop utils imports.
import microdrop_utils.file_sync_helpers as file_sync_helpers
from microdrop_utils.listener_queue import SESSION_LISTENER_QUEUE

HOST_KEY_CHANGED = (
    "@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@@\n"
    "@    WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!     @\n"
    "Host key verification failed.\n"
    "rsync: connection unexpectedly closed (0 bytes received so far) [Receiver]\n"
)


MISSING_SOURCE = (
    'rsync: [sender] link_stat "/home/pi/Documents/Sci-Bots/Microdrop/'
    'Experiments/" failed: No such file or directory (2)\n'
    "rsync error: some files/attrs were not transferred (see previous errors) "
    "(code 23)\n"
)


@pytest.fixture(autouse=True)
def rsync_3(monkeypatch):
    """Answer rsync's version without running it: the tests stub
    subprocess.run, which the version check goes through."""
    monkeypatch.setattr(file_sync_helpers, "rsync_version", lambda rsync: (3, 2, 7))


def _request(tmp_path, **fields):
    return ExperimentsSyncRequest(
        **{
            "host": "dropbot",
            "port": 22,
            "username": "pi",
            "identity_path": str(tmp_path / "id_rsa"),
            "src": "pi@dropbot:~/Documents/Sci-Bots/Microdrop/Experiments/",
            "dest": str(tmp_path / "Remote-Experiments" / "dropbot"),
            "origin": SESSION_LISTENER_QUEUE,
            **fields,
        }
    )


def _remote_shell(command):
    return command[command.index("--rsh") + 1]


class TestSyncCommand:
    def test_unknown_host_key_is_trusted_on_first_use(self, tmp_path):
        known_hosts = tmp_path / "known_hosts"

        command = sync_command(_request(tmp_path), known_hosts)
        shell = _remote_shell(command)

        assert "'StrictHostKeyChecking=accept-new'" in shell
        assert f"'UserKnownHostsFile={known_hosts.as_posix()}'" in shell
        assert "'GlobalKnownHostsFile=none'" in shell
        assert "'-F' 'none'" in shell
        assert f"'-i' '{(tmp_path / 'id_rsa').as_posix()}'" in shell
        assert "'LogLevel=ERROR'" in shell

    def test_pinned_host_key_must_match(self, tmp_path):
        known_hosts = tmp_path / "known_hosts"
        known_hosts.write_text("dropbot ssh-ed25519 AAAA\n", encoding="utf-8")

        shell = _remote_shell(sync_command(_request(tmp_path), known_hosts))

        assert "'StrictHostKeyChecking=yes'" in shell

    def test_copies_the_home_relative_source_into_the_working_directory(self, tmp_path):
        command = sync_command(_request(tmp_path), tmp_path / "known_hosts")

        assert command[-3:] == [
            "--",
            "pi@dropbot:Documents/Sci-Bots/Microdrop/Experiments/",
            ".",
        ]
        assert f"--timeout={SYNC_STALL_TIMEOUT_S}" in command
        assert "--delete" not in command


class TestSyncReply:
    def test_exit_zero_is_success_whatever_was_printed(self, tmp_path):
        topic, reply = sync_reply(
            _request(tmp_path), 0, "Could not create directory '/home/x/.ssh'\n"
        )

        assert topic == SYNC_EXPERIMENTS_SUCCESS
        assert "level" not in reply

    @pytest.mark.parametrize("returncode", [23, 24])
    def test_partial_copy_is_a_success_warning_with_the_count(
        self, tmp_path, returncode
    ):
        stderr = (
            'rsync: [sender] send_files failed to open "/e/a.png": Permission denied\n'
            'file has vanished: "/e/b.png"\n'
            "rsync error: some files/attrs were not transferred (code 23)\n"
        )

        topic, reply = sync_reply(_request(tmp_path), returncode, stderr)

        assert topic == SYNC_EXPERIMENTS_SUCCESS
        assert reply["level"] == "warning"
        assert "2 file(s)" in reply["message"]

    def test_missing_source_folder_is_an_error_naming_it(self, tmp_path):
        topic, reply = sync_reply(_request(tmp_path), 23, MISSING_SOURCE)

        assert topic == SYNC_EXPERIMENTS_ERROR
        assert reply["title"] == "Remote folder not found"
        assert (
            "The remote folder ~/Documents/Sci-Bots/Microdrop/Experiments/ "
            "doesn't exist on dropbot"
        ) in reply["text"]

    def test_missing_absolute_source_folder_is_an_error(self, tmp_path):
        stderr = 'rsync: change_dir "/srv/exp" failed: No such file or directory (2)'
        request = _request(tmp_path, src="pi@dropbot:/srv/exp/")

        topic, reply = sync_reply(request, 23, stderr)

        assert topic == SYNC_EXPERIMENTS_ERROR
        assert "/srv/exp/ doesn't exist on dropbot" in reply["text"]

    def test_stalled_run_says_so_and_that_sync_resumes(self, tmp_path):
        topic, reply = sync_reply(
            _request(tmp_path), 30, "rsync error: timeout in data send/receive"
        )

        assert topic == SYNC_EXPERIMENTS_ERROR
        assert reply["title"] == "Sync stalled"
        assert "Sync again to resume" in reply["text"]

    def test_changed_host_key_is_refused_by_name(self, tmp_path):
        topic, reply = sync_reply(_request(tmp_path), 255, HOST_KEY_CHANGED)

        assert topic == SYNC_EXPERIMENTS_ERROR
        assert reply["title"] == "The instrument's identity changed"

    def test_other_failure_quotes_rsync(self, tmp_path):
        topic, reply = sync_reply(
            _request(tmp_path), 12, "rsync error: protocol data stream (code 12)\n"
        )

        assert topic == SYNC_EXPERIMENTS_ERROR
        assert reply["title"] == "rsync exit 12"
        assert "protocol data stream" in reply["text"]


class TestSyncRun:
    @pytest.fixture
    def replies(self, monkeypatch):
        sent = []

        monkeypatch.setattr(
            service,
            "publish_message",
            lambda message, topic, **kw: sent.append((topic, json.loads(message))),
        )
        monkeypatch.setattr(service, "_ssh_port_reachable", lambda *a: (True, ""))

        return sent

    @pytest.fixture
    def known_hosts(self, tmp_path, monkeypatch):
        path = tmp_path / "remote_connections" / "known_hosts"
        monkeypatch.setattr(service, "known_hosts_path", lambda: path)

        return path

    def _stub_rsync(self, monkeypatch, returncode, stderr=""):
        runs = []

        def fake_run(command, **kwargs):
            runs.append((command, kwargs))

            return subprocess.CompletedProcess(command, returncode, "", stderr)

        monkeypatch.setattr(service.subprocess, "run", fake_run)

        return runs

    def _sync(self, request):
        SSHService._on_sync_experiments_request(None, request.model_dump_json())

    def test_runs_in_the_destination_it_made(
        self, tmp_path, monkeypatch, replies, known_hosts
    ):
        runs = self._stub_rsync(monkeypatch, 0)
        request = _request(tmp_path)

        self._sync(request)

        [(command, kwargs)] = runs
        assert kwargs["cwd"] == request.dest
        assert (tmp_path / "Remote-Experiments" / "dropbot").is_dir()
        assert known_hosts.parent.is_dir()
        assert [topic for topic, _ in replies] == [
            SYNC_EXPERIMENTS_STARTED,
            SYNC_EXPERIMENTS_SUCCESS,
        ]

    def test_failure_is_an_error_reply(
        self, tmp_path, monkeypatch, replies, known_hosts
    ):
        self._stub_rsync(monkeypatch, 255, HOST_KEY_CHANGED)

        self._sync(_request(tmp_path))

        assert [topic for topic, _ in replies] == [
            SYNC_EXPERIMENTS_STARTED,
            SYNC_EXPERIMENTS_ERROR,
        ]

    def test_source_on_another_login_is_refused_before_rsync(
        self, tmp_path, monkeypatch, replies, known_hosts
    ):
        runs = self._stub_rsync(monkeypatch, 0)

        self._sync(_request(tmp_path, src="root@elsewhere:/"))

        assert runs == []
        assert [topic for topic, _ in replies] == [SYNC_EXPERIMENTS_ERROR]

    @pytest.mark.parametrize(
        "fields",
        [
            {"src": "pi@dropbot:~pi/Experiments/"},
            {"src": "pi@dropbot:$DATA/Experiments/"},
            {"host": "-oProxyCommand=x", "src": "pi@-oProxyCommand=x:~/"},
        ],
    )
    def test_request_rsync_cannot_run_safely_is_refused_before_rsync(
        self, tmp_path, monkeypatch, replies, known_hosts, fields
    ):
        runs = self._stub_rsync(monkeypatch, 0)

        self._sync(_request(tmp_path, **fields))

        assert runs == []
        assert [topic for topic, _ in replies] == [SYNC_EXPERIMENTS_ERROR]

    def test_run_past_its_limit_says_sync_resumes(
        self, tmp_path, monkeypatch, replies, known_hosts
    ):
        def slow_run(command, **kwargs):
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])

        monkeypatch.setattr(service.subprocess, "run", slow_run)

        self._sync(_request(tmp_path))

        [_, (topic, reply)] = replies
        assert topic == SYNC_EXPERIMENTS_ERROR
        assert reply["title"] == "Sync stopped"
        assert "Sync again to resume" in reply["text"]
