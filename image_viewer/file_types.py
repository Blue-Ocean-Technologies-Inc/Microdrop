# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Image file types for the Experiments section's File type filter: each
discovered image's type (a PNG's by its bit depth, any other by its
extension), how many there are of each, and the Image Groups narrowed to
the types shown.

Qt-free: the PNG header read (``metadata.read_bits_per_channel`` in the
app) is handed in.
"""

# Standard library imports.
import threading
from collections import Counter
from pathlib import Path

# Enthought library imports.
from traits.api import Any, Callable, Dict, HasTraits

# Local imports.
from .consts import (
    FILE_TYPE_OF_SUFFIX,
    FILE_TYPE_PNG_8_BIT,
    FILE_TYPE_PNG_16_BIT,
    IMAGE_FILE_TYPES,
    PNG_8_BIT_MAX_BITS,
    PNG_SUFFIX,
)
from .discovery import file_signature


def file_type_of(path, bits_per_channel):
    """The file type of the image at ``path``: a PNG's by the bit depth
    ``bits_per_channel(path)`` reads from its header (see
    :func:`png_file_type`), any other's by its extension; '' for an
    extension no type covers."""
    suffix = Path(path).suffix.lower()

    if suffix != PNG_SUFFIX:
        return FILE_TYPE_OF_SUFFIX.get(suffix, "")

    return png_file_type(bits_per_channel(path))


def png_file_type(bits):
    """The file type of a PNG holding ``bits`` per channel. One whose
    header could not be read (None) counts as 8-bit."""
    if bits is not None and bits > PNG_8_BIT_MAX_BITS:
        return FILE_TYPE_PNG_16_BIT

    return FILE_TYPE_PNG_8_BIT


def count_file_types(file_types):
    """How many images there are of each type in ``file_types`` ({path:
    type}), in IMAGE_FILE_TYPES order; types without any are left out."""
    counts = Counter(file_types.values())

    return {
        file_type: counts[file_type]
        for file_type in IMAGE_FILE_TYPES
        if counts[file_type]
    }


def filter_image_groups(image_groups, file_types, hidden_types):
    """``image_groups`` (discovery.discover_image_groups) holding only the
    images whose type in ``file_types`` ({path: type}) is not one of
    ``hidden_types``: a session left without images drops out, and so does
    a group left without sessions. An image of no known type is kept.
    ``image_groups`` itself when nothing is hidden."""
    hidden = set(hidden_types)

    if not hidden:
        return image_groups

    narrowed = {}

    for group, sessions in image_groups.items():
        kept = []

        for session, paths in sessions:
            shown = [path for path in paths if file_types.get(path, "") not in hidden]

            if shown:
                kept.append((session, shown))

        if kept:
            narrowed[group] = kept

    return narrowed


class ImageFileTypeIndex(HasTraits):
    """Each discovered image's file type, a PNG's header read once per
    version of the file: remembered by path with its
    discovery.file_signature, across experiment switches, so only a file
    rewritten in place is read again. A PNG whose header cannot be read
    counts as 8-bit meanwhile and is not remembered, so the next discovery
    reads it again. A poll that finds the same Image Groups (the same
    object) reuses the last result whole once every PNG of it is
    remembered.

    Thread-safe: the discovery worker and a direct rescan may share one.
    The lock guards the dicts only, never a header read, so a rescan on
    the GUI thread does not wait behind the worker's reads."""

    #: Reads the bits per channel from an image's header (no pixel
    #: decode), None when it cannot; called for PNGs only.
    bits_per_channel = Callable()

    #: PNG path -> (file signature, file type) of each header read.
    _png_types = Dict()

    #: The Image Groups object last indexed with every PNG remembered
    #: (else None), and its {path: type}.
    _image_groups = Any()
    _file_types = Dict()

    _lock = Any()

    def __lock_default(self):
        return threading.Lock()

    def file_types_of(self, image_groups):
        """{path: file type} for every image of ``image_groups``, reading
        the headers of new or rewritten PNGs only."""
        with self._lock:
            if image_groups is self._image_groups:
                return self._file_types

        file_types = {
            path: self.file_type(path)
            for sessions in image_groups.values()
            for _session, paths in sessions
            for path in paths
        }

        with self._lock:
            remembered = all(
                path in self._png_types
                for path in file_types
                if Path(path).suffix.lower() == PNG_SUFFIX
            )
            self._image_groups = image_groups if remembered else None
            self._file_types = file_types

        return file_types

    def file_type(self, path):
        """The file type of the image at ``path`` (:func:`file_type_of`),
        reading a PNG's header only when this version of it was not read
        before."""
        suffix = Path(path).suffix.lower()

        if suffix != PNG_SUFFIX:
            return FILE_TYPE_OF_SUFFIX.get(suffix, "")

        signature = file_signature(path)

        with self._lock:
            known = self._png_types.get(path)

        if known is not None and known[0] == signature:
            return known[1]

        bits = self.bits_per_channel(path)
        file_type = png_file_type(bits)

        with self._lock:
            if bits is None or signature is None:
                self._png_types.pop(path, None)
            else:
                self._png_types[path] = (signature, file_type)

        return file_type
