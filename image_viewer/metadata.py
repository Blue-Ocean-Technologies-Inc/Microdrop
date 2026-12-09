# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Image metadata for the image viewer: the file's own facts (dimensions,
pixel format, size, modified time), the user's note on it, and every text
chunk a capture carries, rendered as rich text for the sidebar's Metadata
section and its pop-out window.

Generic on purpose — the viewer shows whatever chunks a file holds and
knows no plugin's key, with one exception: ``capture_step_id`` reads the
protocol step out of the capture details for the ROI plot's step axis.
OpenCV drops text chunks when decoding, so they are read separately
through ``QImageReader``, which parses only the header (no pixel decode)
until ``read()``.
"""

# Standard library imports.
import html
import json
import re
import struct
from datetime import datetime
from functools import lru_cache
from pathlib import Path

# Enthought library imports.
from pyface.qt.QtGui import QImage, QImageReader

# Local imports.
from .consts import (
    CAPTURE_METADATA_KEY,
    CAPTURE_STEP_CACHE_SIZE,
    CAPTURE_STEP_ID_FIELD,
    JPEG_2000_COLOUR_MODELS,
    JPEG_2000_HEADER_SCAN_BYTES,
    JPEG_2000_SIZ_FORMAT,
    JPEG_2000_SIZ_START,
    JPEG_2000_SUFFIXES,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: What the Metadata section shows for an image without text chunks.
NO_METADATA_TEXT = "No metadata"

#: Paragraph margins (QTextDocument honours them on ``<p>``): a small gap
#: under each field, a larger one above each chunk's heading. Fields are
#: blocks, not table rows, because a rich-text table never wraps below
#: its widest row and would pin the sidebar's minimum width.
METADATA_FIELD_STYLE = "margin: 0 0 4px 0"
METADATA_HEADING_STYLE = "margin: 10px 0 4px 0"

#: A JSON chunk's top-level ``version`` is, by generic schema convention,
#: the version of its metadata schema — not of the app or firmware. It is
#: moved out of the field list into a small grey right-aligned "v1.0.0"
#: footnote closing its fields. The neutral grey reads on both light and
#: dark themes.
METADATA_VERSION_KEY = "version"
METADATA_VERSION_STYLE = "margin: 10px 0 0 0; color: #888888; font-size: small"

#: A JSON chunk's top-level ``field_descriptions`` is, by the same
#: convention, an object of field key -> one-line description that the
#: writer ships with its data, so the viewer can explain fields it knows
#: nothing about. It is never shown as a field; each description becomes
#: its field's tooltip, and a field without one gets its stored key.
METADATA_DESCRIPTIONS_KEY = "field_descriptions"

#: Heading of the section of facts read from the file itself, shown
#: before the embedded metadata.
FILE_INFO_HEADING = "File Details"

#: Tooltips of the File Details labels (``read_file_info``'s keys).
FILE_INFO_DESCRIPTIONS = {
    "Dimensions": "Width × height of the image, in pixels.",
    "Pixel Format": "Bits per pixel and colour layout of the stored image.",
    "File Size": "Size of the image file on disk.",
    "Modified": "When the file was last modified (local time).",
}

#: Heading of the user's own note on the image (kept in the experiment's
#: notes sidecar, not in the file), shown after the file section.
IMAGE_NOTE_HEADING = "Notes"

#: Heading of a run of plain-text chunks (a JSON chunk is headed by its
#: own key instead).
TEXT_CHUNKS_HEADING = "Text"

#: What follows the file section for an image without text chunks.
NO_EMBEDDED_METADATA_TEXT = "No embedded metadata"

#: A lower-case letter followed by an upper-case one: the word boundary
#: inside a CamelCase name.
CAMEL_CASE_BOUNDARY = re.compile(r"(?<=[a-z])(?=[A-Z])")

#: Words of a field name shown upper-case: generic technical acronyms
#: only — never a plugin's key, which the viewer must not know.
FIELD_NAME_ACRONYMS = frozenset(
    {"id", "uid", "uuid", "utc", "led", "rgb", "rgba", "png", "json", "url", "usb"}
)

#: Pixel formats ``QImageReader`` reports, as the total bits per pixel
#: and colour model (Windows' "Bit depth" convention). PNG's 8-bit RGB
#: reads as ``Format_RGB32`` and its palette images as
#: ``Format_Grayscale8`` or ``Format_Indexed8``. Any other format shows
#: its Qt name.
PIXEL_FORMAT_TEXTS = {
    QImage.Format.Format_Mono: "1-bit monochrome",
    QImage.Format.Format_Grayscale8: "8-bit grayscale",
    QImage.Format.Format_Grayscale16: "16-bit grayscale",
    QImage.Format.Format_Indexed8: "8-bit indexed",
    QImage.Format.Format_RGB32: "24-bit RGB",
    QImage.Format.Format_RGB888: "24-bit RGB",
    QImage.Format.Format_ARGB32: "32-bit RGBA",
    QImage.Format.Format_RGBX64: "48-bit RGB",
    QImage.Format.Format_RGBA64: "64-bit RGBA",
}

#: Pixel formats ``QImageReader`` reports for 16 bits per channel.
SIXTEEN_BIT_PIXEL_FORMATS = frozenset(
    {
        QImage.Format.Format_Grayscale16,
        QImage.Format.Format_RGBX64,
        QImage.Format.Format_RGBA64,
    }
)

#: File size units, Windows-style: 1024-based steps labelled KB/MB/GB.
FILE_SIZE_UNITS = ("KB", "MB", "GB", "TB")
FILE_SIZE_STEP = 1024

#: Local-time format of the file's modified time.
MODIFIED_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"


def read_png_text(path) -> dict[str, str]:
    """Every text chunk of the image at ``path``, in file order: ``{}`` for
    a file without any (most non-PNG formats) or a missing/unreadable
    file. JPEG 2000 files, which Qt cannot read, give ``{}`` too."""
    path = Path(path)

    if not path.is_file() or path.suffix.lower() in JPEG_2000_SUFFIXES:
        return {}

    reader = QImageReader(str(path))

    if not reader.canRead():
        logger.warning(
            f"Cannot read image metadata from {path}: {reader.errorString()}"
        )
        return {}

    return {key: reader.text(key) for key in reader.textKeys()}


def capture_step_id(path, mtime=None):
    """The dotted id of the protocol step the capture at ``path`` was
    taken in ("1.2"), or "" when its capture details name none (a free
    mode capture, another app's image, an unreadable file).

    Remembered per (path, mtime), so a redraw re-reads no header and a
    rewritten file is read afresh. Pass ``mtime`` when it is already
    known, to spare the stat."""
    if mtime is None:
        try:
            mtime = Path(path).stat().st_mtime
        except OSError:
            mtime = 0.0

    return _capture_step_id_at(str(path), mtime)


@lru_cache(maxsize=CAPTURE_STEP_CACHE_SIZE)
def _capture_step_id_at(path, mtime):
    """capture_step_id() for one file version; ``mtime`` only keys the
    cache."""
    text = read_png_text(path).get(CAPTURE_METADATA_KEY)

    if not text:
        return ""

    try:
        details = json.loads(text)
    except ValueError as error:
        logger.warning(f"Unreadable capture details in {path}: {error}")
        return ""

    step_id = details.get(CAPTURE_STEP_ID_FIELD) if isinstance(details, dict) else None

    return "" if step_id is None else str(step_id)


def read_file_info(path) -> dict[str, str]:
    """The facts of the image at ``path`` read from the file itself, as
    display label to display text in order: dimensions and pixel format
    from the header (no pixel decode), size and local modified time from
    the file system. ``{}`` for a missing or unreadable file; a fact the
    format does not report is left out."""
    path = Path(path)

    if not path.is_file():
        return {}

    if path.suffix.lower() in JPEG_2000_SUFFIXES:
        info = _jpeg_2000_header_info(path)
    else:
        info = _qt_header_info(path)

    if info is None:
        return {}

    stat = path.stat()
    modified = datetime.fromtimestamp(stat.st_mtime)

    info["File Size"] = _file_size_text(stat.st_size)
    info["Modified"] = modified.strftime(MODIFIED_TIME_FORMAT)

    return info


def read_bits_per_channel(path):
    """The bits per channel of the image at ``path`` as its header declares
    them (no pixel decode): 16 for a 16-bit format, 8 otherwise; None when
    the header cannot be read."""
    pixel_format = QImageReader(str(path)).imageFormat()

    if pixel_format == QImage.Format.Format_Invalid:
        return None

    return 16 if pixel_format in SIXTEEN_BIT_PIXEL_FORMATS else 8


def _qt_header_info(path):
    """Dimensions and pixel format of the image at ``path`` as
    ``QImageReader`` reads them from its header, or None when it cannot
    read the file."""
    reader = QImageReader(str(path))

    if not reader.canRead():
        logger.warning(f"Cannot read image info from {path}: {reader.errorString()}")

        return None

    info = {}
    size = reader.size()

    if size.isValid():
        info["Dimensions"] = f"{size.width()} × {size.height()} px"

    pixel_format = reader.imageFormat()

    if pixel_format != QImage.Format.Format_Invalid:
        info["Pixel Format"] = PIXEL_FORMAT_TEXTS.get(
            pixel_format, pixel_format.name.removeprefix("Format_")
        )

    return info


def _jpeg_2000_header_info(path):
    """Dimensions and pixel format of the JPEG 2000 file at ``path`` from
    its codestream's SIZ marker segment; ``{}`` when the segment is not
    near the start, None when the file cannot be read."""
    try:
        with open(path, "rb") as file:
            head = file.read(JPEG_2000_HEADER_SCAN_BYTES)
    except OSError as error:
        logger.warning(f"Cannot read image info from {path}: {error}")

        return None

    start = head.find(JPEG_2000_SIZ_START)

    if start < 0:
        return {}

    try:
        fields = struct.unpack_from(
            JPEG_2000_SIZ_FORMAT, head, start + len(JPEG_2000_SIZ_START)
        )
    except struct.error:
        return {}

    _lsiz, _rsiz, width, height, x_offset, y_offset, *_tiles, components, ssiz = fields

    # Ssiz holds the component's bit depth less one, its top bit the sign.
    bits = (ssiz & 0x7F) + 1
    colour_model = JPEG_2000_COLOUR_MODELS.get(components, f"{components}-channel")

    return {
        "Dimensions": f"{width - x_offset} × {height - y_offset} px",
        "Pixel Format": f"{bits * components}-bit {colour_model}",
    }


def format_metadata_html(
    file_info: dict[str, str], texts: dict[str, str], note: str = ""
) -> str:
    """The Metadata section's rich text: a "File Details" section of
    ``file_info`` first, each label's tooltip from
    :data:`FILE_INFO_DESCRIPTIONS`, then the user's ``note`` on the image
    under a "Notes" heading when there is one, then the embedded ``texts``
    as :func:`format_png_html` renders them, or a short note when there are
    none. Without file info this is :func:`format_png_html` alone."""
    if not file_info:
        return format_png_html(texts)

    paragraphs = [_heading_paragraph(FILE_INFO_HEADING)]

    for label, text in file_info.items():
        description = FILE_INFO_DESCRIPTIONS.get(label, label)
        paragraphs.append(_metadata_paragraph(label, text, description))

    if note:
        paragraphs.append(_heading_paragraph(IMAGE_NOTE_HEADING))
        paragraphs.append(f'<p style="{METADATA_FIELD_STYLE}">{_text_html(note)}</p>')

    if texts:
        paragraphs.append(format_png_html(texts))
    else:
        paragraphs.append(
            f'<p style="{METADATA_HEADING_STYLE}">{NO_EMBEDDED_METADATA_TEXT}</p>'
        )

    return "".join(paragraphs)


def format_png_html(texts: dict[str, str]) -> str:
    """The embedded metadata's rich text for ``texts``: one paragraph per
    field, its bold name then its value. A JSON-object chunk gets a bold,
    underlined heading of its key, then one paragraph per field in file
    order (strings bare, anything else — nested objects included — as
    compact one-line JSON); a run of other chunks gets one "Text" heading,
    then a paragraph per chunk of its key and verbatim text. A JSON
    chunk's top-level ``version`` closes its fields as a right-aligned
    ``v<version>`` footnote instead of a field, and its top-level
    ``field_descriptions`` object (field key -> description) is not shown
    but gives each field its tooltip. Names show presentably (see
    :func:`presentable_name`); a field without a description, and every
    plain-text chunk, has its stored key as tooltip. Headings have none.
    Every key and value is HTML-escaped."""
    if not texts:
        return NO_METADATA_TEXT

    paragraphs = []
    in_text_run = False

    for key, value in texts.items():
        try:
            fields = json.loads(value)
        except ValueError:
            # Plain text: shown verbatim below.
            fields = None

        if not isinstance(fields, dict):
            if not in_text_run:
                paragraphs.append(_heading_paragraph(TEXT_CHUNKS_HEADING))
                in_text_run = True

            paragraphs.append(_metadata_paragraph(key, value, key))
            continue

        in_text_run = False
        paragraphs.append(_heading_paragraph(key))

        version = fields.pop(METADATA_VERSION_KEY, None)
        descriptions = fields.pop(METADATA_DESCRIPTIONS_KEY, {})

        # Written by whatever made the file: a malformed value must not
        # break the panel, so it just leaves the fields undescribed.
        if not isinstance(descriptions, dict):
            descriptions = {}

        for field, field_value in fields.items():
            description = _field_text(descriptions.get(field, field))
            paragraphs.append(
                _metadata_paragraph(field, _field_text(field_value), description)
            )

        if version is not None:
            paragraphs.append(
                f'<p align="right" style="{METADATA_VERSION_STYLE}">'
                f"v{html.escape(_field_text(version))}</p>"
            )

    return "".join(paragraphs)


def presentable_name(key):
    """``key`` as a display name: underscores and CamelCase boundaries
    become spaces and each word gets a capital first letter, the rest kept
    as stored — ``camera_lead_time`` reads "Camera Lead Time" and
    ``CaptureDetails`` "Capture Details". Words in
    :data:`FIELD_NAME_ACRONYMS` show upper-case (``timestamp_utc`` reads
    "Timestamp UTC"). A key with no words keeps its stored form."""
    words = []

    for word in CAMEL_CASE_BOUNDARY.sub(" ", key.replace("_", " ")).split():
        if word.lower() in FIELD_NAME_ACRONYMS:
            words.append(word.upper())
        else:
            words.append(word[:1].upper() + word[1:])

    return " ".join(words) or key


def _file_size_text(size):
    """``size`` bytes, human-readable in 1024-based units to one decimal
    (``4.1 MB``); under a kilobyte, whole bytes."""
    if size < FILE_SIZE_STEP:
        return f"{size} bytes"

    for unit in FILE_SIZE_UNITS:
        size /= FILE_SIZE_STEP

        if size < FILE_SIZE_STEP or unit == FILE_SIZE_UNITS[-1]:
            return f"{size:.1f} {unit}"


def _field_text(value):
    """``value`` as shown: a string bare, anything else as compact one-line
    JSON."""
    if isinstance(value, str):
        return value

    return json.dumps(value, ensure_ascii=False)


def _heading_paragraph(name):
    """A section's heading paragraph: ``name`` bold, underlined and
    presentable, without a tooltip — it would only repeat the heading."""
    name_html = html.escape(presentable_name(name))

    return f'<p style="{METADATA_HEADING_STYLE}"><b><u>{name_html}</u></b></p>'


def _metadata_paragraph(name, value, description):
    """One field's paragraph: the bold, presentable ``name`` with
    ``description`` as its tooltip (Qt's rich text maps ``title`` to the
    fragment's tooltip), then the escaped ``value`` (its line breaks
    kept)."""
    name_html = (
        f'<span title="{html.escape(description)}">'
        f"{html.escape(presentable_name(name))}</span>"
    )

    return (
        f'<p style="{METADATA_FIELD_STYLE}"><b>{name_html}</b>: {_text_html(value)}</p>'
    )


def _text_html(text):
    """``text`` escaped for rich text, its line breaks kept."""
    return html.escape(text).replace("\n", "<br>")
