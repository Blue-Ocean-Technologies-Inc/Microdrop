# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Where a portable's file goes on the computer joined to it.

The joined computer's current experiment folder already has the
portable's experiment name (it reads the portable's app_globals), so its
viewers look in ``<this computer's experiments folder>/<that name>``. A
file the portable announces lands at the same path under this computer's
experiments folder as it has under the portable's, where those viewers find
it as they find a local capture.
"""

# Standard library imports.
from pathlib import Path, PurePosixPath

# Microdrop utils imports.
from microdrop_utils.file_handler import file_sha256

# Local imports.
from ..consts import OUTSIDE_EXPERIMENTS_DIR_NAME, PORTABLE_EXPERIMENTS_DIR_NAME

#: Path parts that must never reach this computer's file system: they would
#: climb out of the experiments folder, or name a drive on Windows.
_UNSAFE_PARTS = {"", ".", ".."}
_UNSAFE_CHARACTERS = ("\\", ":", "\0")


def mirror_path(remote_path, experiments_root, experiment_name):
    """Return where the portable's ``remote_path`` goes here.

    Parameters
    ----------
    remote_path : str
        The file's absolute POSIX path on the portable.
    experiments_root : Path
        This computer's experiments folder.
    experiment_name : str
        The portable's current experiment folder name ("" unknown).

    Returns
    -------
    Path
        Under ``experiments_root``: the file's path from its experiment
        folder on, when that folder is the current experiment or sits in
        the portable's experiments folder; else
        ``<experiment_name>/OUTSIDE_EXPERIMENTS_DIR_NAME/<file name>``.

    Raises
    ------
    ValueError
        When ``remote_path`` is not absolute or has a part that could leave
        ``experiments_root``.
    """
    remote = PurePosixPath(remote_path)

    if not remote.is_absolute():
        raise ValueError(f"Not an absolute path on the portable: {remote_path!r}")

    parts = remote.parts[1:]

    if not parts or any(_unsafe(part) for part in parts):
        raise ValueError(f"Unsafe path from the portable: {remote_path!r}")

    return Path(experiments_root).joinpath(
        *_parts_under_experiments(parts, experiment_name)
    )


def needs_fetch(local_path, sha256):
    """Whether ``local_path`` lacks the content hashing to ``sha256``: no
    file there, or another content. Raises OSError when it cannot be read."""
    local_path = Path(local_path)

    return not (local_path.is_file() and file_sha256(local_path) == sha256)


def _unsafe(part):
    return part in _UNSAFE_PARTS or any(char in part for char in _UNSAFE_CHARACTERS)


def _parts_under_experiments(parts, experiment_name):
    """Return the parts of a portable path (no root) from its experiment
    folder on."""
    folders = parts[:-1]

    if experiment_name and experiment_name in folders:
        return parts[_last_index(folders, experiment_name) :]

    if PORTABLE_EXPERIMENTS_DIR_NAME in folders:
        start = _last_index(folders, PORTABLE_EXPERIMENTS_DIR_NAME) + 1

        # A file straight in the experiments folder has no experiment.
        if start < len(folders):
            return parts[start:]

    outside = (OUTSIDE_EXPERIMENTS_DIR_NAME, parts[-1])

    return (experiment_name, *outside) if experiment_name else outside


def _last_index(items, item):
    return len(items) - 1 - items[::-1].index(item)
