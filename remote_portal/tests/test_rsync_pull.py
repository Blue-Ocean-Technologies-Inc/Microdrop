# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The rsync pull from a joined Pi, with rsync itself stubbed: which files
it reports here, a partial run, a failed one, a stopped one, and paths
refused before it runs."""

# Standard library imports.
import threading

# Third-party imports.
import pytest

# Microdrop utils imports.
import microdrop_utils.file_sync_helpers as file_sync_helpers
from microdrop_utils.file_sync_helpers import rsync_over_ssh
from microdrop_utils.remote_join import RemoteFileTransferError

# Local imports.
from .. import rsync_pull as rsync_pull_module
from ..rsync_pull import pulled_files, rsync_pull

#: ``-ii`` output of a pull: two folders, one file copied, one already here.
ITEMIZED_OUTPUT = """\
cd+++++++++ exp/
cd+++++++++ exp/captures/
>f+++++++++ exp/captures/a.png
.f          exp/captures/b png.png
"""

RELATIVE_PATHS = ["exp/captures/a.png", "exp/captures/b png.png", "exp/gone.png"]


def _stub_rsync(
    monkeypatch, returncode, stdout=ITEMIZED_OUTPUT, stderr="", copies=(), hangs=False
):
    """Replace rsync with a process that writes ``copies`` (relative paths)
    under its working directory and exits ``returncode``; one that
    ``hangs`` runs until terminated. Return the ``(command, kwargs)`` of
    each start, with the ``input`` it was given."""
    calls = []

    class _Rsync:
        def __init__(self, command, **kwargs):
            calls.append((command, kwargs))
            self.cwd = kwargs["cwd"]
            self.returncode = None
            self.terminated = threading.Event()

        def communicate(self, input):
            calls[-1][1]["input"] = input

            if hangs:
                self.terminated.wait(5)
                self.returncode = -15

                return b"", b""

            for relative_path in copies:
                (self.cwd / relative_path).write_bytes(b"copied")

            self.returncode = returncode

            return stdout.encode(), stderr.encode()

        def terminate(self):
            self.terminated.set()

        def kill(self):
            self.terminated.set()

    monkeypatch.setattr(rsync_pull_module.subprocess, "Popen", _Rsync)
    # Its version is asked through Popen too, which would be the stub.
    monkeypatch.setattr(file_sync_helpers, "rsync_version", lambda rsync: (3, 2, 7))

    return calls


def test_itemized_files_are_the_ones_listed():
    assert pulled_files(ITEMIZED_OUTPUT) == {
        "exp/captures/a.png",
        "exp/captures/b png.png",
    }


def test_partial_run_returns_what_it_copied(tmp_path, monkeypatch):
    calls = _stub_rsync(
        monkeypatch,
        23,
        stderr='link_stat "/home/pi/Experiments/exp/gone.png" failed',
        copies=RELATIVE_PATHS[:2],
    )

    copied = rsync_pull(
        "pi@dropbot", [], "/home/pi/Experiments", RELATIVE_PATHS, tmp_path
    )

    command, kwargs = calls[0]

    assert copied == RELATIVE_PATHS[:2]
    assert kwargs["cwd"] == tmp_path
    assert kwargs["input"] == "\0".join(RELATIVE_PATHS).encode()
    assert command[-2:] == ["pi@dropbot:/home/pi/Experiments/", "."]
    assert (tmp_path / "exp" / "captures").is_dir()


def test_itemized_file_counts_only_when_here_and_unnamed_in_errors(
    tmp_path, monkeypatch
):
    # a.png was itemized but never landed; "b png.png" is a stale copy from
    # before, which vanished on the Pi mid-run.
    (tmp_path / "exp" / "captures").mkdir(parents=True)
    (tmp_path / "exp" / "captures" / "b png.png").write_bytes(b"stale")
    _stub_rsync(
        monkeypatch,
        24,
        stderr='file has vanished: "/home/pi/Experiments/exp/captures/b png.png"',
    )

    copied = rsync_pull(
        "pi@dropbot", [], "/home/pi/Experiments", RELATIVE_PATHS, tmp_path
    )

    assert copied == []


def test_pull_copies_files_only_and_protects_its_arguments(tmp_path, monkeypatch):
    calls = _stub_rsync(monkeypatch, 0, copies=RELATIVE_PATHS[:2])

    rsync_pull("pi@dropbot", [], "/home/pi/My Experiments", RELATIVE_PATHS, tmp_path)

    command = calls[0][0]
    short_options = [
        arg for arg in command if arg.startswith("-") and not arg.startswith("--")
    ]

    assert "--protect-args" in command
    assert "--recursive" not in command
    assert not any("r" in option for option in short_options)
    assert command[-2] == "pi@dropbot:/home/pi/My Experiments/"


def test_cancel_ends_a_running_pull(tmp_path, monkeypatch):
    _stub_rsync(monkeypatch, 0, hangs=True)
    cancel = threading.Event()
    threading.Timer(0.1, cancel.set).start()

    with pytest.raises(RemoteFileTransferError, match="stopped"):
        rsync_pull(
            "pi@dropbot", [], "/home/pi", RELATIVE_PATHS, tmp_path, cancel=cancel
        )


def test_pull_running_past_its_limit_is_ended(tmp_path, monkeypatch):
    _stub_rsync(monkeypatch, 0, hangs=True)

    with pytest.raises(RemoteFileTransferError, match="still running"):
        rsync_pull("pi@dropbot", [], "/home/pi", RELATIVE_PATHS, tmp_path, limit_s=0.1)


def test_failed_run_raises_rsync_last_words(tmp_path, monkeypatch):
    _stub_rsync(monkeypatch, 255, stdout="", stderr="Host key verification failed.")

    with pytest.raises(RemoteFileTransferError, match="Host key verification"):
        rsync_pull("pi@dropbot", [], "/home/pi", RELATIVE_PATHS, tmp_path)


@pytest.mark.parametrize(
    "relative_path", ["../escape.png", "/etc/passwd", r"exp\..\..\x.png", "c:x.png"]
)
def test_unsafe_path_is_refused_before_rsync_runs(tmp_path, monkeypatch, relative_path):
    calls = _stub_rsync(monkeypatch, 0)

    with pytest.raises(RemoteFileTransferError):
        rsync_pull("pi@dropbot", [], "/home/pi", [relative_path], tmp_path)

    assert calls == []


def test_remote_shell_keeps_each_ssh_argument_whole():
    command = rsync_over_ssh(["-i", "C:/Users/A B/key", "-o", "X=it's"])

    assert command[1] == "--rsh"
    assert command[2].endswith("'-i' 'C:/Users/A B/key' '-o' 'X=it''s'")
