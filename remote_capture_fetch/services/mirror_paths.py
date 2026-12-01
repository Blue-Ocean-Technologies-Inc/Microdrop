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

Into the folder Sync Remote Experiments copies that portable's experiments
into (``Remote-Experiments/<host>``), at the path it has there from its
experiment folder on, so a later Sync finds it already copied. A file
outside the portable's experiments goes to
``<experiment>/OUTSIDE_EXPERIMENTS_DIR_NAME`` there.
"""

# Standard library imports.
from pathlib import Path, PurePosixPath

# Microdrop utils imports.
from microdrop_utils.file_handler import is_unsafe_path_part

# Local imports.
from ..consts import OUTSIDE_EXPERIMENTS_DIR_NAME, PORTABLE_EXPERIMENTS_DIR_NAME


def mirror_location(remote_path, mirror_root, experiment_name):
    """Return where the portable's ``remote_path`` is copied from and to.

    Parameters
    ----------
    remote_path : str
        The file's absolute POSIX path on the portable.
    mirror_root : Path
        This computer's copy of the portable's experiments folder.
    experiment_name : str
        The portable's current experiment folder name ("" unknown).

    Returns
    -------
    tuple of (str, Path, str)
        The folder on the portable and the one here that the file sits
        under, and its POSIX path under each: from its experiment folder on
        when that folder is the current experiment or sits in the
        portable's experiments folder; else just its name, here under
        ``<experiment_name>/OUTSIDE_EXPERIMENTS_DIR_NAME``.

    Raises
    ------
    ValueError
        When ``remote_path`` is not absolute, has a part that could leave
        ``mirror_root``, or names a folder rather than a file.
    """
    remote = PurePosixPath(remote_path)

    if not remote.is_absolute():
        raise ValueError(f"Not an absolute path on the portable: {remote_path!r}")

    parts = remote.parts[1:]

    if not parts or any(is_unsafe_path_part(part) for part in parts):
        raise ValueError(f"Unsafe path from the portable: {remote_path!r}")

    # Every announced capture, recording and self-test result is a file
    # with an extension; a folder is never copied whole.
    if remote_path.endswith(("/", "/.")) or not remote.suffix:
        raise ValueError(f"Not a file path from the portable: {remote_path!r}")

    start = _experiment_start(parts, experiment_name)

    if start is not None:
        remote_root = PurePosixPath(remote.root, *parts[:start])

        return str(remote_root), Path(mirror_root), "/".join(parts[start:])

    outside = Path(mirror_root).joinpath(experiment_name, OUTSIDE_EXPERIMENTS_DIR_NAME)

    return str(remote.parent), outside, remote.name


def _experiment_start(parts, experiment_name):
    """Return the index of a portable path's experiment folder among its
    parts (no root); None when it is in no experiment."""
    folders = parts[:-1]

    if experiment_name and experiment_name in folders:
        return _last_index(folders, experiment_name)

    if PORTABLE_EXPERIMENTS_DIR_NAME in folders:
        start = _last_index(folders, PORTABLE_EXPERIMENTS_DIR_NAME) + 1

        # A file straight in the experiments folder has no experiment.
        if start < len(folders):
            return start

    return None


def _last_index(items, item):
    return len(items) - 1 - items[::-1].index(item)
