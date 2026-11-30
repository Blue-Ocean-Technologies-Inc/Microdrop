# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Copy files between this computer and the portable DropBot it joined.

The joined laptop owns the ssh link, so it copies in both directions; the
Pi never reaches back. Every copy runs one ``ssh`` with the join's own
options (no config file, the pinned known_hosts, the connection's key):
``cat`` down, ``cat >`` up. Files are matched by SHA-256, so content is
never copied twice; a name already taken by other content gets a short
hash of the new content added.

Downloads land in the store's per-connection cache
(``remote_connections/devices/<id>/``), uploads in the folder the caller
names on the Pi.
"""

# Standard library imports.
import hashlib
import shlex
import subprocess
from pathlib import Path, PurePosixPath

# Enthought library imports.
from traits.api import HasTraits, Instance, List, Str, provides

# Microdrop utils imports.
from microdrop_utils.file_handler import file_sha256, write_atomically
from microdrop_utils.remote_join import IRemoteFileTransfer, RemoteFileTransferError

# Local imports.
from .consts import CONNECT_TIMEOUT_S, SHORT_HASH_LENGTH, TRANSFER_TIMEOUT_S

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Prints ``<sha256>  ./<name>`` for each regular, unhidden file of the
#: folder given as ``$1``, and nothing when it does not exist yet.
REMOTE_HASHES_SCRIPT = (
    'cd -- "$1" 2>/dev/null || exit 0; '
    "find . -maxdepth 1 -type f ! -name '.*' -exec sha256sum -- {} +"
)


def free_name(file_name, sha256, taken_names):
    """Return ``file_name``, or it with a short hash of ``sha256`` added
    when another file in the folder already holds that name."""

    if file_name not in taken_names:
        return file_name

    path = PurePosixPath(file_name)

    return f"{path.stem}-{sha256[:SHORT_HASH_LENGTH]}{path.suffix}"


def parse_remote_hashes(output):
    """Return ``{name: sha256}`` from ``sha256sum`` output on ``./`` names.

    A line sha256sum escaped (a name with a backslash or newline) is
    skipped; such a name is never one this module writes.
    """
    hashes = {}

    for line in output.decode(errors="replace").splitlines():
        if line.startswith("\\") or "  " not in line:
            continue

        digest, name = line.split("  ", 1)
        hashes[name.removeprefix("./")] = digest

    return hashes


@provides(IRemoteFileTransfer)
class SshFileTransfer(HasTraits):
    """Copies files to and from a joined Pi over ssh."""

    #: The Pi's saved connection name, for log lines and messages.
    name = Str()

    #: ``user@host`` of the Pi.
    destination = Str()

    #: The ssh options that reach the Pi: its key, its pinned host key and
    #: no ssh config file.
    ssh_options = List(Str)

    #: Where files copied down from the Pi are kept.
    cache_dir = Instance(Path)

    # ------------------------------------------------ IRemoteFileTransfer

    def fetch(self, remote_path, sha256):
        """Return a local copy of the Pi's ``remote_path``, hashing to
        ``sha256``, copying it down only when the cache has no such copy."""
        file_name = PurePosixPath(remote_path).name
        cached = self._cached_hashes()

        for name, digest in cached.items():
            if digest == sha256:
                local_path = self.cache_dir / name
                logger.info(
                    f"Device transfer: {file_name} from {self.name} is already "
                    f"here as {local_path}"
                )

                return local_path

        logger.info(f"Device transfer: copying {remote_path} from {self.name}")

        content = self._run_ssh(
            f"cat -- {shlex.quote(str(remote_path))}",
            f"copy {file_name} from {self.name}",
        )

        if hashlib.sha256(content).hexdigest() != sha256:
            raise RemoteFileTransferError(
                f"{file_name} changed on {self.name} while it was being copied; "
                "load it there again."
            )

        local_path = self.cache_dir / free_name(file_name, sha256, cached)

        try:
            write_atomically(local_path, content)

        except OSError as exc:
            raise RemoteFileTransferError(
                f"Could not save {file_name} from {self.name} to {local_path}: {exc}"
            ) from exc

        logger.info(
            f"Device transfer: copied {remote_path} from {self.name} to {local_path}"
        )

        return local_path

    def push(self, local_path, sha256, remote_dir):
        """Return the path in the Pi's ``remote_dir`` of a file with
        ``local_path``'s content, uploading it only when none there has it."""
        local_path = Path(local_path)
        remote_dir = PurePosixPath(remote_dir)
        remote_hashes = parse_remote_hashes(
            self._run_ssh(
                f"sh -c {shlex.quote(REMOTE_HASHES_SCRIPT)} sh "
                f"{shlex.quote(str(remote_dir))}",
                f"list the device files in {remote_dir} on {self.name}",
            )
        )

        for name, digest in remote_hashes.items():
            if digest == sha256:
                remote_path = remote_dir / name
                logger.info(
                    f"Device transfer: {local_path.name} is already on {self.name} "
                    f"as {remote_path}"
                )

                return str(remote_path)

        try:
            content = local_path.read_bytes()

        except OSError as exc:
            raise RemoteFileTransferError(
                f"Could not read {local_path} to copy it to {self.name}: {exc}"
            ) from exc

        remote_path = remote_dir / free_name(local_path.name, sha256, remote_hashes)
        partial_path = remote_path.with_name(f".{remote_path.name}.partial")
        quoted_dir, quoted_partial, quoted_path = (
            shlex.quote(str(path)) for path in (remote_dir, partial_path, remote_path)
        )

        logger.info(
            f"Device transfer: copying {local_path} to {self.name}:{remote_path}"
        )

        # Written aside and moved in, so a dropped link leaves no half file
        # under the device's name.
        self._run_ssh(
            f"mkdir -p -- {quoted_dir} && cat > {quoted_partial} && "
            f"mv -f -- {quoted_partial} {quoted_path}",
            f"copy {local_path.name} to {self.name}",
            stdin=content,
        )

        logger.info(f"Device transfer: copied {local_path} to {self.name}")

        return str(remote_path)

    # ------------------------------------------------------------ helpers

    def _cached_hashes(self):
        """Return ``{name: sha256}`` of the files already copied down."""

        if not self.cache_dir.is_dir():
            return {}

        try:
            return {
                path.name: file_sha256(path)
                for path in self.cache_dir.iterdir()
                if path.is_file() and not path.name.startswith(".")
            }

        except OSError as exc:
            raise RemoteFileTransferError(
                f"Could not read the device cache {self.cache_dir}: {exc}"
            ) from exc

    def _run_ssh(self, command, what, stdin=None):
        """Run ``command`` on the Pi and return its output.

        Raises
        ------
        RemoteFileTransferError
            Saying what could not be done, when ssh cannot run, times out or
            the command fails.
        """

        args = [
            "ssh",
            "-o",
            f"ConnectTimeout={CONNECT_TIMEOUT_S}",
            *self.ssh_options,
            self.destination,
            command,
        ]

        stdin_kwargs = (
            {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        )

        try:
            result = subprocess.run(
                args, capture_output=True, timeout=TRANSFER_TIMEOUT_S, **stdin_kwargs
            )

        except subprocess.TimeoutExpired as exc:
            raise RemoteFileTransferError(
                f"Could not {what}: no answer within {TRANSFER_TIMEOUT_S} s."
            ) from exc

        except OSError as exc:
            raise RemoteFileTransferError(
                f"Could not {what}: ssh could not run ({exc})."
            ) from exc

        if result.returncode:
            lines = result.stderr.decode(errors="replace").strip().splitlines()
            detail = lines[-1] if lines else f"ssh exit {result.returncode}"

            raise RemoteFileTransferError(f"Could not {what}: {detail}")

        return result.stdout
