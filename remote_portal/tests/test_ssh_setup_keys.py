# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The bootstrap login of "Add connection…", with key files, ssh-agent and
the login itself stubbed: a passphrase-protected or unreadable key file is
skipped instead of aborting the add, and the agent's keys come first."""

# Standard library imports.
from pathlib import Path
from types import SimpleNamespace

# Third-party imports.
import paramiko
import pytest

# Local imports.
from .. import ssh_setup
from ..ssh_setup import PasswordNeeded, RemoteSetupError, bootstrap_login

LOCKED_KEY = Path("/home/user/.ssh/id_locked")
UNREADABLE_KEY = Path("/home/user/.ssh/id_unreadable")
GOOD_KEY = Path("/home/user/.ssh/id_good")


class FakeKey:
    """A key the stubbed login accepts or refuses by ``accepted``, or whose
    login raises ``accepted`` when it is an exception. Keys of one ``name``
    share a fingerprint."""

    def __init__(self, name, accepted):
        self.name = name
        self.accepted = accepted

    def asbytes(self):
        return self.name.encode()


class FakeAgent:
    """An ssh-agent holding ``keys``."""

    keys = ()
    closed = False

    def get_keys(self):
        return self.keys

    def close(self):
        FakeAgent.closed = True


def make_form(password=""):
    return SimpleNamespace(
        host="pi.local",
        port=22,
        username="pi",
        key_file="",
        password=password,
        needs_password=False,
    )


@pytest.fixture
def logins(monkeypatch):
    """Stub the login and return the credentials it was tried with."""
    attempts = []

    def fake_login(form, host_key, pkey=None, password=None):
        attempts.append(pkey if pkey is not None else password)

        if pkey is not None and isinstance(pkey.accepted, Exception):
            raise pkey.accepted

        if pkey is not None and not pkey.accepted:
            raise paramiko.AuthenticationException("refused")

        return SimpleNamespace(credential=attempts[-1])

    monkeypatch.setattr(ssh_setup, "_login", fake_login)
    monkeypatch.setattr(FakeAgent, "keys", ())
    monkeypatch.setattr(FakeAgent, "closed", False)
    monkeypatch.setattr(ssh_setup, "SshAgent", FakeAgent)

    return attempts


def stub_key_files(monkeypatch, files):
    """Make ``~/.ssh`` hold ``files``: path -> FakeKey, or the exception
    loading that path raises."""

    def fake_from_path(path):
        result = files[Path(path)]

        if isinstance(result, Exception):
            raise result

        return result

    monkeypatch.setattr(ssh_setup, "find_ssh_private_keys", lambda: list(files))
    monkeypatch.setattr(paramiko.PKey, "from_path", staticmethod(fake_from_path))


def test_passphrase_protected_key_is_skipped_then_password_used(monkeypatch, logins):
    stub_key_files(
        monkeypatch,
        {LOCKED_KEY: TypeError("Key is password-protected, but password was not")},
    )

    client = bootstrap_login(make_form(password="secret"), host_key=None)

    assert client.credential == "secret"
    assert logins == ["secret"]


def test_passphrase_protected_key_without_password_says_so(monkeypatch, logins):
    stub_key_files(
        monkeypatch, {LOCKED_KEY: paramiko.PasswordRequiredException("locked")}
    )

    with pytest.raises(PasswordNeeded, match="passphrase-protected") as raised:
        bootstrap_login(make_form(), host_key=None)

    assert LOCKED_KEY.name in str(raised.value)
    assert "ssh-agent" in str(raised.value)
    assert logins == []


def test_agent_key_is_used_before_key_files(monkeypatch, logins):
    agent_key = FakeKey("agent", accepted=True)
    monkeypatch.setattr(FakeAgent, "keys", (agent_key,))
    stub_key_files(monkeypatch, {GOOD_KEY: FakeKey("file", accepted=True)})

    client = bootstrap_login(make_form(), host_key=None)

    assert client.credential is agent_key
    assert logins == [agent_key]
    assert FakeAgent.closed


def test_unreachable_agent_is_skipped(monkeypatch, logins):
    file_key = FakeKey("file", accepted=True)

    def no_agent():
        raise paramiko.SSHException("incompatible agent")

    monkeypatch.setattr(ssh_setup, "SshAgent", no_agent)
    stub_key_files(monkeypatch, {GOOD_KEY: file_key})

    client = bootstrap_login(make_form(), host_key=None)

    assert client.credential is file_key
    assert logins == [file_key]


def test_unreadable_key_is_skipped(monkeypatch, logins):
    good_key = FakeKey("good", accepted=True)
    stub_key_files(
        monkeypatch,
        {UNREADABLE_KEY: PermissionError("denied"), GOOD_KEY: good_key},
    )

    client = bootstrap_login(make_form(), host_key=None)

    assert client.credential is good_key
    assert logins == [good_key]


def test_refused_keys_fall_through_to_password(monkeypatch, logins):
    refused_key = FakeKey("refused", accepted=False)
    stub_key_files(monkeypatch, {GOOD_KEY: refused_key})

    client = bootstrap_login(make_form(password="secret"), host_key=None)

    assert client.credential == "secret"
    assert logins == [refused_key, "secret"]


def test_chosen_passphrase_protected_key_file_is_explained(monkeypatch):
    def locked(path):
        raise TypeError("Key is password-protected, but password was not")

    monkeypatch.setattr(paramiko.PKey, "from_path", staticmethod(locked))

    with pytest.raises(RemoteSetupError, match="passphrase"):
        ssh_setup.load_private_key(LOCKED_KEY)


def test_agent_socket_is_closed_when_the_agent_does_not_answer(monkeypatch):
    conn = SimpleNamespace(closed=False)
    conn.close = lambda: setattr(conn, "closed", True)

    def bad_answer(self, conn):
        raise paramiko.SSHException("could not get keys from ssh-agent")

    monkeypatch.setattr(paramiko.agent, "get_agent_connection", lambda: conn)
    monkeypatch.setattr(paramiko.agent.AgentSSH, "_connect", bad_answer)

    assert ssh_setup._connect_ssh_agent() is None
    assert conn.closed


def test_type_error_without_passphrase_is_unreadable_not_locked(monkeypatch):
    def broken(path):
        raise TypeError("unsupported key format")

    monkeypatch.setattr(paramiko.PKey, "from_path", staticmethod(broken))

    with pytest.raises(RemoteSetupError, match="Could not read"):
        ssh_setup.load_private_key(LOCKED_KEY)


def test_changed_host_key_ends_the_key_loop(monkeypatch, logins):
    changed = paramiko.BadHostKeyException("pi.local", FakeKey("a", True), None)
    first = FakeKey("first", accepted=changed)
    stub_key_files(monkeypatch, {GOOD_KEY: first, LOCKED_KEY: FakeKey("b", True)})

    with pytest.raises(paramiko.BadHostKeyException):
        bootstrap_login(make_form(password="secret"), host_key=None)

    assert logins == [first]


def test_pi_without_publickey_auth_stops_the_key_loop(monkeypatch, logins):
    no_keys = paramiko.BadAuthenticationType("no keys", ["password"])
    first = FakeKey("first", accepted=no_keys)
    stub_key_files(monkeypatch, {GOOD_KEY: first, LOCKED_KEY: FakeKey("b", True)})

    client = bootstrap_login(make_form(password="secret"), host_key=None)

    assert client.credential == "secret"
    assert logins == [first, "secret"]


def test_refused_agent_key_falls_through_to_key_file(monkeypatch, logins):
    agent_key = FakeKey("agent", accepted=False)
    file_key = FakeKey("file", accepted=True)
    monkeypatch.setattr(FakeAgent, "keys", (agent_key,))
    stub_key_files(monkeypatch, {GOOD_KEY: file_key})

    client = bootstrap_login(make_form(), host_key=None)

    assert client.credential is file_key
    assert logins == [agent_key, file_key]
    assert FakeAgent.closed


def test_agent_declining_to_sign_moves_to_next_key(monkeypatch, logins):
    unsigned = paramiko.SSHException("key cannot be used for signing")
    agent_key = FakeKey("agent", accepted=unsigned)
    file_key = FakeKey("file", accepted=True)
    monkeypatch.setattr(FakeAgent, "keys", (agent_key,))
    stub_key_files(monkeypatch, {GOOD_KEY: file_key})

    client = bootstrap_login(make_form(), host_key=None)

    assert client.credential is file_key


def test_connection_error_is_not_a_refused_key(monkeypatch, logins):
    dropped = paramiko.SSHException("Error reading SSH protocol banner")
    first = FakeKey("first", accepted=dropped)
    monkeypatch.setattr(FakeAgent, "keys", (first,))
    stub_key_files(monkeypatch, {GOOD_KEY: FakeKey("file", accepted=True)})

    with pytest.raises(paramiko.SSHException, match="banner"):
        bootstrap_login(make_form(), host_key=None)

    assert logins == [first]
    assert FakeAgent.closed


def test_keys_are_deduplicated_and_capped(monkeypatch, logins):
    agent_keys = tuple(FakeKey(f"agent{index}", accepted=False) for index in range(3))
    duplicate = FakeKey("agent0", accepted=True)
    file_keys = {
        Path(f"/home/user/.ssh/id_{index}"): FakeKey(f"file{index}", accepted=False)
        for index in range(4)
    }
    monkeypatch.setattr(FakeAgent, "keys", agent_keys + agent_keys[:1])
    stub_key_files(monkeypatch, {GOOD_KEY: duplicate, **file_keys})

    with pytest.raises(PasswordNeeded) as raised:
        bootstrap_login(make_form(), host_key=None)

    assert logins == [*agent_keys, *list(file_keys.values())[:2]]
    assert len(logins) == ssh_setup.MAX_KEY_ATTEMPTS
    assert "passphrase" not in str(raised.value)
    assert FakeAgent.closed


def test_locked_key_held_by_agent_is_not_listed(monkeypatch, logins):
    agent_key = FakeKey("unlocked", accepted=False)
    monkeypatch.setattr(FakeAgent, "keys", (agent_key,))
    monkeypatch.setattr(
        ssh_setup,
        "public_key_file_fingerprint",
        lambda path: ssh_setup.host_key_fingerprint(agent_key),
    )
    stub_key_files(
        monkeypatch, {LOCKED_KEY: paramiko.PasswordRequiredException("locked")}
    )

    with pytest.raises(PasswordNeeded) as raised:
        bootstrap_login(make_form(), host_key=None)

    assert LOCKED_KEY.name not in str(raised.value)
    assert "passphrase" not in str(raised.value)
    assert logins == [agent_key]
