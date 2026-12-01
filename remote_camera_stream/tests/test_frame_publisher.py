# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""The portable's frame publisher against an in-memory Redis: when it
streams, at what rate, and what it adds to the stream."""

# Third-party imports.
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

# Enthought library imports.
from pyface.qt.QtGui import QColor, QImage
from pyface.qt.QtWidgets import QApplication

# Microdrop utils imports.
from microdrop_utils.remote_camera_keys import (
    CAMERA_FRAMES_KEY,
    CAMERA_FRAMES_MAXLEN,
    CAMERA_OFF_STATUS,
    CAMERA_VIEWER_KEY,
    parse_stream_entry,
    request_for_preset,
)
from microdrop_utils.remote_join_keys import JOIN_LEASE_KEY

# Local imports.
from ..consts import CAMERA_OFF_AFTER_S
from ..services.frame_publisher import CameraFramePublisher
from ..services.jpeg_codec import decode_jpeg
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


@pytest.fixture
def publisher(clock):
    return CameraFramePublisher(clock=clock, wall_clock=lambda: 1000.0)


def camera_image(width=1280, height=720):
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("darkcyan"))

    return image


def join_and_watch(redis, preset="Default"):
    redis.set(JOIN_LEASE_KEY, '{"host": "laptop"}')
    redis.set(CAMERA_VIEWER_KEY, request_for_preset(preset, viewer="v").to_value())


def stream_entries(redis):
    return [
        parse_stream_entry(fields)
        for _, fields in redis.streams.get(CAMERA_FRAMES_KEY, [])
    ]


def test_idle_without_a_watching_viewer(redis, publisher):
    redis.set(JOIN_LEASE_KEY, '{"host": "laptop"}')

    publisher.poll(redis)

    assert publisher.request is None
    assert not publisher.wanted


def test_idle_without_the_join_lease(redis, publisher):
    redis.set(CAMERA_VIEWER_KEY, request_for_preset("Default").to_value())

    publisher.poll(redis)

    assert not publisher.wanted


def test_wanted_at_the_viewers_frame_rate(qapp, redis, publisher, clock):
    join_and_watch(redis, "Low")
    publisher.poll(redis)

    assert publisher.wanted

    publisher.offer(camera_image())

    # Low is 5 fps: the next frame is due 0.2 s later.
    clock.now += 0.15
    assert not publisher.wanted

    clock.now += 0.1
    assert publisher.wanted


def test_frame_is_scaled_to_the_viewers_width_and_encoded(qapp, redis, publisher):
    join_and_watch(redis)
    publisher.poll(redis)
    publisher.offer(camera_image())

    publisher.publish_pending(redis, timeout_s=0)

    [entry] = stream_entries(redis)
    image = decode_jpeg(entry.jpeg)

    assert (entry.width, entry.height) == (640, 360)
    assert (entry.source_width, entry.source_height) == (1280, 720)
    assert (image.width(), image.height()) == (640, 360)
    assert entry.seq == 1
    assert entry.timestamp == 1000.0


def test_small_frames_are_not_scaled_up(qapp, redis, publisher):
    join_and_watch(redis)
    publisher.poll(redis)

    publisher.publish_image(redis, camera_image(320, 240))

    [entry] = stream_entries(redis)

    assert (entry.width, entry.height) == (320, 240)


def test_stream_keeps_only_the_newest_entries(qapp, redis, publisher):
    join_and_watch(redis)
    publisher.poll(redis)

    for _ in range(CAMERA_FRAMES_MAXLEN + 2):
        publisher.publish_image(redis, camera_image(320, 240))

    entries = stream_entries(redis)

    assert len(entries) == CAMERA_FRAMES_MAXLEN
    assert entries[-1].seq == CAMERA_FRAMES_MAXLEN + 2


def test_viewer_leaving_stops_and_deletes_the_stream(qapp, redis, publisher):
    join_and_watch(redis)
    publisher.poll(redis)
    publisher.publish_image(redis, camera_image(320, 240))

    redis.delete(CAMERA_VIEWER_KEY)
    publisher.poll(redis)

    assert publisher.request is None
    assert CAMERA_FRAMES_KEY not in redis.streams

    # A frame offered after the stop is not sent.
    publisher.publish_image(redis, camera_image(320, 240))
    assert CAMERA_FRAMES_KEY not in redis.streams


def test_preset_change_is_followed(redis, publisher):
    join_and_watch(redis)
    publisher.poll(redis)

    join_and_watch(redis, "High")
    publisher.poll(redis)

    assert publisher.request.width == 960
    assert publisher.request.fps == 15


def test_camera_off_is_reported_once_until_frames_return(qapp, redis, publisher, clock):
    join_and_watch(redis)
    publisher.poll(redis)

    clock.now += CAMERA_OFF_AFTER_S
    publisher.poll(redis)
    publisher.poll(redis)

    assert [entry.status for entry in stream_entries(redis)] == [CAMERA_OFF_STATUS]

    publisher.offer(camera_image(320, 240))
    publisher.publish_pending(redis, timeout_s=0)
    clock.now += CAMERA_OFF_AFTER_S
    publisher.poll(redis)

    statuses = [entry.status for entry in stream_entries(redis)]

    assert statuses == [CAMERA_OFF_STATUS, "", CAMERA_OFF_STATUS]


def test_redis_failures_are_survived(qapp, redis, publisher):
    join_and_watch(redis)
    publisher.poll(redis)

    redis.fail_with = RedisConnectionError("link down")
    publisher.poll(redis)
    publisher.publish_image(redis, camera_image(320, 240))

    # Still streaming: the next poll that reads the keys decides.
    assert publisher.request is not None

    redis.fail_with = None
    publisher.publish_image(redis, camera_image(320, 240))

    assert len(stream_entries(redis)) == 1
