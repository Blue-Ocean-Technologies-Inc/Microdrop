# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Where a portable's files land on the joined computer, and how the
fetcher batches, retries and dedupes their pulls."""

# Standard library imports.
import threading
import time
from pathlib import Path, PurePosixPath

# Third-party imports.
import pytest

# Enthought library imports.
from traits.api import Dict, HasTraits, List, provides

# Microdrop utils imports.
from microdrop_utils.remote_join import IRemoteFileTransfer, RemoteFileTransferError

# Local imports.
from ..consts import FETCH_PULL_ATTEMPTS, OUTSIDE_EXPERIMENTS_DIR_NAME
from ..models.fetch_status import FetchJob
from ..services import capture_fetcher
from ..services.capture_fetcher import CaptureFetcher
from ..services.mirror_paths import mirror_location

PI_EXPERIMENTS = "/home/portable-dropbot-user/Documents/Sci-Bots/Microdrop/Experiments"
EXPERIMENT = "2026_11_30-15_00_00"


# ------------------------------------------------------------ mirror_location


def test_capture_of_the_current_experiment_keeps_its_path(tmp_path):
    remote = f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/free_mode_1.png"

    location = mirror_location(remote, tmp_path, EXPERIMENT)

    assert location == (
        PI_EXPERIMENTS,
        tmp_path,
        f"{EXPERIMENT}/captures/free_mode_1.png",
    )


def test_current_experiment_found_under_a_custom_experiments_folder(tmp_path):
    remote = f"/data/runs/{EXPERIMENT}/recordings/step_3.mp4"

    location = mirror_location(remote, tmp_path, EXPERIMENT)

    assert location == ("/data/runs", tmp_path, f"{EXPERIMENT}/recordings/step_3.mp4")


def test_earlier_experiment_kept_under_its_own_name(tmp_path):
    remote = f"{PI_EXPERIMENTS}/2026_11_29-09_00_00/self_tests/result.json"

    location = mirror_location(remote, tmp_path, EXPERIMENT)

    assert location == (
        PI_EXPERIMENTS,
        tmp_path,
        "2026_11_29-09_00_00/self_tests/result.json",
    )


def test_file_outside_the_experiments_goes_to_the_current_experiment(tmp_path):
    location = mirror_location("/tmp/elsewhere/burst.png", tmp_path, EXPERIMENT)

    assert location == (
        "/tmp/elsewhere",
        tmp_path / EXPERIMENT / OUTSIDE_EXPERIMENTS_DIR_NAME,
        "burst.png",
    )


def test_file_straight_in_the_experiments_folder_has_no_experiment(tmp_path):
    location = mirror_location(f"{PI_EXPERIMENTS}/stray.png", tmp_path, "")

    assert location == (
        PI_EXPERIMENTS,
        tmp_path / OUTSIDE_EXPERIMENTS_DIR_NAME,
        "stray.png",
    )


@pytest.mark.parametrize(
    "remote",
    [
        "captures/relative.png",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/../../escape.png",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/C:\\Windows\\evil.png",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/c:evil.png",
        "/",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures",
        f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/.",
    ],
)
def test_unsafe_paths_are_refused(tmp_path, remote):

    with pytest.raises(ValueError):
        mirror_location(remote, tmp_path, EXPERIMENT)


# ---------------------------------------------------------------- fetcher


@provides(IRemoteFileTransfer)
class FakeTransfer(HasTraits):
    """Serves ``files`` ({remote path: bytes}); records each pull's paths."""

    files = Dict()

    pulls = List()

    def pull(self, remote_root, relative_paths, local_root, cancel=None):
        self.pulls.append(list(relative_paths))
        copied = []

        for relative_path in relative_paths:
            remote = str(PurePosixPath(remote_root, relative_path))

            if remote in self.files:
                local = Path(local_root) / relative_path
                local.parent.mkdir(parents=True, exist_ok=True)
                local.write_bytes(self.files[remote])
                copied.append(relative_path)

        return copied

    def fetch(self, remote_path, sha256):
        raise NotImplementedError

    def push(self, local_path, sha256, remote_dir):
        raise NotImplementedError


@pytest.fixture
def no_gui(monkeypatch):
    """Run the fetcher's GUI hand-offs inline, without a batching pause."""

    class _InlineGui:
        @staticmethod
        def invoke_later(callable_, *args):
            callable_(*args)

    monkeypatch.setattr(capture_fetcher, "GUI", _InlineGui)
    monkeypatch.setattr(capture_fetcher, "FETCH_BATCH_DEBOUNCE_S", 0.01)


def _job(tmp_path, name, optional=False):
    return FetchJob(
        remote_root=PI_EXPERIMENTS,
        local_root=tmp_path,
        relative_path=f"{EXPERIMENT}/captures/{name}",
        optional=optional,
    )


def _run(transfer, jobs):
    """Queue ``jobs`` before the fetcher starts, so they make one batch;
    return the finished ``(name, ok)`` pairs."""
    finished = []
    fetcher = CaptureFetcher(
        transfer=transfer,
        portable_name="dropbot",
        on_queued=lambda: None,
        on_finished=lambda job, ok: finished.append((job.describe(), ok)),
    )

    for job in jobs:
        fetcher.enqueue(job)

    fetcher.start()
    deadline = time.monotonic() + 5

    while fetcher._pending and time.monotonic() < deadline:
        time.sleep(0.01)

    # Joins the thread, so the last job's on_finished has run.
    fetcher.stop(timeout=5)

    return finished


def test_files_announced_together_are_pulled_in_one_run(tmp_path, no_gui):
    transfer = FakeTransfer(
        files={
            f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/a.png": b"a",
            f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/b.png": b"b",
        }
    )

    finished = _run(transfer, [_job(tmp_path, "a.png"), _job(tmp_path, "b.png")])

    assert finished == [("a.png", True), ("b.png", True)]
    assert len(transfer.pulls) == 1
    assert (tmp_path / EXPERIMENT / "captures" / "b.png").read_bytes() == b"b"


def test_file_announced_twice_is_queued_once(tmp_path, no_gui):
    transfer = FakeTransfer(
        files={f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/a.png": b"a"}
    )

    finished = _run(transfer, [_job(tmp_path, "a.png"), _job(tmp_path, "a.png")])

    assert finished == [("a.png", True)]
    assert transfer.pulls == [[f"{EXPERIMENT}/captures/a.png"]]


def test_missing_file_is_retried_then_failed(tmp_path, no_gui):
    transfer = FakeTransfer()

    finished = _run(transfer, [_job(tmp_path, "late.png")])

    assert finished == [("late.png", False)]
    assert len(transfer.pulls) == FETCH_PULL_ATTEMPTS


def test_missing_optional_file_is_not_retried(tmp_path, no_gui):
    transfer = FakeTransfer()

    finished = _run(transfer, [_job(tmp_path, "step.transform.json", True)])

    assert finished == [("step.transform.json", True)]
    assert len(transfer.pulls) == 1


def test_steady_captures_are_pulled_before_they_pause(tmp_path, no_gui, monkeypatch):
    # One capture every 0.05 s never leaves a 0.2 s pause, yet the first
    # batch is pulled by its 0.3 s age limit while captures still arrive.
    monkeypatch.setattr(capture_fetcher, "FETCH_BATCH_DEBOUNCE_S", 0.2)
    monkeypatch.setattr(capture_fetcher, "FETCH_BATCH_MAX_AGE_S", 0.3)
    names = [f"{index}.png" for index in range(30)]
    transfer = FakeTransfer(
        files={f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/{name}": b"x" for name in names}
    )
    fetcher = CaptureFetcher(
        transfer=transfer,
        portable_name="dropbot",
        on_queued=lambda: None,
        on_finished=lambda job, ok: None,
    )
    fetcher.start()
    pulls_while_capturing = 0

    for name in names:
        fetcher.enqueue(_job(tmp_path, name))
        time.sleep(0.05)
        pulls_while_capturing = len(transfer.pulls)

    fetcher.stop(timeout=5)

    assert pulls_while_capturing >= 2


def test_large_burst_is_pulled_in_batches_of_the_maximum(tmp_path, no_gui, monkeypatch):
    monkeypatch.setattr(capture_fetcher, "FETCH_BATCH_MAX_FILES", 3)
    names = [f"{index}.png" for index in range(7)]
    transfer = FakeTransfer(
        files={f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/{name}": b"x" for name in names}
    )

    finished = _run(transfer, [_job(tmp_path, name) for name in names])

    assert [len(pull) for pull in transfer.pulls] == [3, 3, 1]
    assert finished == [(name, True) for name in names]


def test_unexpected_error_fails_the_batch_but_not_the_thread(tmp_path, no_gui):

    class _BrokenOnceTransfer(FakeTransfer):
        def pull(self, remote_root, relative_paths, local_root, cancel=None):
            if not self.pulls:
                self.pulls.append(list(relative_paths))

                raise ValueError("unexpected")

            return super().pull(remote_root, relative_paths, local_root, cancel)

    transfer = _BrokenOnceTransfer(
        files={f"{PI_EXPERIMENTS}/{EXPERIMENT}/captures/b.png": b"b"}
    )
    finished = []
    fetcher = CaptureFetcher(
        transfer=transfer,
        portable_name="dropbot",
        on_queued=lambda: None,
        on_finished=lambda job, ok: finished.append((job.describe(), ok)),
    )
    fetcher.start()

    for name in ("a.png", "b.png"):
        fetcher.enqueue(_job(tmp_path, name))
        deadline = time.monotonic() + 5

        while fetcher._pending and time.monotonic() < deadline:
            time.sleep(0.01)

    fetcher.stop(timeout=5)

    assert finished == [("a.png", False), ("b.png", True)]


def test_stop_ends_the_pull_under_way(tmp_path, no_gui):
    started = threading.Event()

    class _HangingTransfer(FakeTransfer):
        def pull(self, remote_root, relative_paths, local_root, cancel=None):
            started.set()
            cancel.wait(5)

            raise RemoteFileTransferError("rsync ended early: stopped")

    finished = []
    fetcher = CaptureFetcher(
        transfer=_HangingTransfer(),
        portable_name="dropbot",
        on_queued=lambda: None,
        on_finished=lambda job, ok: finished.append(ok),
    )
    fetcher.enqueue(_job(tmp_path, "a.png"))
    fetcher.start()
    started.wait(5)
    thread = fetcher._thread
    began = time.monotonic()

    fetcher.stop(timeout=5)

    assert not thread.is_alive()
    assert time.monotonic() - began < 2
    assert finished == []
