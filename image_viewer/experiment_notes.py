# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The user's own annotations of an experiment — its favourite mark, its
coloured tags, free-text notes, and a note per image — kept in a small
JSON sidecar in the experiment folder, so they travel with the data.
Qt-free.

The sidecar sits beside the captures folder, never in it, and is not an
image, so capture discovery never lists it. A browsed folder outside every
experiment keeps the same sidecar, holding only its images' notes, in the
folder itself; writing it leaves the folder's times as they were, so the
capture watch does not take it for new captures.
"""

# Standard library imports.
import os
from pathlib import Path

# Microdrop utils imports.
from microdrop_utils.json_state_file import read_json_state, write_json_state

# Local imports.
from .consts import (
    EXPERIMENT_NOTES_FILENAME,
    FAVOURITE_KEY,
    FAVOURITE_LABEL_PREFIX,
    IMAGE_NOTES_KEY,
    NOTES_KEY,
    TAG_LABEL_SEPARATOR,
    TAGS_KEY,
    UNREADABLE_SUFFIX,
)
from .experiment_tags import parse_tags, tags_to_json

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def experiment_label(name, favourite, tag_names=()):
    """The Experiment dropdown's label for ``name``: starred when it is a
    favourite, its ``tag_names`` after it as plain text."""
    label = f"{FAVOURITE_LABEL_PREFIX}{name}" if favourite else name

    if tag_names:
        label += f"{TAG_LABEL_SEPARATOR}{', '.join(tag_names)}"

    return label


def read_favourite(experiment_directory):
    """Whether the experiment folder is marked favourite; False when it
    has no sidecar or an unreadable one."""
    return _read_sidecar(experiment_directory).get(FAVOURITE_KEY) is True


def read_experiment_tags(experiment_directory):
    """The experiment folder's tags, ``[(name, colour), ...]`` with the
    colours it stores; ``[]`` when it has none."""
    return parse_tags(_read_sidecar(experiment_directory).get(TAGS_KEY))


def read_experiment_notes(experiment_directory):
    """The notes saved for the experiment folder; "" when it has none."""
    notes = _read_sidecar(experiment_directory).get(NOTES_KEY)

    return notes if isinstance(notes, str) else ""


def read_image_note(experiment_directory, image_key):
    """The note saved for the image at ``image_key`` (its path relative to
    the experiment folder, or to the browsed folder outside every
    experiment); "" when it has none."""
    image_notes = _image_notes(_read_sidecar(experiment_directory).get(IMAGE_NOTES_KEY))
    note = image_notes.get(image_key)

    return note if isinstance(note, str) else ""


def save_favourite(experiment_directory, favourite):
    """Save the experiment folder's favourite mark. Returns whether it was
    saved."""
    return _save_sidecar(experiment_directory, FAVOURITE_KEY, lambda _old: favourite)


def save_experiment_tags(experiment_directory, tags):
    """Save ``tags`` (``[(name, colour), ...]``) as the experiment folder's
    tags. Returns whether they were saved."""
    return _save_sidecar(
        experiment_directory, TAGS_KEY, lambda _old: tags_to_json(tags)
    )


def save_experiment_notes(experiment_directory, notes):
    """Save the experiment folder's notes. Returns whether they were
    saved."""
    return _save_sidecar(experiment_directory, NOTES_KEY, lambda _old: notes)


def save_image_note(experiment_directory, image_key, note):
    """Save ``note`` as the note of the image at ``image_key``, keeping the
    other images' notes; an empty note removes the image's entry. Returns
    whether it was saved."""

    def with_note(old_image_notes):
        image_notes = _image_notes(old_image_notes)

        if note:
            image_notes[image_key] = note
        else:
            image_notes.pop(image_key, None)

        return image_notes

    return _save_sidecar(experiment_directory, IMAGE_NOTES_KEY, with_note)


def favourite_experiment_names(experiments):
    """The names of ``experiments`` (discover_experiments' ``[(name,
    captures_path), ...]``) marked favourite."""
    return {
        name for name, captures in experiments if read_favourite(Path(captures).parent)
    }


def _read_sidecar(experiment_directory):
    """The experiment folder's sidecar; ``{}`` when it has none or an
    unreadable one."""
    state = read_json_state(Path(experiment_directory) / EXPERIMENT_NOTES_FILENAME)

    return {} if state is None else state


def _image_notes(value):
    """The sidecar's image notes ``value`` as a new dict; ``{}`` when it
    holds none."""
    return dict(value) if isinstance(value, dict) else {}


def _save_sidecar(experiment_directory, key, new_value):
    """Set the sidecar's ``key`` to ``new_value(its current value, None
    without one)``, keeping its other keys. Returns whether it was saved.

    An unreadable sidecar is set aside rather than overwritten, so
    whatever it still holds can be recovered by hand.

    The experiment list is ordered by folder mtime, which writing a file
    into the folder moves, so the folder's times are put back afterwards:
    annotating an old experiment must not make it the newest."""
    directory = Path(experiment_directory)
    path = directory / EXPERIMENT_NOTES_FILENAME

    try:
        folder_times = directory.stat()
    except OSError as error:
        logger.error(f"Cannot save experiment notes in {directory}: {error}")

        return False

    state = read_json_state(path)

    if state is None:
        state = {}

        if path.is_file() and not _set_aside_unreadable(path):
            return False

    state[key] = new_value(state.get(key))
    saved = write_json_state(path, state)

    try:
        os.utime(directory, ns=(folder_times.st_atime_ns, folder_times.st_mtime_ns))
    except OSError as error:
        logger.warning(f"Could not restore the modified time of {directory}: {error}")

    return saved


def _set_aside_unreadable(path):
    """Rename the unreadable sidecar at ``path`` out of the way; returns
    whether it was moved."""
    kept = path.with_name(f"{path.name}{UNREADABLE_SUFFIX}")

    try:
        path.replace(kept)
    except OSError as error:
        logger.error(f"Unreadable experiment notes {path} left in place: {error}")

        return False

    logger.error(
        f"Experiment notes {path} were unreadable; kept as {kept.name}, "
        "starting a new file"
    )

    return True
