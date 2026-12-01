# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The ssh options and known_hosts lookups shared by the remote portal and
Sync Remote Experiments."""

# Standard library imports.
import sys

# Third-party imports.
import pytest

# Microdrop utils imports.
from microdrop_utils.ssh_options import (
    HOST_KEY_PINNED,
    HOST_KEY_TRUSTED_ON_FIRST_USE,
    host_key_checking,
    key_only_ssh_options,
    known_hosts_entry,
    pinned_host_key,
)


def _option_value(options, name):
    """Return the value of the ``-o name=value`` option in ``options``."""
    prefix = f"{name}="

    return next(o.removeprefix(prefix) for o in options if o.startswith(prefix))


def test_default_port_entry_is_the_bare_host():
    assert known_hosts_entry("dropbot", 22) == "dropbot"
    assert known_hosts_entry("dropbot", 2222) == "[dropbot]:2222"


def test_missing_known_hosts_pins_nothing(tmp_path):
    known_hosts = tmp_path / "known_hosts"

    assert pinned_host_key(known_hosts, "dropbot", 22) is None
    assert (
        host_key_checking(known_hosts, "dropbot", 22) == HOST_KEY_TRUSTED_ON_FIRST_USE
    )


def test_a_pinned_host_is_checked_strictly(tmp_path):
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text(
        "# comment\nother,dropbot ssh-ed25519 AAAA\n[lab]:2222 ssh-rsa BBBB\n",
        encoding="utf-8",
    )

    assert pinned_host_key(known_hosts, "dropbot", 22) == ("ssh-ed25519", "AAAA")
    assert host_key_checking(known_hosts, "dropbot", 22) == HOST_KEY_PINNED
    assert host_key_checking(known_hosts, "lab", 2222) == HOST_KEY_PINNED


def test_a_key_pinned_for_another_port_does_not_count(tmp_path):
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text("dropbot ssh-ed25519 AAAA\n", encoding="utf-8")

    assert (
        host_key_checking(known_hosts, "dropbot", 2222) == HOST_KEY_TRUSTED_ON_FIRST_USE
    )


def test_host_names_are_compared_without_case(tmp_path):
    known_hosts = tmp_path / "known_hosts"
    known_hosts.write_text(
        "DropBot ssh-ed25519 AAAA\n[Lab.Local]:2222 ssh-rsa BBBB\n",
        encoding="utf-8",
    )

    assert pinned_host_key(known_hosts, "dropbot", 22) == ("ssh-ed25519", "AAAA")
    assert pinned_host_key(known_hosts, "LAB.local", 2222) == ("ssh-rsa", "BBBB")
    assert pinned_host_key(known_hosts, "lab.local", 22) is None


def test_options_use_only_the_given_key_and_known_hosts(tmp_path):
    key_path = tmp_path / "key"
    options = key_only_ssh_options(
        2222, str(key_path), "/My Data/known_hosts", "accept-new"
    )

    assert options[:6] == ["-F", "none", "-p", "2222", "-i", key_path.as_posix()]
    assert _option_value(options, "IdentitiesOnly") == "yes"
    assert _option_value(options, "BatchMode") == "yes"
    assert _option_value(options, "StrictHostKeyChecking") == "accept-new"
    assert _option_value(options, "UserKnownHostsFile") == '"/My Data/known_hosts"'
    assert _option_value(options, "GlobalKnownHostsFile") == "none"


def test_options_pin_the_host_key_by_default():
    options = key_only_ssh_options(22, "/k", "/known_hosts")

    assert _option_value(options, "StrictHostKeyChecking") == HOST_KEY_PINNED


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows path")
def test_windows_paths_reach_ssh_with_forward_slashes():
    options = key_only_ssh_options(22, r"C:\Users\A\.ssh\key", r"C:\My Data\hosts")

    assert options[5] == "C:/Users/A/.ssh/key"
    assert _option_value(options, "UserKnownHostsFile") == '"C:/My Data/hosts"'
