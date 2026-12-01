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
it reports here, a partial run, a failed one, and paths refused before it
runs."""

# Standard library imports.
import subprocess

# Third-party imports.
import pytest

# Microdrop utils imports.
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


def _stub_rsync(monkeypatch, returncode, stdout=ITEMIZED_OUTPUT, stderr=""):
    calls = []

    def _run(command, **kwargs):
        calls.append((command, kwargs))

        return subprocess.CompletedProcess(
            command, returncode, stdout.encode(), stderr.encode()
        )

    monkeypatch.setattr(rsync_pull_module.subprocess, "run", _run)

    return calls


def test_itemized_files_are_the_ones_here():
    assert pulled_files(ITEMIZED_OUTPUT) == {
        "exp/captures/a.png",
        "exp/captures/b png.png",
    }


def test_partial_run_returns_what_it_copied(tmp_path, monkeypatch):
    calls = _stub_rsync(monkeypatch, 23, stderr='link_stat "exp/gone.png" failed')

    copied = rsync_pull(
        "pi@dropbot", [], "/home/pi/Experiments", RELATIVE_PATHS, tmp_path
    )

    command, kwargs = calls[0]

    assert copied == RELATIVE_PATHS[:2]
    assert kwargs["cwd"] == tmp_path
    assert kwargs["input"] == "\0".join(RELATIVE_PATHS).encode()
    assert command[-2:] == ["pi@dropbot:/home/pi/Experiments/", "."]
    assert (tmp_path / "exp" / "captures").is_dir()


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
