# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Whether this process joined another machine's running MicroDrop.

A joined frontend mirrors a portable DropBot's own MicroDrop over the Pi's
Redis: it shows and drives what runs there, but never writes this
computer's preference values into the Pi's app_globals. The launch sets the
flag before any plugin module is imported; the places that seed
preferences into app_globals check it.

The join also hands over how files reach the joined machine
(:class:`IRemoteFileTransfer`), so a plugin can copy one there or back
without knowing it goes over ssh.
"""

# Enthought library imports.
from traits.api import HasTraits, Instance, Int, Interface, Set, Str

# Microdrop utils imports.
from microdrop_utils.file_sync_helpers import remote_experiments_dir, sanitize_host
from microdrop_utils.remote_join_keys import now_text

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class RemoteFileTransferError(RuntimeError):
    """A file could not be copied to or from the joined machine."""


class IRemoteFileTransfer(Interface):
    """Copies files between this computer and the machine it joined.

    Every call blocks for as long as the copy takes: call them off the GUI
    thread. Each raises RemoteFileTransferError on failure.
    """

    def fetch(self, remote_path, sha256):
        """Return a local path holding the joined machine's ``remote_path``,
        whose content hashes to ``sha256``, in the transfer's own cache;
        copied down only when no cached copy has that content yet.

        It is streamed to a hidden ``.partial`` file and renamed only once
        complete and matching ``sha256``, so a partial file never sits
        under the real name.
        """

    def push(self, local_path, sha256, remote_dir):
        """Return the path, in ``remote_dir`` on the joined machine, of a
        file with ``local_path``'s content (hashing to ``sha256``); uploaded
        only when no file there has it yet."""

    def pull(self, remote_root, relative_paths, local_root, cancel=None):
        """Copy the file at each of ``relative_paths`` (POSIX) under the
        joined machine's ``remote_root`` to the same path under
        ``local_root``, in one run; return the relative paths now here.

        A file already here with the same size and modification time is
        not copied again. One the run could not copy (missing there, say)
        is left out of the result rather than raised: it may come later.
        Setting ``cancel`` (a threading.Event) from another thread ends the
        run, which then raises.
        """


class JoinedRemote(HasTraits):
    """The portable DropBot this process joined, as the join recorded it."""

    #: The saved connection's name for the Pi.
    name = Str()

    #: The Pi's host name or address.
    host = Str()

    #: The ssh forward's port on this computer's loopback.
    local_port = Int()

    #: ``git describe`` of this computer's and of the Pi's MicroDrop; ""
    #: when git could not say.
    local_version = Str()
    remote_version = Str()

    #: When the join started, as the join lease's ``since`` reads.
    since = Str()

    #: Copies files to and from the joined machine; None when the join
    #: gave none.
    file_transfer = Instance(IRemoteFileTransfer)

    #: The app_globals writes already logged as skipped.
    skipped_writes = Set(Str)


#: The joined machine; None when this process runs on its own Redis.
_joined_remote = None


def set_joined_host(
    name,
    host="",
    local_port=0,
    local_version="",
    remote_version="",
    file_transfer=None,
):
    """Mark this process as joined to ``name``'s running MicroDrop."""
    global _joined_remote

    _joined_remote = JoinedRemote(
        name=name,
        host=host,
        local_port=local_port,
        local_version=local_version,
        remote_version=remote_version,
        since=now_text(),
        file_transfer=file_transfer,
    )


def joined_remote():
    """Return the joined machine's JoinedRemote, or None when not joined."""
    return _joined_remote


def joined_host_name():
    """Return the joined machine's name, or "" when not joined."""
    return "" if _joined_remote is None else _joined_remote.name


def joined_mirror_root():
    """Return the folder the joined machine's experiments are copied into
    here (``Remote-Experiments/<host>``), or None when not joined."""

    if _joined_remote is None:
        return None

    return remote_experiments_dir(sanitize_host(_joined_remote.host))


def joined_file_transfer():
    """Return the joined machine's IRemoteFileTransfer, or None when this
    process is not joined or the join gave none."""
    return None if _joined_remote is None else _joined_remote.file_transfer


def is_joined_remote():
    """Return True when this process joined another machine's MicroDrop."""
    return _joined_remote is not None


def skip_app_globals_write_when_joined(what):
    """Return True, logging why the first time, when ``what`` must not reach
    app_globals.

    Seeding points call it before writing a preference value: a joined
    frontend reads the Pi's values instead of overwriting them.
    """

    if _joined_remote is None:
        return False

    message = f"Joined {_joined_remote.name}: not writing {what} to its app_globals"

    if what in _joined_remote.skipped_writes:
        logger.debug(message)

    else:
        _joined_remote.skipped_writes.add(what)
        logger.info(message)

    return True
