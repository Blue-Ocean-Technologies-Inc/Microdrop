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
(``remote_connections/devices/<id>/``) or where the caller names; they are
streamed to a hidden ``.partial`` file and renamed once complete. Uploads
land in the folder the caller names on the Pi.
"""

# Standard library imports.
import re
import shlex
import subprocess
import threading
import time
from pathlib import Path, PurePosixPath

# Enthought library imports.
from traits.api import Any, Bool, Float, HasTraits, Instance, List, Str, provides

# Microdrop utils imports.
from microdrop_utils.file_handler import (
    file_sha256,
    is_unsafe_path_part,
    write_stream_atomically,
)
from microdrop_utils.remote_join import IRemoteFileTransfer, RemoteFileTransferError

# Local imports.
from .consts import (
    CONNECT_TIMEOUT_S,
    SHORT_HASH_LENGTH,
    TRANSFER_CHUNK_BYTES,
    TRANSFER_STALL_CHECK_S,
    TRANSFER_TIMEOUT_S,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Prints ``<sha256>  ./<name>`` for each regular, unhidden file of the
#: folder given as ``$1``, and nothing when it does not exist yet.
REMOTE_HASHES_SCRIPT = (
    'cd -- "$1" 2>/dev/null || exit 0; '
    "find . -maxdepth 1 -type f ! -name '.*' -exec sha256sum -- {} +"
)

#: A hex SHA-256, as sha256sum prints it.
SHA256_PATTERN = re.compile(r"[0-9a-f]{64}")


def free_name(file_name, sha256, taken_names):
    """Return ``file_name``, or it with a short hash of ``sha256`` added
    when another file in the folder already holds that name.

    Raises
    ------
    ValueError
        When ``file_name`` is not one plain name: it could leave the folder.
    """

    if is_unsafe_path_part(file_name):
        raise ValueError(f"Unsafe file name: {file_name!r}")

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


def ssh_failure_detail(stderr, returncode):
    """Return the last line ssh (or the remote command) printed on
    ``stderr``, else its exit code."""
    lines = stderr.decode(errors="replace").strip().splitlines()

    return lines[-1] if lines else f"ssh exit {returncode}"


class StallWatchdog(HasTraits):
    """Kills a download's ssh once nothing arrived for ``timeout_s``: a
    stalled link must not hold the copy forever, while a large file that
    keeps arriving may take as long as it needs."""

    #: The ssh process to kill.
    process = Any()

    #: How long (s) without data counts as stalled.
    timeout_s = Float(TRANSFER_TIMEOUT_S)

    #: Whether the watchdog killed the process.
    expired = Bool()

    #: ``time.monotonic()`` of the last data received.
    _last_fed = Float()

    #: Set to end the watch.
    _stopped = Instance(threading.Event, ())

    def start(self):
        self._last_fed = time.monotonic()

        threading.Thread(
            target=self._watch, name="device-transfer-watchdog", daemon=True
        ).start()

    def feed(self):
        """Note that data arrived."""
        self._last_fed = time.monotonic()

    def stop(self):
        self._stopped.set()

    def _watch(self):

        while not self._stopped.wait(TRANSFER_STALL_CHECK_S):
            if time.monotonic() - self._last_fed > self.timeout_s:
                self.expired = True
                self.process.kill()

                return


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

    def remote_sha256(self, remote_path):
        """Return the hex SHA-256 of the Pi's ``remote_path``."""
        file_name = PurePosixPath(remote_path).name
        output = self._run_ssh(
            f"sha256sum -- {shlex.quote(str(remote_path))}",
            f"hash {file_name} on {self.name}",
        )
        fields = output.decode(errors="replace").split(maxsplit=1)

        if not fields or not SHA256_PATTERN.fullmatch(fields[0]):
            raise RemoteFileTransferError(
                f"Could not hash {file_name} on {self.name}: unexpected answer."
            )

        return fields[0]

    def fetch(self, remote_path, sha256, local_path=None, on_progress=None):
        """Return a local copy of the Pi's ``remote_path``, hashing to
        ``sha256``, at ``local_path`` or in the cache, copying it down only
        when no such copy is there yet."""
        file_name = PurePosixPath(remote_path).name

        if local_path is None:
            local_path = self._cache_path(file_name, sha256)

        local_path = Path(local_path)

        if self._holds(local_path, sha256):
            logger.info(
                f"Device transfer: {file_name} from {self.name} is already here "
                f"as {local_path}"
            )

            return local_path

        logger.info(
            f"Device transfer: copying {remote_path} from {self.name} to {local_path}"
        )

        self._download(remote_path, sha256, local_path, on_progress)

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

        remote_path = remote_dir / self._free_name(
            local_path.name, sha256, remote_hashes
        )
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

    def _cache_path(self, file_name, sha256):
        """Return the cached copy holding ``sha256``'s content, else a free
        name in the cache for one; an unsafe ``file_name`` is refused
        either way."""
        cached = self._cached_hashes()
        cache_name = self._free_name(file_name, sha256, cached)

        for name, digest in cached.items():
            if digest == sha256:
                return self.cache_dir / name

        return self.cache_dir / cache_name

    def _free_name(self, file_name, sha256, taken_names):
        """``free_name``, refusing an unsafe name with a
        RemoteFileTransferError."""

        try:
            return free_name(file_name, sha256, taken_names)

        except ValueError as exc:
            logger.warning(f"Device transfer with {self.name} refused: {exc}")

            raise RemoteFileTransferError(
                f"Refused to copy {file_name!r}: not a plain file name."
            ) from exc

    @staticmethod
    def _holds(local_path, sha256):
        """Whether ``local_path`` is a file whose content hashes to
        ``sha256``."""

        try:
            return local_path.is_file() and file_sha256(local_path) == sha256

        except OSError as exc:
            raise RemoteFileTransferError(
                f"Could not read {local_path}: {exc}"
            ) from exc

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

    def _download(self, remote_path, sha256, local_path, on_progress):
        """Stream the Pi's ``remote_path`` into ``local_path``, which only
        takes the content once it is complete and hashes to ``sha256``."""
        file_name = PurePosixPath(remote_path).name
        what = f"copy {file_name} from {self.name}"

        try:
            process = subprocess.Popen(
                self._ssh_args(f"cat -- {shlex.quote(str(remote_path))}"),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )

        except OSError as exc:
            raise RemoteFileTransferError(
                f"Could not {what}: ssh could not run ({exc})."
            ) from exc

        watchdog = StallWatchdog(process=process)
        watchdog.start()

        try:
            write_stream_atomically(
                local_path,
                self._received_chunks(process, watchdog, what, on_progress),
                expected_sha256=sha256,
            )

        except ValueError as exc:
            raise RemoteFileTransferError(
                f"{file_name} changed on {self.name} while it was being copied; "
                "load it there again."
            ) from exc

        except OSError as exc:
            raise RemoteFileTransferError(
                f"Could not save {file_name} from {self.name} to {local_path}: {exc}"
            ) from exc

        finally:
            watchdog.stop()

            if process.poll() is None:
                process.kill()

            process.wait()
            process.stdout.close()
            process.stderr.close()

    @staticmethod
    def _received_chunks(process, watchdog, what, on_progress):
        """Yield ssh's output as it arrives; raise RemoteFileTransferError,
        once it ends, when the copy failed or stalled."""
        received = 0

        while chunk := process.stdout.read1(TRANSFER_CHUNK_BYTES):
            watchdog.feed()
            received += len(chunk)

            if on_progress is not None:
                on_progress(received)

            yield chunk

        # ssh says little on stderr, so reading it only now cannot block it.
        stderr = process.stderr.read()
        returncode = process.wait()

        if watchdog.expired:
            raise RemoteFileTransferError(
                f"Could not {what}: nothing arrived for {TRANSFER_TIMEOUT_S} s."
            )

        if returncode:
            raise RemoteFileTransferError(
                f"Could not {what}: {ssh_failure_detail(stderr, returncode)}"
            )

    def _ssh_args(self, command):
        """Return the ssh command line running ``command`` on the Pi."""
        return [
            "ssh",
            "-o",
            f"ConnectTimeout={CONNECT_TIMEOUT_S}",
            *self.ssh_options,
            self.destination,
            command,
        ]

    def _run_ssh(self, command, what, stdin=None):
        """Run ``command`` on the Pi and return its output.

        Raises
        ------
        RemoteFileTransferError
            Saying what could not be done, when ssh cannot run, times out or
            the command fails.
        """
        stdin_kwargs = (
            {"stdin": subprocess.DEVNULL} if stdin is None else {"input": stdin}
        )

        try:
            result = subprocess.run(
                self._ssh_args(command),
                capture_output=True,
                timeout=TRANSFER_TIMEOUT_S,
                **stdin_kwargs,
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
            detail = ssh_failure_detail(result.stderr, result.returncode)

            raise RemoteFileTransferError(f"Could not {what}: {detail}")

        return result.stdout
