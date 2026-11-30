# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""A device file name from the portable never leaves the joined laptop's
device cache: names that could are refused before ssh runs. No ssh."""

# Third-party imports.
import pytest

# Microdrop utils imports.
from microdrop_utils.remote_join import RemoteFileTransferError

# Local imports.
from ..device_transfer import SshFileTransfer, free_name

UNSAFE_FILE_NAMES = [r"..\..\x.svg", r"C:\x.svg", "/etc/x.svg", "a/../b.svg"]

SHA256 = "a" * 64


@pytest.fixture
def transfer(tmp_path, monkeypatch):
    transfer = SshFileTransfer(name="dropbot", cache_dir=tmp_path / "cache")

    def _no_download(*args):
        raise AssertionError("ssh must not run for an unsafe name")

    monkeypatch.setattr(transfer, "_download", _no_download)

    return transfer


@pytest.mark.parametrize("file_name", UNSAFE_FILE_NAMES)
def test_free_name_refuses_unsafe_names(file_name):

    with pytest.raises(ValueError):
        free_name(file_name, SHA256, set())


@pytest.mark.parametrize("file_name", UNSAFE_FILE_NAMES)
def test_cache_path_refuses_unsafe_names(transfer, file_name):

    with pytest.raises(RemoteFileTransferError):
        transfer._cache_path(file_name, SHA256)


@pytest.mark.parametrize("file_name", [r"..\..\x.svg", r"C:\x.svg"])
def test_fetch_refuses_an_unsafe_remote_name(transfer, tmp_path, file_name):

    with pytest.raises(RemoteFileTransferError):
        transfer.fetch(f"/home/pi/devices/{file_name}", SHA256)

    assert not (tmp_path / "cache").exists()


def test_plain_name_is_kept_or_given_a_short_hash():
    assert free_name("chip.svg", SHA256, {"other.svg"}) == "chip.svg"
    assert free_name("chip.svg", SHA256, {"chip.svg"}) == "chip-aaaaaaaa.svg"
