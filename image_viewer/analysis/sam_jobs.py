# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Off-GUI SAM job runner: pick / detect-all / track, each a daemon
thread that streams ``(kind, payload)`` tuples through a thread-safe
queue for the dock pane's drain timer to empty on the GUI thread —
this plugin's established off-GUI pattern (see ``roi_batch.py``).

Track is the interesting one: it ports the PROTO ``droplet_roi``
prototype's ``TrackWorker.run`` pipeline (labelme-derived) without Qt.
A prefetch thread loads + normalizes + encodes each frame that will be
segmented (drift_plan.drift_steps picks them: every ``interval``-th
frame, plus always the last — the skipped frames are simply never
emitted, so the consumer's previous geometry carries forward for free)
while the consumer decodes each ROI's center in a small pool and chains
the found center into the next segmented frame, restarting it from any
shape the user corrected on the way. A detection outside the candidate
size window is rejected rather than chained: the ROI keeps its last good
shape on that frame and the next one is segmented from where it was.
"""

# Standard library imports.
import math
import queue
import threading
from concurrent.futures import ThreadPoolExecutor

# Third-party imports.
import cv2
import numpy as np

# Enthought library imports.
from traits.api import Bool, HasTraits, Instance

# Local imports.
from .analysis_settings import AnalysisSettings
from .consts import (
    AI_RESULTS_QUEUE_MAXSIZE,
    CLIP_NEIGHBORHOOD_HALF_PX,
    CLIP_SATURATED_FRACTION,
)
from .perspective import embedding_id, warp_frame
from .roi_geometry import centre_of, normalize, outline_of
from .sam_detect import (
    candidate_from_detection,
    normalize_to_uint8,
    suppress_with_votes,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Queue message kinds.
PICK_RESULT = "pick"
DETECT_PROGRESS = "detect_progress"
DETECT_RESULT = "detect"
TRACK_FRAME = "track_frame"
TRACK_FINISHED = "track_finished"
AI_FAILED = "ai_failed"

#: Poll interval (s) for bounded queue puts so cancellation wakes promptly.
_QUEUE_PUT_TIMEOUT_S = 0.1

#: Known sensor full-scale saturation codes for 16-bit containers
#: (10-bit, 12-bit, 14-bit, 16-bit). 8-bit frames only saturate at 255.
_SENSOR_MAX_CODES_U16 = (1023, 4095, 16383, 65535)

#: Extra border (px) beyond an ROI's expected footprint that must also be
#: saturated before treating a seed as clipped, so large droplets with a
#: clipped bright core and a visible rim stay active.
_CLIP_BORDER_MARGIN_PX = 8

#: Subsampling stride for the cheap pre-wait saturation cluster gate.
_CLIP_GATE_STRIDE_PX = 4

#: Minimum fraction of a 24x24-px (6x6 subsampled) block at ``ceiling``
#: required before the prefetcher synchronizes with tracked centers.
#: Pigeonhole lower bound for any >=24x24 patch with >=98% saturated
#: pixels is 25/36 (~0.694), so 0.65 is a sound necessary condition.
_CLIP_GATE_FRACTION = 0.65


def _saturation_ceiling(frame):
    """Known sensor saturation code present in ``frame``, or None."""
    if frame is None or frame.ndim != 2 or frame.size == 0:
        return None

    if frame.dtype == np.uint8:
        return 255 if int(frame.max()) == 255 else None

    if frame.dtype == np.uint16:
        frame_max = int(frame.max())

        return frame_max if frame_max in _SENSOR_MAX_CODES_U16 else None

    return None


def _has_saturated_cluster(
    frame, ceiling, neighborhood_half_px=CLIP_NEIGHBORHOOD_HALF_PX
):
    """Cheap necessary-condition gate for whether ``frame`` can possibly
    contain a clipped seed neighborhood. Rules out ordinary frames with
    isolated hot pixels or scattered specular highlights so the prefetcher
    does not serialize on tracked centers."""
    if ceiling is None:
        return False

    sample = frame[::_CLIP_GATE_STRIDE_PX, ::_CLIP_GATE_STRIDE_PX]
    mask = (sample == ceiling).astype(np.uint8)
    min_side = max(1, neighborhood_half_px // _CLIP_GATE_STRIDE_PX)
    kh = min(min_side, mask.shape[0])
    kw = min(min_side, mask.shape[1])

    if int(np.count_nonzero(mask)) < math.ceil(_CLIP_GATE_FRACTION * kh * kw):
        return False

    density = cv2.boxFilter(
        mask,
        cv2.CV_32F,
        (kw, kh),
        normalize=True,
        borderType=cv2.BORDER_CONSTANT,
    )

    return bool(density.max() >= _CLIP_GATE_FRACTION)


def _clip_half_extents(kind, geometry, neighborhood_half_px=CLIP_NEIGHBORHOOD_HALF_PX):
    """Conservative ``(half_w, half_h)`` inspection window around a seed,
    covering the ROI's expected footprint plus border, with a minimum
    half-width of ``neighborhood_half_px``."""
    kind, values = normalize(kind, geometry)

    if kind == "ellipse":
        _cx, _cy, rx, ry, angle = values
        rad = math.radians(angle)
        cos_a = math.cos(rad)
        sin_a = math.sin(rad)
        half_w = math.hypot(rx * cos_a, ry * sin_a)
        half_h = math.hypot(rx * sin_a, ry * cos_a)
    else:
        points = outline_of(kind, values)

        if len(points):
            cx, cy = centre_of(kind, values)
            half_w = float(np.max(np.abs(points[:, 0] - cx)))
            half_h = float(np.max(np.abs(points[:, 1] - cy)))
        else:
            half_w = half_h = 0.0

    if not (math.isfinite(half_w) and math.isfinite(half_h)):
        return neighborhood_half_px, neighborhood_half_px

    hx = max(neighborhood_half_px, int(math.ceil(half_w)) + _CLIP_BORDER_MARGIN_PX)
    hy = max(neighborhood_half_px, int(math.ceil(half_h)) + _CLIP_BORDER_MARGIN_PX)

    return hx, hy


def _is_clipped_seed(
    frame,
    center,
    ceiling,
    half_extents=None,
    neighborhood_half_px=CLIP_NEIGHBORHOOD_HALF_PX,
    saturated_fraction=CLIP_SATURATED_FRACTION,
):
    """Whether ``center`` sits inside a uniformly saturated neighborhood
    at ``ceiling`` on the unnormalized frame."""
    if ceiling is None:
        return False

    cx, cy = center

    if not (math.isfinite(cx) and math.isfinite(cy)):
        return False

    height, width = frame.shape
    ix = int(round(cx))
    iy = int(round(cy))

    if not (0 <= ix < width and 0 <= iy < height):
        return False

    if int(frame[iy, ix]) != ceiling:
        return False

    if half_extents is None:
        hx = hy = neighborhood_half_px
    else:
        hx = max(neighborhood_half_px, int(half_extents[0]))
        hy = max(neighborhood_half_px, int(half_extents[1]))

    y0 = max(0, iy - hy)
    y1 = min(height, iy + hy)
    x0 = max(0, ix - hx)
    x1 = min(width, ix + hx)
    patch = frame[y0:y1, x0:x1]

    if patch.size == 0:
        return False

    saturated = int(np.count_nonzero(patch == ceiling))

    return saturated >= saturated_fraction * patch.size


def put_cancellable(target, item, stop=None):
    """Put ``item`` onto bounded queue ``target``, returning False if
    ``stop`` fires while waiting for space."""
    if stop is None:
        target.put(item)

        return True

    while not stop.is_set():
        try:
            target.put(item, timeout=_QUEUE_PUT_TIMEOUT_S)

            return True
        except queue.Full:
            continue

    return False


def stop_prefetcher(cancel, ready, prefetcher):
    """Signal the prefetcher to stop, drain ``ready`` so it cannot block
    on a full queue, and wait for it to exit."""
    cancel.set()

    while True:
        try:
            ready.get_nowait()
        except queue.Empty:
            break

    if prefetcher is not None:
        prefetcher.join(timeout=10)


class _JobRunnerBase(HasTraits):
    """Shared single-job, bounded-queue runner plumbing for SAM and rim
    jobs. Lifecycle methods run on the GUI thread; worker threads only
    read per-job cancel/discard events and enqueue onto the per-job
    results queue."""

    #: GUI-drained bounded result queue of (kind, payload) tuples.
    results = Instance(queue.Queue)

    #: Whether a track job is active — stays True from launch until the
    #: GUI consumes its TRACK_FINISHED message or discards the queue.
    track_running = Bool(False)

    _thread = Instance(object)

    #: threading.Event / Lock are unnameable as Traits types; Instance(object)
    #: is the narrow-not-Any choice for them.
    _cancel = Instance(object)
    _discard = Instance(object)
    _job_lock = Instance(object)

    def _results_default(self):
        return queue.Queue(maxsize=AI_RESULTS_QUEUE_MAXSIZE)

    def __cancel_default(self):
        return threading.Event()

    def __discard_default(self):
        return threading.Event()

    def __job_lock_default(self):
        return threading.Lock()

    @property
    def active(self):
        """Whether a worker thread is currently alive or holds the job lock."""
        return (
            self._thread is not None and self._thread.is_alive()
        ) or self._job_lock.locked()

    def cancel(self, discard=False):
        """Cancel the running job. With ``discard=True`` (superseded job,
        experiment switch, or shutdown), also abandon its queue so no
        stragglers drain and the dying worker never blocks on a full queue."""
        self._cancel.set()

        if discard:
            self._discard.set()
            self.results = queue.Queue(maxsize=AI_RESULTS_QUEUE_MAXSIZE)
            self._cancel = threading.Event()
            self._discard = threading.Event()
            self.track_running = False

    def finish_track(self):
        """Mark tracking inactive once the GUI consumes TRACK_FINISHED."""
        self.track_running = False

    def _start_job(self, is_track=False):
        self.cancel(discard=True)
        self.track_running = is_track

        return self._cancel, self._discard, self.results


class SamJobRunner(_JobRunnerBase):
    """Runs one SAM job (pick, detect-all, or track) at a time off the
    GUI thread. Starting any job cancels whichever one is running and
    swaps in a fresh bounded results queue, so a superseded job's
    stragglers never drain and never deadlock."""

    # -- pick -----------------------------------------------------------

    def pick(self, refiner, image_id, gray_u16, x, y, cache_id=None, settings=None):
        """One click -> one SAM point prompt -> one Candidate (or
        None). ``cache_id`` keys the encoder's cache when the pixels are
        not the file's own (perspective-warped); ``image_id`` otherwise."""
        cancel, discarded, results = self._start_job()
        thread = threading.Thread(
            target=self._run_pick,
            args=(
                refiner,
                image_id,
                cache_id or image_id,
                gray_u16,
                x,
                y,
                cancel,
                discarded,
                results,
                settings,
            ),
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def _run_pick(
        self,
        refiner,
        image_id,
        cache_id,
        gray_u16,
        x,
        y,
        cancel,
        discarded,
        results,
        settings=None,
    ):
        settings = settings or AnalysisSettings()

        with self._job_lock:
            if cancel.is_set():
                return

            try:
                gray_u8 = normalize_to_uint8(
                    gray_u16,
                    low_pct=settings.ai_normalize_low_percentile,
                    high_pct=settings.ai_normalize_high_percentile,
                )

                if cancel.is_set():
                    return

                refiner.prepare(cache_id, gray_u8)

                if cancel.is_set():
                    return

                detection = refiner.segment_point(cache_id, x, y)

                if cancel.is_set():
                    return

                candidate = (
                    candidate_from_detection(detection, prompt=[x, y], source="click")
                    if detection is not None
                    else None
                )
            except Exception as error:
                logger.warning(f"SAM pick failed: {error}")
                put_cancellable(
                    results,
                    (AI_FAILED, {"stage": "pick", "error": str(error)}),
                    discarded,
                )

                return

            if not cancel.is_set():
                put_cancellable(
                    results,
                    (PICK_RESULT, {"image_id": image_id, "candidate": candidate}),
                    discarded,
                )

    # -- detect-all -------------------------------------------------------

    def detect_all(
        self, refiner, image_id, gray_u16, capture_time, cache_id=None, settings=None
    ):
        """Point-grid sweep -> every droplet on this frame (``cache_id``
        as for pick)."""
        cancel, discarded, results = self._start_job()
        thread = threading.Thread(
            target=self._run_detect_all,
            args=(
                refiner,
                image_id,
                cache_id or image_id,
                gray_u16,
                capture_time,
                cancel,
                discarded,
                results,
                settings,
            ),
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def _run_detect_all(
        self,
        refiner,
        image_id,
        cache_id,
        gray_u16,
        capture_time,
        cancel,
        discarded,
        results,
        settings=None,
    ):
        settings = settings or AnalysisSettings()

        def report_progress(done, total):
            try:
                results.put_nowait((DETECT_PROGRESS, {"done": done, "total": total}))
            except queue.Full:
                # Progress ticks are advisory; never block the sweep.
                pass

        with self._job_lock:
            if cancel.is_set():
                return

            try:
                gray_u8 = normalize_to_uint8(
                    gray_u16,
                    low_pct=settings.ai_normalize_low_percentile,
                    high_pct=settings.ai_normalize_high_percentile,
                )

                if cancel.is_set():
                    return

                refiner.prepare(cache_id, gray_u8)

                if cancel.is_set():
                    return

                triples = refiner.segment_grid(
                    cache_id,
                    gray_u8.shape,
                    target_points=settings.ai_detect_grid_target_points,
                    progress_cb=report_progress,
                    cancel=cancel,
                    min_mask_area_px=settings.ai_detect_min_mask_area_px,
                    max_mask_area_fraction=settings.ai_detect_max_mask_area_fraction,
                    max_workers=settings.ai_decode_max_workers,
                )

                if cancel.is_set():
                    return

                prompt_by_id = {
                    id(detection): prompt for detection, prompt, _ in triples
                }
                kept = suppress_with_votes(
                    [(detection, votes) for detection, _, votes in triples]
                )
                candidates = [
                    candidate
                    for detection, votes in kept
                    if (
                        candidate := candidate_from_detection(
                            detection,
                            prompt=prompt_by_id[id(detection)],
                            votes=votes,
                        )
                    )
                    is not None
                ]
            except Exception as error:
                logger.warning(f"SAM detect failed: {error}")
                put_cancellable(
                    results,
                    (AI_FAILED, {"stage": "detect", "error": str(error)}),
                    discarded,
                )

                return

            if not cancel.is_set():
                put_cancellable(
                    results,
                    (
                        DETECT_RESULT,
                        {
                            "image_id": image_id,
                            "capture_time": capture_time,
                            "candidates": candidates,
                        },
                    ),
                    discarded,
                )

    # -- track ------------------------------------------------------------

    def track(
        self,
        refiner,
        steps,
        start_geometries,
        min_size,
        max_size,
        perspective=(),
        start_shapes=None,
        settings=None,
    ):
        """Track each ROI across ``steps`` (drift_plan.drift_steps: the
        frames to segment, in series order, each with the seeds the user's
        corrections restart ROIs from and the ROIs held off it), starting
        from ``start_geometries`` = {roi_id: (cx, cy)}. A detection whose
        size (mean ellipse diameter, px — ``Candidate.size``) falls
        outside ``[min_size, max_size]`` is rejected. Every frame is
        warped by ``perspective`` first (() for none), the space the ROIs
        were drawn in. Optional ``start_shapes`` = {roi_id: (kind, geometry)}
        sizes each ROI's clipping inspection window to cover its expected
        footprint plus border."""
        cancel, discarded, results = self._start_job(is_track=True)
        thread = threading.Thread(
            target=self._run_track,
            args=(
                refiner,
                steps,
                start_geometries,
                min_size,
                max_size,
                perspective,
                cancel,
                results,
                discarded,
                start_shapes,
                settings,
            ),
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def _run_track(
        self,
        refiner,
        steps,
        start_geometries,
        min_size,
        max_size,
        perspective,
        cancel,
        results,
        discarded=None,
        start_shapes=None,
        settings=None,
    ):
        settings = settings or AnalysisSettings()
        clip_half_px = settings.clip_neighborhood_half_px
        clip_fraction = settings.clip_saturated_fraction
        total = len(steps)
        frames_done = 0
        failure = None
        ready = queue.Queue(maxsize=2)
        centers = dict(start_geometries)
        clip_extents = {
            roi_id: _clip_half_extents(
                kind, geometry, neighborhood_half_px=clip_half_px
            )
            for roi_id, (kind, geometry) in (start_shapes or {}).items()
        }
        centers_cond = threading.Condition()
        centers_ready_for = 0
        consumer_done = False

        def prefetch():
            known_roi_ids = set(start_geometries)

            try:
                for step_index, (path, capture_time, seeds, held) in enumerate(steps):
                    if cancel.is_set():
                        return

                    known_roi_ids.update(seeds)
                    image = cv2.imread(path, cv2.IMREAD_ANYDEPTH | cv2.IMREAD_GRAYSCALE)

                    if image is None:
                        put_cancellable(
                            ready, ("error", f"could not read frame: {path}"), cancel
                        )
                        return

                    warped = warp_frame(image, perspective)
                    del image

                    if cancel.is_set():
                        del warped
                        return

                    ceiling = _saturation_ceiling(warped)
                    clipped = []

                    if ceiling is not None and _has_saturated_cluster(
                        warped, ceiling, neighborhood_half_px=clip_half_px
                    ):
                        with centers_cond:
                            while (
                                centers_ready_for < step_index
                                and not consumer_done
                                and not cancel.is_set()
                            ):
                                centers_cond.wait(timeout=_QUEUE_PUT_TIMEOUT_S)

                            if consumer_done or cancel.is_set():
                                del warped
                                return

                            frame_centers = dict(centers)

                        frame_centers.update(seeds)
                        active_ids = [
                            roi_id for roi_id in frame_centers if roi_id not in held
                        ]
                        clipped = [
                            roi_id
                            for roi_id in active_ids
                            if _is_clipped_seed(
                                warped,
                                frame_centers[roi_id],
                                ceiling,
                                half_extents=clip_extents.get(roi_id),
                                neighborhood_half_px=clip_half_px,
                                saturated_fraction=clip_fraction,
                            )
                        ]
                        has_usable_seeds = len(clipped) < len(active_ids)
                    else:
                        has_usable_seeds = any(
                            roi_id not in held for roi_id in known_roi_ids
                        )

                    if has_usable_seeds:
                        gray_u8 = normalize_to_uint8(
                            warped,
                            low_pct=settings.ai_normalize_low_percentile,
                            high_pct=settings.ai_normalize_high_percentile,
                        )
                        del warped

                        if cancel.is_set():
                            del gray_u8
                            return

                        refiner.prepare(embedding_id(path, perspective), gray_u8)
                        del gray_u8
                    else:
                        del warped

                    if not put_cancellable(
                        ready,
                        ("frame", (path, capture_time, seeds, held, clipped)),
                        cancel,
                    ):
                        return
            except Exception as error:
                put_cancellable(ready, ("error", str(error)), cancel)
                return

            put_cancellable(ready, ("end", None), cancel)

        with self._job_lock:
            prefetcher = None

            try:
                if not cancel.is_set():
                    prefetcher = threading.Thread(target=prefetch, daemon=True)
                    prefetcher.start()

                with ThreadPoolExecutor(
                    max_workers=settings.ai_decode_max_workers
                ) as pool:
                    while not cancel.is_set():
                        try:
                            kind, payload = ready.get(timeout=0.2)
                        except queue.Empty:
                            continue

                        if kind == "end":
                            break

                        if kind == "error":
                            failure = payload
                            logger.warning(f"SAM track failed: {payload}")
                            break

                        path, capture_time, seeds, held, clipped = payload
                        cache_id = embedding_id(path, perspective)
                        clipped_set = set(clipped)
                        # A user's correction restarts the chain; an ROI held
                        # off the frame (corrected or deleted there) is not
                        # segmented and gets nothing written.
                        with centers_cond:
                            centers.update(seeds)
                            frame_centers = dict(centers)

                        roi_ids = [
                            roi_id for roi_id in frame_centers if roi_id not in held
                        ]
                        usable_roi_ids = [
                            roi_id for roi_id in roi_ids if roi_id not in clipped_set
                        ]

                        if clipped:
                            logger.info(
                                f"Drift check {path}: skipped {len(clipped)} clipped "
                                f"ROI(s) ({', '.join(clipped)})"
                            )

                        def segment_one(roi_id, center, frame_id=cache_id):
                            if cancel.is_set():
                                return roi_id, None

                            detection = refiner.segment_point(
                                frame_id, center[0], center[1]
                            )

                            if detection is None:
                                return roi_id, None

                            # Convert immediately so full-resolution masks do
                            # not accumulate across 10-20+ ROIs.
                            return roi_id, candidate_from_detection(
                                detection, prompt=list(center)
                            )

                        futures = [
                            (
                                roi_id,
                                pool.submit(segment_one, roi_id, frame_centers[roi_id]),
                            )
                            for roi_id in usable_roi_ids
                        ]
                        candidates = {
                            roi_id: None for roi_id in roi_ids if roi_id in clipped_set
                        }
                        rejected = {}
                        updated_centers = {}
                        aborted = False

                        for roi_id, future in futures:
                            if cancel.is_set():
                                for _roi_id, pending in futures:
                                    pending.cancel()

                                aborted = True
                                break

                            _roi_id, candidate = future.result()

                            # An out-of-window mask (a background grab, a
                            # speck) counts as no detection: chaining its
                            # centre would drag the ROI off the droplet.
                            if candidate is not None and not (
                                min_size <= candidate.size <= max_size
                            ):
                                rejected[roi_id] = candidate.size
                                logger.info(
                                    f"Drift check {path}: rejected ROI {roi_id}, "
                                    f"size {candidate.size:.1f} px outside "
                                    f"{min_size}-{max_size} px"
                                )
                                candidate = None

                            candidates[roi_id] = candidate

                            if candidate is not None:
                                updated_centers[roi_id] = (
                                    candidate.ellipse[0],
                                    candidate.ellipse[1],
                                )

                        if aborted:
                            break

                        with centers_cond:
                            centers.update(updated_centers)
                            centers_ready_for += 1
                            centers_cond.notify_all()

                        next_done = frames_done + 1

                        if not put_cancellable(
                            results,
                            (
                                TRACK_FRAME,
                                {
                                    "capture_time": capture_time,
                                    "candidates": candidates,
                                    # {roi_id: size} of the detections the
                                    # size window turned away on this frame.
                                    "rejected": rejected,
                                    # [roi_id, ...] skipped because the seed
                                    # neighborhood was uniformly clipped.
                                    "clipped": list(clipped),
                                    # Progress in checked-frame units: done and
                                    # total both count only the frames the
                                    # tracker segments (every interval-th plus
                                    # the last).
                                    "done": next_done,
                                    "total": total,
                                },
                            ),
                            discarded,
                        ):
                            break

                        frames_done = next_done
            except Exception as error:
                failure = str(error)
                logger.warning(f"SAM track failed: {error}")
            finally:
                with centers_cond:
                    consumer_done = True
                    centers_cond.notify_all()

                stop_prefetcher(cancel, ready, prefetcher)

                put_cancellable(
                    results,
                    (
                        TRACK_FINISHED,
                        {
                            "frames_done": frames_done,
                            "total": total,
                        },
                    ),
                    discarded,
                )

                # After the finish message, so its summary does not overwrite
                # the failure on the progress readout.
                if failure is not None:
                    put_cancellable(
                        results,
                        (AI_FAILED, {"stage": "track", "error": failure}),
                        discarded,
                    )
