# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The user's own annotations of an experiment — its favourite mark,
free-text notes, and a note per image — kept in a small JSON sidecar in
the experiment folder, so they travel with the data. Qt-free.

The sidecar sits beside the captures folder, never in it, and is not an
image, so capture discovery never lists it.
"""

# Standard library imports.
import os
from pathlib import Path

# Microdrop utils imports.
from microdrop_utils.json_state_file import read_json_state, write_json_state

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: The sidecar file inside each experiment folder.
EXPERIMENT_NOTES_FILENAME = "experiment_notes.json"

#: Appended to an unreadable sidecar's name when a save sets it aside.
UNREADABLE_SUFFIX = ".unreadable"

#: The sidecar's keys: the favourite mark (a bool), the notes (text), and
#: the image notes (image path relative to the experiment folder, with
#: forward slashes -> text).
FAVOURITE_KEY = "favourite"
NOTES_KEY = "notes"
IMAGE_NOTES_KEY = "image_notes"

#: Prefix of a favourite's label in the Experiment dropdown.
FAVOURITE_LABEL_PREFIX = "★ "


def experiment_label(name, favourite):
    """The Experiment dropdown's label for ``name``: starred when it is a
    favourite."""
    return f"{FAVOURITE_LABEL_PREFIX}{name}" if favourite else name


def read_experiment_notes(experiment_directory):
    """``(favourite, notes)`` saved for the experiment folder; ``(False,
    "")`` when it has no sidecar or an unreadable one."""
    state = read_json_state(Path(experiment_directory) / EXPERIMENT_NOTES_FILENAME)

    if state is None:
        return False, ""

    notes = state.get(NOTES_KEY)

    return state.get(FAVOURITE_KEY) is True, notes if isinstance(notes, str) else ""


def read_image_note(experiment_directory, image_key):
    """The note saved for the image at ``image_key`` (its path relative to
    the experiment folder); "" when it has none."""
    note = _read_image_notes(experiment_directory).get(image_key)

    return note if isinstance(note, str) else ""


def save_image_note(experiment_directory, image_key, note):
    """Save ``note`` as the note of the image at ``image_key``, keeping the
    other images' notes; an empty note removes the image's entry. Returns
    whether it was saved."""
    image_notes = _read_image_notes(experiment_directory)

    if note:
        image_notes[image_key] = note
    else:
        image_notes.pop(image_key, None)

    return save_experiment_notes(experiment_directory, image_notes=image_notes)


def _read_image_notes(experiment_directory):
    """The sidecar's image notes as a new dict; ``{}`` when it has none."""
    state = read_json_state(Path(experiment_directory) / EXPERIMENT_NOTES_FILENAME)
    image_notes = None if state is None else state.get(IMAGE_NOTES_KEY)

    return dict(image_notes) if isinstance(image_notes, dict) else {}


def save_experiment_notes(experiment_directory, **changes):
    """Save ``changes`` (``favourite=``, ``notes=``, ``image_notes=``) into
    the experiment folder's sidecar, keeping its other keys. Returns whether
    it was saved.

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

    state.update(changes)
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


def favourite_experiment_names(experiments):
    """The names of ``experiments`` (discover_experiments' ``[(name,
    captures_path), ...]``) marked favourite."""
    return {
        name
        for name, captures in experiments
        if read_experiment_notes(Path(captures).parent)[0]
    }
