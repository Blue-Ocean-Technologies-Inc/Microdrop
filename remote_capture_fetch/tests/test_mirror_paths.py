# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Where a portable's files land on the joined computer, and when one
already there is not copied again."""

# Standard library imports.
import hashlib
from pathlib import Path

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import HasTraits, List, provides

# Microdrop utils imports.
from microdrop_utils.file_handler import write_stream_atomically
from microdrop_utils.remote_join import IRemoteFileTransfer

# Local imports.
from ..consts import OUTSIDE_EXPERIMENTS_DIR_NAME
from ..models.fetch_status import FetchJob
from ..services import capture_fetcher
from ..services.capture_fetcher import CaptureFetcher
from ..services.mirror_paths import mirror_path, needs_fetch

PI_EXPERIMENTS = "/home/portable-dropbot-user/Documents/Sci-Bots/Microdrop/Experiments"
EXPERIMENT = "2026_11_30-15_00_00"


def _sha256(content):
    return hashlib.sha256(content).hexdigest()


# --------------------------------------------------------------- mirror_path


def test_capture_of_the_current_experiment_keeps_its_path(tmp_path):
    remote = f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/free_mode_1.png"

    local = mirror_path(remote, tmp_path, EXPERIMENT)

    assert local == tmp_path / EXPERIMENT / "captures" / "free_mode_1.png"


def test_current_experiment_found_under_a_custom_experiments_folder(tmp_path):
    remote = f"/data/runs/{EXPERIMENT}/recordings/step_3.mp4"

    local = mirror_path(remote, tmp_path, EXPERIMENT)

    assert local == tmp_path / EXPERIMENT / "recordings" / "step_3.mp4"


def test_earlier_experiment_kept_under_its_own_name(tmp_path):
    remote = f"{PI_EXPERIMENTS}/2026_11_29-09_00_00/self_tests/result.json"

    local = mirror_path(remote, tmp_path, EXPERIMENT)

    assert local == tmp_path / "2026_11_29-09_00_00" / "self_tests" / "result.json"


def test_file_outside_the_experiments_goes_to_the_current_experiment(tmp_path):
    local = mirror_path("/tmp/elsewhere/burst.png", tmp_path, EXPERIMENT)

    assert local == tmp_path / EXPERIMENT / OUTSIDE_EXPERIMENTS_DIR_NAME / "burst.png"


def test_file_straight_in_the_experiments_folder_has_no_experiment(tmp_path):
    local = mirror_path(f"{PI_EXPERIMENTS}/stray.png", tmp_path, "")

    assert local == tmp_path / OUTSIDE_EXPERIMENTS_DIR_NAME / "stray.png"


@pytest.mark.parametrize(
    "remote",
    [
        "captures/relative.png",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/../../escape.png",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/C:\\Windows\\evil.png",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/c:evil.png",
        "/",
    ],
)
def test_unsafe_paths_are_refused(tmp_path, remote):

    with pytest.raises(ValueError):
        mirror_path(remote, tmp_path, EXPERIMENT)


# ------------------------------------------------------------- dedupe


def test_needs_fetch_when_missing_or_different(tmp_path):
    path = tmp_path / "capture.png"

    assert needs_fetch(path, _sha256(b"new"))

    path.write_bytes(b"old")

    assert needs_fetch(path, _sha256(b"new"))
    assert not needs_fetch(path, _sha256(b"old"))


@provides(IRemoteFileTransfer)
class FakeTransfer(HasTraits):
    """Serves ``files`` ({remote path: bytes}); records the fetches."""

    files = List()

    fetched = List()

    def remote_sha256(self, remote_path):
        return _sha256(dict(self.files)[remote_path])

    def fetch(self, remote_path, sha256, local_path=None, on_progress=None):
        self.fetched.append(remote_path)
        content = dict(self.files)[remote_path]
        write_stream_atomically(local_path, [content], expected_sha256=sha256)

        return Path(local_path)

    def push(self, local_path, sha256, remote_dir):
        raise NotImplementedError


@pytest.fixture
def no_gui(monkeypatch):
    """Run the fetcher's GUI hand-offs inline."""

    class _InlineGui:
        @staticmethod
        def invoke_later(callable_, *args):
            callable_(*args)

    monkeypatch.setattr(capture_fetcher, "GUI", _InlineGui)


def _fetcher(transfer, finished):
    return CaptureFetcher(
        transfer=transfer,
        portable_name="dropbot",
        on_queued=lambda: None,
        on_started=lambda job: None,
        on_progress=lambda received: None,
        on_finished=lambda job, ok: finished.append((job.local_path.name, ok)),
    )


def test_file_already_here_is_not_copied_again(tmp_path, no_gui):
    remote = f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/a.png"
    local = tmp_path / "a.png"
    local.write_bytes(b"pixels")
    transfer = FakeTransfer(files=[(remote, b"pixels")])
    finished = []
    fetcher = _fetcher(transfer, finished)

    assert fetcher._fetch(FetchJob(remote_path=remote, local_path=local))
    assert transfer.fetched == []


def test_changed_file_is_copied_over(tmp_path, no_gui):
    remote = f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/a.png"
    local = tmp_path / "a.png"
    local.write_bytes(b"stale")
    transfer = FakeTransfer(files=[(remote, b"pixels")])
    fetcher = _fetcher(transfer, [])

    assert fetcher._fetch(FetchJob(remote_path=remote, local_path=local))
    assert transfer.fetched == [remote]
    assert local.read_bytes() == b"pixels"


def test_file_announced_twice_is_queued_once(tmp_path, no_gui):
    remote = f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/a.png"
    transfer = FakeTransfer(files=[(remote, b"pixels")])
    finished = []
    fetcher = _fetcher(transfer, finished)
    job = FetchJob(remote_path=remote, local_path=tmp_path / "a.png")

    fetcher.enqueue(job)
    fetcher.enqueue(FetchJob(remote_path=remote, local_path=tmp_path / "a.png"))
    fetcher.start()
    fetcher.stop(timeout=5)

    assert finished == [("a.png", True)]
    assert transfer.fetched == [remote]


def test_streamed_copy_with_the_wrong_content_leaves_nothing(tmp_path):
    path = tmp_path / "video.mp4"

    with pytest.raises(ValueError):
        write_stream_atomically(path, [b"half", b" file"], _sha256(b"whole file"))

    assert list(tmp_path.iterdir()) == []
