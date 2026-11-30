# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
import hashlib
import os
import platform
import subprocess
import tempfile
import time
import webbrowser
from pathlib import Path
from shutil import copy2
from typing import Union

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: A swap onto a file locked by another process is tried this many times,
#: this far apart, before the error is raised.
ATOMIC_WRITE_ATTEMPTS = 5
ATOMIC_WRITE_RETRY_DELAY_S = 0.05

#: How much of a file is read at a time while hashing it.
HASH_CHUNK_BYTES = 1024 * 1024

#: What a file or folder name from another machine must not be or hold
#: before a path here is built from it: it would climb out of the folder it
#: goes in, or name another folder or a drive on Windows.
UNSAFE_PATH_PARTS = frozenset({"", ".", ".."})
UNSAFE_PATH_CHARACTERS = ("/", "\\", ":", "\0")


def open_html_in_browser(file_path):
    """Open an HTML file in the default web browser, from any thread.

    On Windows the browser is launched out of process: ``webbrowser`` there
    is ``os.startfile`` (ShellExecute), which loads shell extensions into
    this process, and called from a Dramatiq worker thread it crashed the
    app with an access violation right after the self-test report opened.
    """
    path = Path(file_path)

    if not (path.exists() and path.is_file()):
        logger.error(f"File not found: {path}")

        return

    if platform.system() == "Windows":
        subprocess.Popen(("explorer", str(path.resolve())))

    else:
        webbrowser.open_new_tab(path.resolve().as_uri())


def next_free_numbered_path(path: Union[Path, str]) -> Path:
    """``path`` itself when nothing sits there, else the first free
    ``<stem> (N)<suffix>`` sibling (N starting at 2) -- the conventional
    don't-clobber rename for a second copy of the same name."""
    path = Path(path)
    if not path.exists():
        return path
    number = 2
    while True:
        candidate = path.with_name(f"{path.stem} ({number}){path.suffix}")
        if not candidate.exists():
            return candidate
        number += 1


def safe_copy_file(
    src_file: Union[Path, str],
    dst_file: Union[Path, str],
):
    try:
        copy2(src_file, dst_file)
        logger.info(f"File '{dst_file}' was copied from {src_file}.")
        return dst_file

    except Exception as e:
        logger.error(f"Error loading file: {e}", exc_info=True)
        raise


def write_atomically(path, content):
    """Write ``content`` (bytes) to ``path`` aside, then swap it in, so a
    failed write never truncates the file being replaced.

    The aside file is unique and in the same directory, flushed to disk
    before the swap; a swap refused by a transient lock (an antivirus or
    indexer holding the file on Windows) is retried briefly. On any
    failure the aside file is removed and the error raised.
    """
    write_stream_atomically(path, [content])


def write_stream_atomically(path, chunks, expected_sha256=None):
    """Write the byte ``chunks`` to ``path`` as write_atomically does, so
    a file of any size lands complete or not at all; return its SHA-256.

    Content not hashing to ``expected_sha256`` (when given) never reaches
    ``path``: ValueError is raised instead. Nothing opens a file before its
    swap, as the aside file is hidden and ends in ``.partial``.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    descriptor, partial_name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".partial"
    )
    partial_path = Path(partial_name)
    digest = hashlib.sha256()

    try:
        with os.fdopen(descriptor, "wb") as file:
            for chunk in chunks:
                file.write(chunk)
                digest.update(chunk)

            file.flush()
            os.fsync(file.fileno())

        sha256 = digest.hexdigest()

        if expected_sha256 is not None and sha256 != expected_sha256:
            raise ValueError(
                f"{path.name} hashes to {sha256}, not the expected {expected_sha256}"
            )

        _replace_with_retry(partial_path, path)

    except BaseException:
        partial_path.unlink(missing_ok=True)
        raise

    return sha256


def file_sha256(path):
    """Return the hex SHA-256 of the file at ``path``, read in chunks so a
    large recording is never held in memory whole."""
    digest = hashlib.sha256()

    with open(path, "rb") as file:
        while chunk := file.read(HASH_CHUNK_BYTES):
            digest.update(chunk)

    return digest.hexdigest()


def is_unsafe_path_part(part):
    """Whether ``part``, one file or folder name from another machine, could
    leave the folder a path here puts it in."""
    return part in UNSAFE_PATH_PARTS or any(
        character in part for character in UNSAFE_PATH_CHARACTERS
    )


def _replace_with_retry(source, destination):
    """``os.replace``, retried a few times while the destination is locked."""
    for attempt in range(ATOMIC_WRITE_ATTEMPTS):
        try:
            os.replace(source, destination)

            return

        except PermissionError:
            if attempt == ATOMIC_WRITE_ATTEMPTS - 1:
                raise

            time.sleep(ATOMIC_WRITE_RETRY_DELAY_S)


def open_file(filepath):
    if platform.system() == "Darwin":  # macOS
        subprocess.call(("open", filepath))
    elif platform.system() == "Windows":  # Windows
        os.startfile(filepath)
    else:  # linux variants
        subprocess.call(("xdg-open", filepath))
