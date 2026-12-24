# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Test clearing the viewer after discovering an empty experiment."""

# Standard library imports.
import os

# Third-party imports.
import cv2
import numpy as np
import pytest

# Enthought library imports.
from pyface.qt import QtWidgets
from traitsui.api import Item, View

# Microdrop package imports.
from image_viewer import controller as viewer_controller_mod
from image_viewer.controller import ImageViewerController
from image_viewer.model import ImageViewerModel
from image_viewer.view import ImageCanvasEditor


@pytest.fixture
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def test_selecting_empty_experiment_clears_canvas(qapp, monkeypatch, tmp_path):
    populated = tmp_path / "populated" / "captures"
    empty = tmp_path / "empty" / "captures"
    populated.mkdir(parents=True)
    empty.mkdir(parents=True)
    path = populated / "capture.png"
    frame = np.zeros((8, 8), dtype=np.uint8)
    assert cv2.imwrite(str(path), frame)
    # This existing capture must be settled even after scanning another folder.
    os.utime(path, (1_000, 1_000))

    experiments = [("populated", populated), ("empty", empty)]
    monkeypatch.setattr(
        viewer_controller_mod, "discover_experiments", lambda: experiments
    )
    model = ImageViewerModel(experiments=experiments)
    controller = ImageViewerController(model=model)
    worker = controller._discovery_worker
    requests = []
    monkeypatch.setattr(worker, "submit", requests.append)
    monkeypatch.setattr(controller, "_ensure_load_worker", lambda: None)

    def finish_discovery():
        worker._results.put(controller._discover_request(requests.pop(0)))
        controller.drain_discovered()

    parent = QtWidgets.QWidget()
    view = View(Item("array", show_label=False, editor=ImageCanvasEditor()))
    ui = model.edit_traits(view=view, kind="panel", parent=parent)

    try:
        canvas = ui.get_editors("array")[0]
        model.selected_experiment = "populated"
        finish_discovery()
        assert model.paths == [path]
        assert model.current_path == str(path)
        result = (str(path), frame, controller._requested_settings, (frame, frame))
        controller._load_results.put(result)
        controller.drain_loaded()
        assert not canvas._pixmap_item.pixmap().isNull()

        controller.request_rescan()
        finish_discovery()
        assert model.current_path == str(path)
        assert not canvas._pixmap_item.pixmap().isNull()

        model.selected_experiment = "empty"
        assert model.current_path == str(path)
        finish_discovery()
        controller._load_results.put(result)
        controller.drain_loaded()
        assert model.paths == []
        assert model.current_path == ""
        assert model.array is None
        assert controller._pending_load is None
        assert canvas._pixmap_item.pixmap().isNull()

        model.selected_experiment = "populated"
        assert model.paths == []
        finish_discovery()
        assert model.current_path == str(path)
        assert controller._pending_load[0] == str(path)
    finally:
        ui.dispose()


def test_image_opened_during_the_switch_stays_shown(qapp, monkeypatch, tmp_path):
    populated = tmp_path / "populated" / "captures"
    empty = tmp_path / "empty" / "captures"
    populated.mkdir(parents=True)
    empty.mkdir(parents=True)
    path = populated / "capture.png"
    fresh = empty / "fresh.png"
    frame = np.zeros((8, 8), dtype=np.uint8)
    assert cv2.imwrite(str(path), frame)

    experiments = [("populated", populated), ("empty", empty)]
    monkeypatch.setattr(
        viewer_controller_mod, "discover_experiments", lambda: experiments
    )
    model = ImageViewerModel(experiments=experiments)
    controller = ImageViewerController(model=model)
    controller._capture_readiness.mark_complete(path)
    worker = controller._discovery_worker
    requests = []
    monkeypatch.setattr(worker, "submit", requests.append)
    monkeypatch.setattr(controller, "_ensure_load_worker", lambda: None)

    model.selected_experiment = "populated"
    worker._results.put(controller._discover_request(requests.pop(0)))
    controller.drain_discovered()
    assert model.current_path == str(path)

    # The listing is taken before the capture lands, and applied after it.
    model.selected_experiment = "empty"
    listing = controller._discover_request(requests.pop(0))
    assert cv2.imwrite(str(fresh), frame)
    controller.show_image(fresh)
    worker._results.put(listing)
    controller.drain_discovered()

    assert model.paths == []
    assert model.current_path == str(fresh)
    assert controller._pending_load[0] == str(fresh)


@pytest.fixture
def empty_experiment_switch(qapp, monkeypatch, tmp_path):
    empty = tmp_path / "empty" / "captures"
    another = tmp_path / "another" / "captures"
    empty.mkdir(parents=True)
    another.mkdir(parents=True)
    outside = tmp_path / "outside.png"
    assert cv2.imwrite(str(outside), np.zeros((8, 8), dtype=np.uint8))

    experiments = [("empty", empty), ("another", another)]
    monkeypatch.setattr(
        viewer_controller_mod, "discover_experiments", lambda: experiments
    )
    monkeypatch.setattr(
        viewer_controller_mod, "current_captures_directory", lambda: empty
    )
    model = ImageViewerModel(experiments=experiments)
    controller = ImageViewerController(model=model)
    worker = controller._discovery_worker
    requests = []
    monkeypatch.setattr(worker, "submit", requests.append)
    monkeypatch.setattr(controller, "_ensure_load_worker", lambda: None)

    def discover_next():
        return controller._discover_request(requests.pop(0))

    def finish_discovery():
        worker._results.put(discover_next())
        controller.drain_discovered()

    controller.request_rescan()

    return controller, outside, finish_discovery, discover_next


def test_switch_to_empty_experiment_clears_unlisted_image(empty_experiment_switch):
    controller, outside, finish_discovery, _ = empty_experiment_switch
    model = controller.model

    finish_discovery()
    controller.show_image(outside)
    assert outside not in model.image_mtimes
    assert model.current_path == str(outside)

    model.selected_experiment = "another"
    finish_discovery()

    assert model.paths == []
    assert model.current_path == ""
    assert controller._pending_load is None


def test_first_open_keeps_outside_image_after_initial_listing(empty_experiment_switch):
    controller, outside, finish_discovery, _ = empty_experiment_switch
    model = controller.model

    assert model.browsed_directory == ""
    controller.show_image(outside)
    finish_discovery()

    assert model.browsed_directory
    assert model.paths == []
    assert model.current_path == str(outside)
    assert controller._pending_load[0] == str(outside)


def test_next_empty_switch_clears_image_kept_at_first_open(empty_experiment_switch):
    controller, outside, finish_discovery, _ = empty_experiment_switch
    model = controller.model

    controller.show_image(outside)
    finish_discovery()
    assert model.current_path == str(outside)

    model.selected_experiment = "another"
    finish_discovery()

    assert model.paths == []
    assert model.current_path == ""
    assert controller._pending_load is None


def test_image_opened_for_a_superseded_switch_is_cleared(empty_experiment_switch):
    controller, outside, finish_discovery, _ = empty_experiment_switch
    model = controller.model

    controller.show_image(outside)
    model.selected_experiment = "another"

    # The first folder's listing is dropped: the user has left it.
    finish_discovery()
    assert model.current_path == str(outside)

    finish_discovery()
    assert model.paths == []
    assert model.current_path == ""


def test_returning_to_an_empty_experiment_clears_the_image(empty_experiment_switch):
    controller, _outside, finish_discovery, _ = empty_experiment_switch
    model = controller.model
    path = dict(model.experiments)["another"] / "capture.png"
    assert cv2.imwrite(str(path), np.zeros((8, 8), dtype=np.uint8))
    os.utime(path, (1_000, 1_000))

    # Opened while the empty experiment is the browsed one.
    finish_discovery()
    controller.show_image(path)

    model.selected_experiment = "another"
    finish_discovery()
    assert model.paths == [path]
    assert model.current_path == str(path)

    model.selected_experiment = "empty"
    finish_discovery()
    assert model.paths == []
    assert model.current_path == ""


def test_failed_experiment_lookup_keeps_image_and_listing(
    empty_experiment_switch, monkeypatch
):
    controller, _outside, finish_discovery, _ = empty_experiment_switch
    model = controller.model
    experiments = dict(model.experiments)
    path = experiments["empty"] / "capture.png"
    frame = np.zeros((8, 8), dtype=np.uint8)
    assert cv2.imwrite(str(path), frame)
    controller._capture_readiness.mark_complete(path)

    finish_discovery()
    result = (str(path), frame, controller._requested_settings, (frame, frame))
    controller._load_results.put(result)
    controller.drain_loaded()
    assert model.array is frame
    assert model.paths == [path]
    assert model.current_path == str(path)

    with monkeypatch.context() as lookup:
        lookup.setattr(
            viewer_controller_mod, "current_captures_directory", lambda: None
        )
        controller.request_rescan()
        finish_discovery()

    assert model.browsed_directory == str(path.parent)
    assert model.paths == [path]
    assert model.current_path == str(path)
    assert model.array is frame

    another = experiments["another"]
    monkeypatch.setattr(
        viewer_controller_mod, "current_captures_directory", lambda: another
    )
    controller.request_rescan()
    finish_discovery()

    assert model.browsed_directory == str(another)
    assert model.paths == []
    assert model.current_path == ""
    assert model.array is None


def test_old_experiment_scan_keeps_image_opened_for_current_experiment(
    empty_experiment_switch, monkeypatch
):
    controller, _outside, _, discover_next = empty_experiment_switch
    model = controller.model
    old_listing = discover_next()
    another = dict(model.experiments)["another"]
    monkeypatch.setattr(
        viewer_controller_mod, "current_captures_directory", lambda: another
    )

    controller.request_rescan()
    current_listing = discover_next()
    fresh = another / "fresh.png"
    assert cv2.imwrite(str(fresh), np.zeros((8, 8), dtype=np.uint8))
    controller.show_image(fresh)

    worker = controller._discovery_worker
    worker._results.put(old_listing)
    controller.drain_discovered()
    assert model.browsed_directory == ""
    assert model.current_path == str(fresh)

    worker._results.put(current_listing)
    controller.drain_discovered()
    assert model.browsed_directory == str(another)
    assert model.paths == []
    assert model.current_path == str(fresh)
    assert controller._pending_load[0] == str(fresh)


def test_pending_jump_survives_dropped_discovery(empty_experiment_switch, monkeypatch):
    controller, _outside, finish_discovery, discover_next = empty_experiment_switch
    finish_discovery()

    controller.request_rescan(jump=(-1, "last"))
    pending_jump = controller._pending_jump
    assert pending_jump is not None
    result = discover_next()

    with monkeypatch.context() as lookup:
        lookup.setattr(
            viewer_controller_mod, "current_captures_directory", lambda: None
        )
        controller._discovery_worker._results.put(result)
        controller.drain_discovered()

    assert controller._pending_jump == pending_jump

    controller.request_rescan()
    finish_discovery()
    assert controller._pending_jump is None
