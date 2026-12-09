# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# (C) Copyright 2026-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Generate demo experiments for the image viewer's File type filter (#1262).

Writes two experiments into the Experiments root the running viewer lists
(the CURRENT experiment's parent, read through Redis), or under ``--root``:

- ``..._file_types_demo_A`` holds every type — PNG 16-bit, PNG 8-bit, JPEG,
  JPEG 2000 (.jp2 and .j2k), TIFF (8 and 16 bit) and BMP, some with
  upper-case extensions — in single-type folders (unticking the type hides
  the folder), mixed folders, images at the captures root, three capture
  sessions (``burst_1``, ``burst_2``, ``session_2``) nested two and three
  levels deep, an empty folder and a folder holding only ``notes.txt``.
- ``..._file_types_demo_B`` holds only PNG 8-bit and JPEG, so the File type
  list differs between the two.

It also writes a plain picture folder beside the root (or at ``--custom``),
no captures folder, nested ``2024/trip``, ``2024/lab/microscope`` and
``scans``, to open with the viewer's folder button. Every image has its
format and folder burned in, so they can be told apart.

    pixi run python -m image_viewer.demos.file_types_demo [--root DIR] [--custom DIR]
"""

# Standard library imports.
import argparse
import calendar
import io
import os
import time
from pathlib import Path

# Third-party imports.
import cv2
import numpy as np

# Microdrop package imports.
from device_viewer.consts import CAPTURES_DIR_NAME

# Local imports.
from ..consts import CAPTURE_TIMESTAMP_FORMAT

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Image size (width, height) — small, so writing them is quick.
FRAME_SIZE = (320, 240)

#: Seconds between the captures of a folder, and between sessions.
FRAME_INTERVAL_S = 20
SESSION_INTERVAL_S = 600

#: The first experiment's first capture (UTC), as its folder name stamp.
FIRST_EXPERIMENT_STAMP = "2026_12_08-20_00_00"

#: Seconds between the two experiments' first captures.
EXPERIMENT_GAP_S = 3600

#: The kinds of image written: (label, extension, 16 bit). A kind's
#: extension may carry upper case; the filter must match it regardless.
PNG16 = ("PNG 16-bit", ".png", True)
PNG16_UPPER = ("PNG 16-bit", ".PNG", True)
PNG8 = ("PNG 8-bit", ".png", False)
PNG8_UPPER = ("PNG 8-bit", ".PNG", False)
JPEG = ("JPEG", ".jpg", False)
JPEG_LONG = ("JPEG", ".jpeg", False)
JPEG_UPPER = ("JPEG", ".JPG", False)
JP2 = ("JPEG 2000", ".jp2", False)
J2K = ("JPEG 2000", ".j2k", False)
TIFF8 = ("TIFF 8-bit", ".tif", False)
TIFF16 = ("TIFF 16-bit", ".tiff", True)
TIFF16_UPPER = ("TIFF 16-bit", ".TIFF", True)
BMP = ("BMP", ".bmp", False)

#: Experiment A: (folder under captures, session index for timestamps,
#: kinds in capture order). "" is the captures root itself.
EXPERIMENT_A = (
    ("", 0, (PNG8, PNG8, PNG8, JPEG_UPPER, JPEG)),
    ("16bit_raw", 0, (PNG16,) * 5 + (PNG16_UPPER,)),
    ("display", 0, (PNG8,) * 4 + (PNG8_UPPER, PNG8_UPPER)),
    ("jpeg_preview", 0, (JPEG, JPEG, JPEG_LONG, JPEG_LONG, JPEG_UPPER)),
    ("jp2_archive", 0, (JP2,) * 5 + (J2K,)),
    ("tiff_export", 0, (TIFF8, TIFF8, TIFF8, TIFF16, TIFF16, TIFF16_UPPER)),
    ("bmp_snapshots", 0, (BMP,) * 5),
    ("mixed_formats", 0, (PNG16, PNG8, JPEG, JP2, J2K, TIFF8, TIFF16, BMP)),
    ("burst_1", 1, (PNG8,) * 5),
    ("burst_1/16bit_raw", 1, (PNG16,) * 6),
    ("burst_2/16bit_raw", 2, (PNG16,) * 5),
    ("burst_2/display", 2, (JPEG,) * 5),
    ("session_2/fluorescence/cy5", 3, (TIFF16,) * 6),
    ("session_2/fluorescence/fam", 3, (JP2,) * 4 + (J2K,)),
    ("session_2/brightfield", 3, (BMP, BMP, BMP, PNG8, PNG8, PNG8)),
)

#: Experiment B: PNG 8-bit and JPEG only.
EXPERIMENT_B = (
    ("", 0, (PNG8,) * 5),
    ("jpeg_preview", 0, (JPEG,) * 4 + (JPEG_UPPER,)),
    ("burst_1/display", 1, (PNG8,) * 5),
    ("burst_1/preview", 1, (JPEG,) * 5),
)

#: A plain picture folder, not an experiment (no captures folder), picked
#: with the viewer's folder button: (folder, kinds); "" is its top.
CUSTOM_FOLDER = (
    ("", (JPEG_UPPER, PNG8)),
    ("2024/trip", (JPEG, JPEG_UPPER, JPEG_LONG, PNG8, BMP)),
    ("2024/lab/microscope", (PNG16, PNG16, TIFF16, TIFF16_UPPER, JP2)),
    ("scans", (TIFF8, TIFF8, BMP, J2K, PNG8_UPPER)),
)

#: The custom folder's name, beside the Experiments root.
CUSTOM_FOLDER_NAME = "file_types_demo_custom_pictures"

#: Folders written without images: an empty one, and one of notes only.
EMPTY_FOLDER = "empty_folder"
NOTES_FOLDER = "notes_only"
NOTES_TEXT = "Not an image: the viewer lists no Image Group for this folder.\n"


def default_experiments_root():
    """The Experiments root the running viewer lists: the CURRENT
    experiment's parent, as image_viewer.discovery resolves it."""
    # Imported here: it reads Redis, which --root does without.
    from ..discovery import current_experiment_directory

    return current_experiment_directory().parent


def synthetic_frame(label, folder, index, sixteen_bit, rng):
    """A frame of glowing drops on a gradient, ``label`` and ``folder``
    burned in; uint16 when ``sixteen_bit``, else uint8, both BGR."""
    width, height = FRAME_SIZE
    x_ramp = np.linspace(0.15, 0.45, width, dtype=np.float32)
    frame = np.tile(x_ramp, (height, 1))

    yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)

    for column in range(3):
        cx = 60 + column * 100 + 8 * index
        cy = 150
        radius = 28 + 3 * column
        drop = np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * radius**2))
        frame += 0.5 * drop * (0.4 + 0.1 * index)

    frame += rng.normal(0.0, 0.01, frame.shape).astype(np.float32)
    frame = np.clip(frame, 0.0, 1.0)

    scale = 65535 if sixteen_bit else 255
    dtype = np.uint16 if sixteen_bit else np.uint8
    image = cv2.cvtColor((frame * scale).astype(dtype), cv2.COLOR_GRAY2BGR)

    # Tint each family so they look different even at a glance.
    tint = {"PNG": (1.0, 1.0, 0.6), "JPE": (0.6, 1.0, 1.0), "TIF": (1.0, 0.6, 1.0)}
    image = (image * np.array(tint.get(label[:3], (1.0, 1.0, 1.0)))).astype(dtype)

    # OpenCV draws text on 8-bit images only: draw the label as a mask
    # (shadow 1, text 2) and paint it into the frame at either depth.
    mask = np.zeros((height, width), np.uint8)
    lines = (label, folder or "(captures root)", f"#{index + 1}")

    for row, text in enumerate(lines):
        origin = (10, 30 + 28 * row)
        cv2.putText(mask, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 1, 4)
        cv2.putText(mask, text, origin, cv2.FONT_HERSHEY_SIMPLEX, 0.7, 2, 2)

    image[mask == 1] = 0
    image[mask == 2] = scale

    return image


def encode_image(image, extension):
    """``image`` encoded for ``extension`` (any case). OpenCV has no .j2k
    writer, so a raw JPEG 2000 codestream comes from Pillow."""
    extension = extension.lower()

    if extension == ".j2k":
        # Imported here: only the .j2k files need it.
        from PIL import Image

        buffer = io.BytesIO()
        Image.fromarray(image[:, :, ::-1]).save(buffer, "JPEG2000", no_jp2=True)

        return buffer.getvalue()

    ok, encoded = cv2.imencode(extension, image)

    if not ok:
        raise OSError(f"cv2 could not encode a {extension} image")

    return encoded.tobytes()


def write_folder(parent, folder, start_epoch, kinds, rng, prefix="capture"):
    """Write one image per kind into ``parent/folder``, each named
    ``prefix_<time>`` and dated by its capture time; returns the paths
    written."""
    directory = parent / folder
    directory.mkdir(parents=True, exist_ok=True)
    paths = []

    for index, (label, extension, sixteen_bit) in enumerate(kinds):
        epoch = start_epoch + index * FRAME_INTERVAL_S
        stamp = time.strftime(CAPTURE_TIMESTAMP_FORMAT, time.gmtime(epoch))
        suffix = label.lower().replace(" ", "_").replace("-", "")
        path = directory / f"{prefix}_{stamp}_{suffix}{extension}"
        image = synthetic_frame(label, folder, index, sixteen_bit, rng)

        path.write_bytes(encode_image(image, extension))
        os.utime(path, (epoch, epoch))
        paths.append(path)

    return paths


def write_experiment(root, name, layout, start_epoch, rng, extras=True):
    """Write the experiment ``name`` under ``root`` from ``layout``; with
    ``extras``, also its empty folder and its notes-only folder."""
    captures = root / name / CAPTURES_DIR_NAME
    paths = []

    for folder, session, kinds in layout:
        session_start = start_epoch + session * SESSION_INTERVAL_S
        paths += write_folder(captures, folder, session_start, kinds, rng)

    if extras:
        (captures / EMPTY_FOLDER).mkdir(parents=True, exist_ok=True)
        notes = captures / NOTES_FOLDER
        notes.mkdir(parents=True, exist_ok=True)
        (notes / "notes.txt").write_text(NOTES_TEXT)

    logger.info(f"Wrote {len(paths)} images into {captures}")

    return paths


def write_custom_folder(directory, start_epoch, rng):
    """Write CUSTOM_FOLDER into ``directory``: plain pictures, no
    captures folder, for the viewer's folder button."""
    paths = []

    for folder, kinds in CUSTOM_FOLDER:
        paths += write_folder(directory, folder, start_epoch, kinds, rng, "IMG")

    logger.info(f"Wrote {len(paths)} images into {directory}")

    return paths


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=None,
        help="Experiments root (default: the running app's, via Redis)",
    )
    parser.add_argument(
        "--custom",
        type=Path,
        default=None,
        help=f"Plain picture folder (default: {CUSTOM_FOLDER_NAME} beside the root)",
    )
    args = parser.parse_args()

    root = args.root or default_experiments_root()
    root.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(1262)

    first_epoch = calendar.timegm(
        time.strptime(FIRST_EXPERIMENT_STAMP, CAPTURE_TIMESTAMP_FORMAT)
    )
    second_epoch = first_epoch + EXPERIMENT_GAP_S
    second_stamp = time.strftime(CAPTURE_TIMESTAMP_FORMAT, time.gmtime(second_epoch))

    write_experiment(
        root,
        f"{FIRST_EXPERIMENT_STAMP}_file_types_demo_A",
        EXPERIMENT_A,
        first_epoch,
        rng,
    )
    write_experiment(
        root,
        f"{second_stamp}_file_types_demo_B",
        EXPERIMENT_B,
        second_epoch,
        rng,
        extras=False,
    )

    custom = args.custom or root.parent / CUSTOM_FOLDER_NAME
    write_custom_folder(custom, first_epoch, rng)

    logger.info(f"File type demo experiments written under {root}")
    print(f"Experiments: {root}")
    print(f"Custom folder: {custom}")


if __name__ == "__main__":
    main()
