# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""JPEG frames of the camera stream, encoded and decoded off the GUI thread.

QImage, QBuffer and QImageWriter need no event loop, so both run on the
stream's worker threads; only the QImage crosses to the GUI thread.
"""

# Enthought library imports.
from pyface.qt.QtCore import QBuffer, QByteArray, QIODevice, Qt
from pyface.qt.QtGui import QImage, QImageWriter

#: The image format name Qt's JPEG plugin answers to.
JPEG_FORMAT = b"jpeg"


class JpegCodecError(RuntimeError):
    """A frame could not be encoded or decoded."""


def encode_jpeg(image, width, quality):
    """Return ``image`` as JPEG bytes, scaled down to ``width`` px (never
    up), and the (width, height) it was encoded at."""

    if image.width() > width:
        image = image.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation)

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)

    writer = QImageWriter(buffer, QByteArray(JPEG_FORMAT))
    writer.setQuality(quality)

    if not writer.write(image):
        raise JpegCodecError(writer.errorString())

    buffer.close()

    return bytes(data), (image.width(), image.height())


def decode_jpeg(data):
    """Return the QImage of JPEG bytes."""
    image = QImage.fromData(data, "JPG")

    if image.isNull():
        raise JpegCodecError(f"not a readable JPEG ({len(data)} bytes)")

    return image
