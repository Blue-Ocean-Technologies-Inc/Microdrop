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

# Third-party imports.
import pytest

# Microdrop utils imports.
import microdrop_utils.file_sync_helpers as file_sync_helpers
from microdrop_utils.file_sync_helpers import (
    CYGWIN_DIR,
    PULL_PARTIAL_DIRNAME,
    remote_tree_path,
    rsync_copy_tree,
)


@pytest.mark.parametrize(
    "remote_path, expected",
    [
        ("~/Documents/Experiments/", "Documents/Experiments/"),
        ("~", "."),
        ("/srv/Experiments/", "/srv/Experiments/"),
        ("Experiments", "Experiments"),
    ],
)
def test_home_relative_path_is_given_relative(remote_path, expected):
    assert remote_tree_path(remote_path) == expected


def test_windows_copies_with_the_bundled_cygwin_rsync(monkeypatch):
    monkeypatch.setattr(file_sync_helpers.platform, "system", lambda: "Windows")

    command = rsync_copy_tree(["-p", "22"], "pi@dropbot", "~/Experiments/")

    assert command[0] == str(CYGWIN_DIR / "rsync.exe")
    assert command[2] == f"'{(CYGWIN_DIR / 'ssh.exe').as_posix()}' '-p' '22'"


def test_tree_is_copied_into_the_working_directory_without_deleting(monkeypatch):
    monkeypatch.setattr(file_sync_helpers.platform, "system", lambda: "Linux")

    command = rsync_copy_tree([], "pi@dropbot", "~/My Experiments/")

    assert command[:3] == ["rsync", "--rsh", "'ssh'"]
    assert command[3:] == [
        "--recursive",
        "--times",
        "--protect-args",
        f"--partial-dir={PULL_PARTIAL_DIRNAME}",
        "pi@dropbot:My Experiments/",
        ".",
    ]
