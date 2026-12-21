# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Capture discovery for the image viewer: where the current experiment's
captures live, and the ordered list of those files. Pure path logic so it
stays hardware/Qt-free testable.

On a computer joined to a portable DropBot the current experiment is the
portable's, as copied here into Remote-Experiments (where its captures are
fetched to); otherwise it is this computer's own.
"""

# Standard library imports.
import calendar
import fnmatch
import os
import re
import threading
import time
from pathlib import Path

# Enthought library imports.
from traits.api import Any, Bool, Dict, Float, HasTraits, Set, Str

# Microdrop package imports.
from device_viewer.consts import CAPTURES_DIR_NAME
from microdrop_application.helpers import get_current_experiment_directory

# Microdrop utils imports.
from microdrop_utils.remote_join import joined_mirror_root

# Local imports.
from .consts import (
    CAPTURE_TIMESTAMP_FORMAT,
    DISCOVERY_FULL_WALK_INTERVAL_S,
    EXPERIMENT_LOGS_DIR_NAME,
    FOLDER_DEPTH_ANY,
    IMAGE_PATTERNS,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class TrashUnavailableError(RuntimeError):
    """The environment lacks send2trash, so nothing can be moved to the
    Recycle Bin / Trash — and nothing is ever permanently deleted instead."""


def current_experiment_directory():
    """The CURRENT experiment folder: while joined to a portable, its copy
    here under the portable's Remote-Experiments folder."""
    experiment = get_current_experiment_directory()
    mirror_root = joined_mirror_root()

    if mirror_root is None:
        return experiment

    return mirror_root / experiment.name


def current_captures_directory():
    """The captures folder of the CURRENT experiment (re-resolved on
    every call so experiment switches are picked up), or None when the
    experiment directory is unavailable (e.g. no Redis)."""
    try:
        return current_experiment_directory() / CAPTURES_DIR_NAME
    except Exception as e:
        logger.debug(f"Experiment directory unavailable: {e}")
        return None


def discover_experiments() -> list:
    """Every experiment folder alongside the current experiment:
    ``[(name, captures_path), ...]``, oldest first (by the folder's mtime).

    Rooted at the CURRENT experiment's parent (``get_current_experiment_
    directory().parent``) rather than a bare ``MicrodropPreferences()`` read
    — that instance returns the trait default, not the app's configured
    root, so it points at an empty folder. The parent of the folder the
    viewer already follows is exactly the Experiments root in use. Folders
    with no captures yet are still listed (selecting one just shows nothing)
    so the seek can walk them all. [] when the root is unavailable (no
    Redis)."""
    root = _experiments_root()

    if root is None:
        return []

    experiments = [
        (child.name, child / CAPTURES_DIR_NAME)
        for child in root.iterdir()
        if child.is_dir()
    ]
    return sorted(
        experiments, key=lambda item: (item[1].parent.stat().st_mtime, item[0])
    )


def delete_experiment(captures_path):
    """Move the experiment folder holding ``captures_path`` (a
    discover_experiments captures path) to the platform's Recycle Bin /
    Trash, where it can be restored; return the moved folder. Raises
    ValueError for the CURRENT experiment, which the app is still writing
    into, TrashUnavailableError without send2trash, and OSError
    (send2trash's TrashPermissionError included) when it cannot be trashed
    — never falls back to a permanent delete."""
    experiment = Path(captures_path).parent

    if _is_current_experiment(experiment):
        raise ValueError(
            f"'{experiment.name}' is the current experiment and cannot be "
            "deleted while it is in use."
        )

    send2trash = _send2trash()
    send2trash(str(experiment))
    logger.info(f"Moved experiment folder {experiment} to the trash")

    return experiment


def prunable_experiments():
    """The experiment folders under the Experiments root that hold
    nothing useful — at most a logs entry plus (recursively) empty
    folders such as an unused captures folder — sorted by name. Never the
    CURRENT experiment. [] when the root is unavailable (no Redis)."""
    root = _experiments_root()

    if root is None:
        return []

    prunable = []

    for child in sorted(root.iterdir(), key=lambda child: child.name):
        if not child.is_dir() or _is_current_experiment(child):
            continue

        if _holds_only_logs(child):
            prunable.append(child)

    return prunable


def prune_experiments(directories):
    """Move each of ``directories`` (prunable_experiments folders) to the
    platform's Recycle Bin / Trash, yielding each once it has moved. A
    folder already gone — trashed from the viewer meanwhile — is skipped.
    Raises TrashUnavailableError, before moving any, without send2trash. An
    OSError stops the pruning and propagates, leaving the folders before it
    trashed — never falls back to a permanent delete."""
    send2trash = _send2trash()

    for directory in directories:
        if not directory.exists():
            logger.info(f"Experiment folder {directory} is already gone")
            continue

        send2trash(str(directory))
        logger.info(f"Moved experiment folder {directory} to the trash")

        yield directory


def _send2trash():
    """The ``send2trash`` function, imported on use rather than at startup,
    so a package an environment update installs into the running app is
    picked up. Raises TrashUnavailableError when it is not installed — an
    environment older than the send2trash dependency must still start."""
    try:
        from send2trash import send2trash
    except ImportError as e:
        raise TrashUnavailableError(
            "send2trash is not installed in this environment"
        ) from e

    return send2trash


def _experiments_root():
    """The Experiments root — the CURRENT experiment's parent — or None
    when it is unavailable (no Redis) or missing."""
    try:
        root = current_experiment_directory().parent
    except Exception as e:
        logger.debug(f"Experiments root unavailable: {e}")
        return None

    return root if root.is_dir() else None


def _is_current_experiment(experiment):
    """Whether ``experiment`` is the folder the app is writing into
    (False when the experiment directory is unavailable)."""
    try:
        current = current_experiment_directory().resolve()
    except Exception as e:
        logger.debug(f"Experiment directory unavailable: {e}")
        return False

    return Path(experiment).resolve() == current


def _holds_only_logs(experiment):
    """Whether ``experiment`` holds nothing but a logs entry and folders
    with no files anywhere under them."""
    for entry in experiment.iterdir():
        if entry.name == EXPERIMENT_LOGS_DIR_NAME:
            continue

        if not entry.is_dir() or not all(path.is_dir() for path in entry.rglob("*")):
            return False

    return True


def discover_captures(directory) -> list:
    """Every image (IMAGE_PATTERNS) under ``directory``, recursively,
    oldest first (save time, with the filename — which embeds a capture's
    UTC timestamp — as tiebreak). [] when the directory is unset or
    missing."""
    if directory is None or not Path(directory).is_dir():
        return []

    images, _folder_mtimes, _sessions = _walk_captures(Path(directory))

    return [path for _mtime, _name, path in images]


def capture_sessions_root(directory):
    """The MicroDrop captures folder whose subfolders are Capture Sessions
    when ``directory`` belongs to an experiment: ``directory`` itself when
    it is a captures folder (CAPTURES_DIR_NAME), its captures subfolder
    when it is an experiment folder, else None — any other folder of
    pictures has no Capture Sessions. Both match the exact name, so e.g.
    a ``Videos`` folder holding Game Bar's ``Captures`` is no experiment,
    even on a case-blind filesystem."""
    directory = Path(directory)

    if directory.name == CAPTURES_DIR_NAME:
        return directory

    # The listed name, not ``(directory / CAPTURES_DIR_NAME).is_dir()``,
    # which a case-blind filesystem answers for any casing.
    try:
        with os.scandir(directory) as entries:
            is_experiment = any(
                entry.name == CAPTURES_DIR_NAME and entry.is_dir() for entry in entries
            )
    except OSError as error:
        logger.debug(f"Cannot list {directory}: {error}")

        return None

    return directory / CAPTURES_DIR_NAME if is_experiment else None


def max_folder_depth(folder_depth):
    """The walk's ``max_depth`` for a Folder depth choice
    (FOLDER_DEPTH_CHOICES): None for FOLDER_DEPTH_ANY, else its number."""
    return None if folder_depth == FOLDER_DEPTH_ANY else int(folder_depth)


def _walk_captures(root, sessions_root=None, max_depth=None):
    """One ``os.scandir`` pass over ``root``, matching every IMAGE_PATTERNS
    pattern at once, descending at most ``max_depth`` folder levels below
    ``root`` (0: ``root``'s own images only; None: every level). The limit
    cuts the walk itself, so folders past it are never listed. It counts
    from ``root`` for an experiment too, Capture Sessions included (a
    browsed captures folder's ``session_2/fluorescence/cy5`` images sit 3
    levels down). Returns ``(images, folder_mtimes, sessions)``:

    - ``images``: ``(mtime, name, path)`` per image, oldest first;
    - ``folder_mtimes``: ``{folder: st_mtime_ns}`` for every folder walked,
      each read (with ``os.stat``, as the change check reads it) before
      the folder is listed, so a file landing mid-walk leaves a stale
      mtime behind and the next check walks again;
    - ``sessions``: names of the folders directly under ``sessions_root``
      (capture_sessions_root; None for no sessions) that are Capture
      Sessions — those holding subfolders (a capture-chain burst always
      holds its ``16bit_raw`` dir). Such a folder of files only is an
      Image Group instead (e.g. the legacy flat ``captures/16bit_raw``).
    """
    images = []
    folder_mtimes = {}
    sessions = set()

    # (folder, its name when it sits directly under sessions_root, else
    # None, its levels below root).
    pending = [(root, None, 0)]

    while pending:
        folder, session_name, depth = pending.pop()
        descend = max_depth is None or depth < max_depth

        try:
            folder_mtimes[folder] = os.stat(folder).st_mtime_ns

            with os.scandir(folder) as entries:
                entries = list(entries)
        except OSError as error:
            # An unreadable or vanished subfolder only hides its own
            # images, as the recursive glob this replaces did.
            logger.debug(f"Skipping unreadable folder {folder}: {error}")
            continue

        for entry in entries:
            if entry.is_dir(follow_symlinks=False):
                candidate = entry.name if folder == sessions_root else None

                if descend:
                    pending.append((Path(entry.path), candidate, depth + 1))

                # Seen whether or not the limit lets the walk descend, so
                # a session whose subfolders lie past it stays a session.
                if session_name is not None:
                    sessions.add(session_name)

            elif entry.is_file() and _is_image_name(entry.name):
                images.append((entry.stat().st_mtime, entry.name, Path(entry.path)))

    images.sort(key=lambda image: image[:2])

    return images, folder_mtimes, sessions


def _is_image_name(name):
    """Whether ``name`` matches an IMAGE_PATTERNS pattern (case-blind on
    Windows, like the filesystem)."""
    return any(fnmatch.fnmatch(name, pattern) for pattern in IMAGE_PATTERNS)


#: The Capture Session of images outside any session folder (the device
#: viewer's flat captures, the legacy flat ``captures/16bit_raw`` layout).
UNGROUPED_BURST = "ungrouped"

#: The Image Group of images saved straight into a session (or the
#: captures folder itself) rather than into a type subfolder.
NO_IMAGE_GROUP = "None"

#: The Image Group of an experiment folder's images outside its captures
#: folder, and the head of their subfolders' groups ("./logs"), so they
#: never share a group with the captures' own ("logs", NO_IMAGE_GROUP).
EXPERIMENT_FOLDER_GROUP = "."


def file_signature(path):
    """``(size, mtime_ns)`` of a file — what changes while it is being
    written — or None when it cannot be read."""
    try:
        stat = Path(path).stat()
    except OSError:
        return None

    return stat.st_size, stat.st_mtime_ns


def _path_key(path):
    """``path`` spelled one way: the capture event and the folder walk
    may differ in slashes or (on Windows) case."""
    return os.path.normcase(str(Path(path)))


class CaptureReadiness(HasTraits):
    """Holds back capture files that may still be being written, so a
    discovery poll never offers a half-written PNG for loading.

    A file is ready once its mtime is at least ``settle_seconds`` old and
    its size and mtime match what the previous scan saw (a file new to
    this scan has nothing to match). A held-back file is offered on a
    later scan, once its writer has been quiet that long. Files their
    writer reports complete skip the wait. Thread-safe: scans run on the
    discovery worker while the capture event marks files on the GUI
    thread.
    """

    #: How long a file must go unmodified before it counts as written —
    #: one discovery poll interval.
    settle_seconds = Float()

    #: Whether the last scan held a file back. Its next scan must look at
    #: the files again: a file finishing its write need not touch its
    #: folder's mtime, so a cached walk would hide it indefinitely.
    holding = Bool(False)

    #: path -> file_signature as the previous scan saw it.
    _previous = Dict()

    #: Paths their writer reported complete (the device viewer's capture
    #: event): ready at once.
    _complete = Set(Str)

    _lock = Any()

    def __lock_default(self):
        return threading.Lock()

    def mark_complete(self, path):
        with self._lock:
            self._complete.add(_path_key(path))

    def ready_paths(self, paths, now=None):
        """``paths`` (order kept) less those that may still be being
        written. One stat per path; remembers this scan's signatures for
        the next."""
        now = time.time() if now is None else now
        observed = {}
        ready = []

        with self._lock:
            for path in paths:
                signature = file_signature(path)

                if signature is None:
                    continue

                observed[path] = signature

                if self._is_ready(path, signature, now):
                    ready.append(path)

            self._previous = observed
            self._complete = {_path_key(path) for path in observed} & self._complete
            self.holding = len(ready) < len(observed)

        return ready

    def _is_ready(self, path, signature, now):
        if _path_key(path) in self._complete:
            return True

        _size, mtime_ns = signature
        settled = now - mtime_ns / 1e9 >= self.settle_seconds

        return settled and self._previous.get(path, signature) == signature


def discover_image_groups(directory, readiness=None, max_depth=None):
    """The captures under ``directory`` by Image Group, each split into
    Capture Sessions: ``{image_group: [(session, [paths...]), ...]}``,
    sessions oldest first (by their first image's save time), images
    within a session oldest first. {} when the directory is unset or
    missing. A :class:`CaptureReadiness` leaves out files that may still
    be being written; ``max_depth`` limits the folder levels searched
    below ``directory`` (see _walk_captures).

    An image's folders below the experiment's captures folder
    (capture_sessions_root) place it: none -> no session,
    ``NO_IMAGE_GROUP``; a session folder first -> that session, with the
    folders below it (if any) as the group; otherwise the folders are the
    group, outside any session. Every other image is outside any session:
    browsing an experiment folder, its folders below ``directory`` under
    ``EXPERIMENT_FOLDER_GROUP`` are its group ("./logs", "." when loose);
    browsing any other folder of pictures, those folders alone
    ("2024/trip", ``NO_IMAGE_GROUP`` when loose)."""
    if directory is None or not Path(directory).is_dir():
        return {}

    root = Path(directory)
    image_groups, _sessions_root, _folder_mtimes, _saved_at = _image_groups_of(
        root, readiness, max_depth
    )

    return image_groups


def _image_groups_of(root, readiness=None, max_depth=None):
    """discover_image_groups for an existing ``root``, plus the
    capture_sessions_root it used, the walk's ``folder_mtimes`` and each
    discovered image's ``saved_at`` (``{path: st_mtime}``)."""
    sessions_root = capture_sessions_root(root)
    images, folder_mtimes, sessions = _walk_captures(root, sessions_root, max_depth)
    saved_at = {}
    groups: dict = {}

    if readiness is not None:
        ready = set(readiness.ready_paths([image[2] for image in images]))
        images = [image for image in images if image[2] in ready]

    for mtime, _name, path in images:
        saved_at[path] = mtime
        session = UNGROUPED_BURST

        if sessions_root is not None and path.is_relative_to(sessions_root):
            folders = path.relative_to(sessions_root).parts[:-1]

            if folders and folders[0] in sessions:
                session, folders = folders[0], folders[1:]

            group = "/".join(folders) or NO_IMAGE_GROUP

        elif sessions_root is not None:
            folders = path.relative_to(root).parts[:-1]
            group = "/".join((EXPERIMENT_FOLDER_GROUP, *folders))

        else:
            folders = path.relative_to(root).parts[:-1]
            group = "/".join(folders) or NO_IMAGE_GROUP

        groups.setdefault(group, {}).setdefault(session, []).append(path)

    image_groups = {
        group: sorted(
            by_session.items(),
            key=lambda item: (saved_at[item[1][0]], item[0]),
        )
        for group, by_session in groups.items()
    }

    return image_groups, sessions_root, folder_mtimes, saved_at


class CaptureFolderWatch(HasTraits):
    """discover_image_groups for a polled folder that skips the walk while
    no folder under it has changed — one stat per folder instead of a
    listing of every file.

    A folder's mtime moves when entries are added to, removed from or
    renamed in it, NOT when a file's contents change: a file rewritten in
    place keeps its old save time (and place in the order) until the next
    walk. Some filesystems never move it at all, hence a walk at least
    every ``full_walk_interval_s`` regardless. Nor is it skipped while a
    :class:`CaptureReadiness` is holding files back, which only a fresh
    scan can release, or when asked for another ``max_depth``.
    Thread-safe: the discovery worker and a direct rescan may share one.
    """

    #: Longest the cached result is reused without a walk (s).
    full_walk_interval_s = Float(DISCOVERY_FULL_WALK_INTERVAL_S)

    #: The folder the cached result is for (None before the first walk).
    _root = Any(None)

    #: The max_depth the cached result was walked to (None: every level).
    _max_depth = Any(None)

    #: Every folder of the last walk -> its st_mtime_ns at the time.
    _folder_mtimes = Dict()

    #: The last walk's discover_image_groups result.
    _image_groups = Any()

    #: The last walk's ``{path: st_mtime}`` map.
    _image_mtimes = Any()

    #: The capture_sessions_root the last walk used.
    _sessions_root = Any(None)

    #: time.monotonic() of the last walk.
    _walked_at = Float()

    _lock = Any()

    def __lock_default(self):
        return threading.Lock()

    def discover(self, directory, readiness=None, max_depth=None):
        """``(image_groups, sessions_root)``: discover_image_groups(
        ``directory``, ``readiness``, ``max_depth``) and the
        capture_sessions_root it used (None: no Capture Sessions), from one
        walk so the two always agree — reusing the last result (the same
        objects) while nothing under it has changed."""
        image_groups, sessions_root, _image_mtimes = self.discover_with_mtimes(
            directory, readiness, max_depth
        )

        return image_groups, sessions_root

    def discover_with_mtimes(self, directory, readiness=None, max_depth=None):
        """``(image_groups, sessions_root, image_mtimes)``: like
        :meth:`discover`, also returning the walk's ``{path: st_mtime}``
        so merging Image Groups for "All" does not re-stat every file."""
        if directory is None or not Path(directory).is_dir():
            return {}, None, {}

        root = Path(directory)

        with self._lock:
            holding = readiness is not None and readiness.holding

            if holding or not self._is_unchanged(root, max_depth):
                (
                    self._image_groups,
                    self._sessions_root,
                    self._folder_mtimes,
                    self._image_mtimes,
                ) = _image_groups_of(root, readiness, max_depth)
                self._root = root
                self._max_depth = max_depth
                self._walked_at = time.monotonic()

            return self._image_groups, self._sessions_root, self._image_mtimes

    def _is_unchanged(self, root, max_depth):
        if root != self._root or max_depth != self._max_depth:
            return False

        if time.monotonic() - self._walked_at >= self.full_walk_interval_s:
            return False

        for folder, mtime_ns in self._folder_mtimes.items():
            try:
                if os.stat(folder).st_mtime_ns != mtime_ns:
                    return False
            except OSError:
                return False

        return True


def merge_image_groups(image_groups, saved_at=None) -> list:
    """Every Image Group's images merged per Capture Session — the "All"
    choice: ``[(session, [paths...]), ...]`` in discover_image_groups'
    order (sessions oldest first, images within a session oldest first).

    When ``saved_at`` (``{path: st_mtime}`` from discovery) is given, cached
    modified times are used instead of re-statting every path on disk."""
    merged: dict = {}

    for sessions in image_groups.values():
        for session, paths in sessions:
            merged.setdefault(session, []).extend(paths)

    fallback: dict = {}

    def _mtime(path):
        if saved_at is not None:
            mtime = saved_at.get(path)

            if mtime is not None:
                return mtime

        mtime = fallback.get(path)

        if mtime is None:
            mtime = path.stat().st_mtime
            fallback[path] = mtime

        return mtime

    by_session = [
        (session, sorted(paths, key=lambda path: (_mtime(path), path.name)))
        for session, paths in merged.items()
    ]

    return sorted(by_session, key=lambda item: (_mtime(item[1][0]), item[0]))


def sanitize_label(label: str) -> str:
    """A label reduced to a filename-safe form: alnum plus space/dash/
    underscore are kept, then spaces become underscores. An empty result
    falls back to "capture"."""
    clean = "".join(c for c in label if c.isalnum() or c in (" ", "-", "_")).strip()

    return clean.replace(" ", "_") or "capture"


def utc_stamp() -> str:
    """UTC timestamp in the shared capture-filename format."""
    return time.strftime(CAPTURE_TIMESTAMP_FORMAT, time.gmtime())


#: The utc_stamp() pattern as it appears inside capture filenames.
CAPTURE_TIMESTAMP_PATTERN = re.compile(r"\d{4}_\d{2}_\d{2}-\d{2}_\d{2}_\d{2}")

#: The standalone fluorescence app's stamp (dashes and underscores
#: swapped relative to utc_stamp's) — LOCAL time, which is the clock
#: that app wrote, where utc_stamp writes UTC.
LEGACY_TIMESTAMP_PATTERN = re.compile(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}")
LEGACY_TIMESTAMP_FORMAT = "%Y-%m-%d_%H-%M-%S"


def capture_timestamp(path) -> float:
    """Capture time (epoch seconds) embedded in the filename by
    capture_service.utc_stamp() — or by the standalone app's local
    stamp, for folders imported from it — falling back to the file's
    mtime for names without a stamp or an impossible one (e.g. a
    mangled "13_45" month/day); 0.0 when neither exists."""
    name = Path(path).name
    match = CAPTURE_TIMESTAMP_PATTERN.search(name)
    if match:
        try:
            return float(
                calendar.timegm(time.strptime(match.group(0), CAPTURE_TIMESTAMP_FORMAT))
            )
        except ValueError:
            pass
    match = LEGACY_TIMESTAMP_PATTERN.search(name)
    if match:
        try:
            return time.mktime(time.strptime(match.group(0), LEGACY_TIMESTAMP_FORMAT))
        except (ValueError, OverflowError):
            pass
    try:
        return Path(path).stat().st_mtime
    except OSError:
        return 0.0
