# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The joined computer's frame reader against an in-memory Redis: the
request it keeps, the frames it shows, and how it reports their absence."""

# Third-party imports.
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import ResponseError

# Enthought library imports.
from pyface.qt.QtGui import QColor, QImage
from pyface.qt.QtWidgets import QApplication

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import (
    CAMERA_FRAMES_KEY,
    CAMERA_OFF_STATUS,
    CAMERA_VIEWER_KEY,
    CAMERA_VIEWER_REFRESH_S,
    CAMERA_VIEWER_TTL_S,
    frame_entry_fields,
    parse_viewer_value,
    request_for_preset,
    status_entry_fields,
)

# Local imports.
from ..consts import (
    FEED_STALE_S,
    STATUS_CAMERA_OFF,
    STATUS_LINK_DOWN,
    STATUS_NO_PICTURE,
    STATUS_STREAMING,
    STATUS_WAITING,
)
from ..services import frame_reader
from ..services.frame_reader import CameraFrameReader
from ..services.jpeg_codec import encode_jpeg
from .fake_redis import FakeClock, FakeRedis


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def redis():
    return FakeRedis()


@pytest.fixture
def clock():
    return FakeClock()


class Received:
    """What the reader handed on, per callback."""

    def __init__(self):
        self.frames = []
        self.streaming = []
        self.statuses = []
        self.fatal = []


@pytest.fixture
def received():
    return Received()


@pytest.fixture
def reader(clock, received):
    reader = CameraFrameReader(
        request=request_for_preset("Default", viewer="me"),
        clock=clock,
        on_frame=received.frames.append,
        on_streaming=received.streaming.append,
        on_status=received.statuses.append,
        on_fatal=received.fatal.append,
    )
    reader.begin()

    return reader


def add_frame(redis, width, seq=1):
    image = QImage(width, width // 2, QImage.Format.Format_RGB32)
    image.fill(QColor("orange"))
    jpeg, size = encode_jpeg(image, width, 70)

    redis.xadd(
        CAMERA_FRAMES_KEY, frame_entry_fields(jpeg, seq, size, size, 1.0), maxlen=4
    )


def test_request_is_written_and_refreshed(redis, reader, clock):
    reader.run_once(redis)

    assert parse_viewer_value(redis.values[CAMERA_VIEWER_KEY]).viewer == "me"
    assert redis.ttls[CAMERA_VIEWER_KEY] == CAMERA_VIEWER_TTL_S

    redis.delete(CAMERA_VIEWER_KEY)
    reader.run_once(redis)

    assert CAMERA_VIEWER_KEY not in redis.values

    clock.now += CAMERA_VIEWER_REFRESH_S
    reader.run_once(redis)

    assert CAMERA_VIEWER_KEY in redis.values


def test_only_the_newest_frame_of_a_batch_is_shown(qapp, redis, reader, received):
    reader.read_once(redis)

    for seq, width in enumerate((160, 240, 320), 1):
        add_frame(redis, width, seq)

    reader.read_once(redis)

    [image] = received.frames

    assert image.width() == 320
    assert received.streaming == [True]
    assert received.statuses == [STATUS_WAITING, STATUS_STREAMING]

    # Entries already taken are not shown again.
    reader.read_once(redis)

    assert len(received.frames) == 1


def test_camera_off_status_stops_the_display(qapp, redis, reader, received):
    reader.read_once(redis)
    add_frame(redis, 160)
    reader.read_once(redis)

    redis.xadd(CAMERA_FRAMES_KEY, status_entry_fields(CAMERA_OFF_STATUS))
    reader.read_once(redis)

    assert received.streaming == [True, False]
    assert received.statuses[-1] == STATUS_CAMERA_OFF


def test_no_entries_for_a_while_shows_no_picture(qapp, redis, reader, received, clock):
    reader.read_once(redis)
    add_frame(redis, 160)
    reader.read_once(redis)

    clock.now += FEED_STALE_S
    reader.read_once(redis)

    assert received.streaming == [True, False]
    assert received.statuses[-1] == STATUS_NO_PICTURE


def test_redis_without_streams_is_fatal(redis, reader, received):
    redis.fail_with = ResponseError("unknown command 'XREAD'")

    reader.read_once(redis)

    assert len(received.fatal) == 1
    assert reader._stopping.is_set()


def test_lost_link_is_reported_and_survived(redis, reader, received, monkeypatch):
    monkeypatch.setattr(frame_reader, "READ_RETRY_S", 0)
    redis.fail_with = RedisConnectionError("forward closed")

    reader.run_once(redis)

    assert received.statuses[-1] == STATUS_LINK_DOWN
    assert received.fatal == []


def test_withdraw_deletes_only_this_readers_request(redis, reader):
    reader.refresh_request(redis)
    redis.set(
        CAMERA_VIEWER_KEY, request_for_preset("Default", viewer="other").to_value()
    )

    reader.withdraw(redis)

    assert parse_viewer_value(redis.values[CAMERA_VIEWER_KEY]).viewer == "other"

    reader.refresh_request(redis)
    reader.withdraw(redis)

    assert CAMERA_VIEWER_KEY not in redis.values


def test_frames_read_after_the_stop_are_not_shown(qapp, redis, reader, received):
    reader.read_once(redis)
    add_frame(redis, 160)

    reader.stop()
    reader.read_once(redis)

    assert received.frames == []
