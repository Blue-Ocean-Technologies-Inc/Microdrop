# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The rsync command Sync Remote Experiments copies a host's tree with."""

# Standard library imports.
import subprocess

# Third-party imports.
import pytest

# Microdrop utils imports.
import microdrop_utils.file_sync_helpers as file_sync_helpers
from microdrop_utils.file_sync_helpers import (
    CYGWIN_DIR,
    PULL_PARTIAL_DIRNAME,
    remote_tree_path,
    rsync_copy_tree,
    rsync_version,
)


@pytest.fixture
def rsync_3(monkeypatch):
    monkeypatch.setattr(file_sync_helpers, "rsync_version", lambda rsync: (3, 2, 7))


@pytest.mark.parametrize(
    "remote_path, expected",
    [
        ("~/Documents/Experiments/", "Documents/Experiments/"),
        ("~", "."),
        ("$HOME/Experiments", "Experiments"),
        ("${HOME}/Experiments/", "Experiments/"),
        ("$HOME", "."),
        ("/srv/Experiments/", "/srv/Experiments/"),
        ("Experiments", "Experiments"),
    ],
)
def test_home_relative_path_is_given_relative(remote_path, expected):
    assert remote_tree_path(remote_path) == expected


@pytest.mark.parametrize("remote_path", ["~pi/Experiments", "$DATA/Experiments"])
def test_path_only_a_shell_could_resolve_is_refused(remote_path):
    with pytest.raises(ValueError, match="cannot resolve"):
        remote_tree_path(remote_path)


def test_windows_copies_with_the_bundled_cygwin_rsync(monkeypatch, rsync_3):
    monkeypatch.setattr(file_sync_helpers.platform, "system", lambda: "Windows")

    command = rsync_copy_tree(["-p", "22"], "pi@dropbot", "~/Experiments/", 60)

    assert command[0] == str(CYGWIN_DIR / "rsync.exe")
    assert command[2] == f"'{(CYGWIN_DIR / 'ssh.exe').as_posix()}' '-p' '22'"


def test_tree_is_copied_into_the_working_directory_without_deleting(
    monkeypatch, rsync_3
):
    monkeypatch.setattr(file_sync_helpers.platform, "system", lambda: "Linux")

    command = rsync_copy_tree([], "pi@dropbot", "~/My Experiments/", 60)

    assert command[:3] == ["rsync", "--rsh", "'ssh'"]
    assert command[3:] == [
        "--recursive",
        "--times",
        "--protect-args",
        f"--partial-dir={PULL_PARTIAL_DIRNAME}",
        "--timeout=60",
        "--",
        "pi@dropbot:My Experiments/",
        ".",
    ]


def test_rsync_without_protect_args_gets_the_path_quoted(monkeypatch):
    monkeypatch.setattr(file_sync_helpers.platform, "system", lambda: "Darwin")
    monkeypatch.setattr(file_sync_helpers, "rsync_version", lambda rsync: (2, 6, 9))

    command = rsync_copy_tree([], "pi@dropbot", "~/My Experiments/", 60)

    assert "--protect-args" not in command
    assert command[-2:] == ["pi@dropbot:'My Experiments/'", "."]


def test_version_is_read_from_rsync_once(monkeypatch):
    runs = []

    def fake_run(command, **kwargs):
        runs.append(command)

        return subprocess.CompletedProcess(
            command, 0, "rsync  version 2.6.9  protocol version 29\n", ""
        )

    monkeypatch.setattr(file_sync_helpers.subprocess, "run", fake_run)
    rsync_version.cache_clear()

    try:
        assert rsync_version("/usr/bin/rsync") == (2, 6, 9)
        assert rsync_version("/usr/bin/rsync") == (2, 6, 9)

    finally:
        rsync_version.cache_clear()

    assert runs == [["/usr/bin/rsync", "--version"]]


def test_rsync_that_cannot_run_has_no_version(tmp_path):
    rsync_version.cache_clear()

    try:
        assert rsync_version(str(tmp_path / "no-rsync")) is None

    finally:
        rsync_version.cache_clear()
