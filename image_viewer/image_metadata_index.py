# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Thread-safe per-file-version index of each discovered image's searchable
embedded metadata, so filtering never repeats header IO on the GUI thread.

Qt-free: the header text reader (``metadata.read_png_text`` in the app) is
handed in.
"""

# Standard library imports.
import threading
from pathlib import Path

# Enthought library imports.
from traits.api import Any, Callable, HasTraits, Int

# Local imports.
from .consts import JPEG_2000_SUFFIXES
from .discovery import file_signature
from .image_filters import extract_metadata_entries


def _supports_embedded_text(path):
    """Whether ``path`` is in a format ``read_png_text`` can read embedded
    text from (every Qt-readable format, i.e. not JPEG 2000)."""
    return Path(path).suffix.lower() not in JPEG_2000_SUFFIXES


class ImageMetadataIndex(HasTraits):
    """Each discovered image's searchable embedded metadata, read once per
    version of the file: remembered by path with its
    ``discovery.file_signature`` and bounded to the current discovery, so
    only a file rewritten in place is read again. A poll that finds the
    same Image Groups (the same object) reuses the last result whole once
    every readable image of it is remembered; an explicit rescan passes
    ``refresh=True`` to check file signatures anyway.

    Thread-safe: the discovery worker and a direct rescan may share one.
    The lock guards the cache fields only, never a header read, so a
    rescan on the GUI thread does not wait behind the worker's reads, and
    a superseded scan never overwrites a newer one's cache.
    """

    #: Reads an image's embedded text chunks ({key: value}); called for
    #: formats Qt can read (all except JPEG 2000).
    read_text = Callable()

    #: Path -> (file signature, extracted entries) for the current
    #: discovery's readable images. Plain dict (swapped atomically, never
    #: mutated in place) to avoid copies and worker-thread notifications.
    _file_metadata = Any()

    #: The Image Groups object last indexed with every readable image
    #: remembered (else None), and its {path: entries}. Plain dict so
    #: cache hits return the exact same mapping object.
    _image_groups = Any(None)
    _metadata = Any(None)

    #: Monotonic counter incremented on each ``metadata_of`` scan so a
    #: slower superseded scan never commits stale cache state.
    _generation = Int(0)

    _lock = Any()

    def __file_metadata_default(self):
        return {}

    def __lock_default(self):
        return threading.Lock()

    def metadata_of(self, image_groups, refresh=False):
        """``{path: entries}`` for discovered images of ``image_groups``
        carrying metadata, reading the headers of new or rewritten images
        only.

        When ``refresh`` is False (background polls), reusing the same
        ``image_groups`` object returns the cached mapping immediately.
        When ``refresh`` is True (explicit rescans), file signatures are
        checked even if ``image_groups`` is the same object.
        """
        with self._lock:
            if not refresh and image_groups is self._image_groups:
                return self._metadata

            self._generation += 1
            generation = self._generation
            snapshot = self._file_metadata

        all_paths = list(
            dict.fromkeys(
                path
                for sessions in image_groups.values()
                for _session, paths in sessions
                for path in paths
            )
        )
        metadata = {}
        new_cache = {}
        remembered = True

        for path in all_paths:
            if not _supports_embedded_text(path):
                continue

            signature, entries, stable = self._read_entry(path, snapshot)

            if stable:
                new_cache[path] = (signature, entries)
            else:
                remembered = False

            if entries:
                metadata[path] = entries

        with self._lock:
            if generation == self._generation:
                self._file_metadata = new_cache
                self._image_groups = image_groups if remembered else None
                self._metadata = metadata

        return metadata

    def metadata_for(self, path):
        """Searchable metadata entries of the image at ``path``, reading
        its embedded text only when this version of it is not cached."""
        path = Path(path)

        if not _supports_embedded_text(path):
            return ()

        with self._lock:
            snapshot = self._file_metadata

        _signature, entries, _stable = self._read_entry(path, snapshot)

        return entries

    def _read_entry(self, path, cache):
        """Return ``(signature, entries, stable)`` for ``path``, reusing
        ``cache`` when ``path``'s signature still matches. ``stable`` is
        False when the file is missing or changed mid-read."""
        signature = file_signature(path)

        if signature is None:
            return None, (), False

        known = cache.get(path)

        if known is not None and known[0] == signature:
            return signature, known[1], True

        entries = extract_metadata_entries(self.read_text(path))
        stable = file_signature(path) == signature

        return signature, entries, stable
