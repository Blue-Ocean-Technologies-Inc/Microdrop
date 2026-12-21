# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Off-GUI rim tracer job: follows every ROI's droplet by its bright rim
(rim_tracer) through the frames after the shown one, on a daemon thread
that streams the same ``(kind, payload)`` messages as SamJobRunner's
track — TRACK_FRAME per frame, then TRACK_FINISHED, or AI_FAILED — so
the AI controller drains both runners alike.

A prefetch thread reads and warps each frame while the consumer traces
it. Every frame is traced (the search window assumes consecutive
frames); a user's correction restarts its ROI's chain from that shape,
and an ROI held off a frame is not traced or written there. A trace
outside the size window is rejected: nothing is written and the chain
keeps its last good rim. Traced rims pass through a centred temporal
median, so each frame's shapes are emitted a few frames later, and the
rest on finishing or stopping."""

# Standard library imports.
import itertools
import queue
import threading

# Third-party imports.
import cv2

# Local imports.
from .analysis_settings import AnalysisSettings
from .consts import (
    RIM_SEARCH_PX_DEFAULT,
    RIM_WIDTH_PX_DEFAULT,
)
from .perspective import warp_frame
from .rim_tracer import (
    RimTemporalMedian,
    chain_from_shape,
    rim_ellipse,
    rim_polygon,
    trace_chain,
)
from .sam_detect import Candidate
from .sam_jobs import (
    AI_FAILED,
    TRACK_FINISHED,
    TRACK_FRAME,
    _JobRunnerBase,
    put_cancellable,
    stop_prefetcher,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def candidate_from_rim(centre, radii):
    """The traced rim as a Candidate: its polygon and fitted ellipse."""
    return Candidate(
        polygon=[float(value) for value in rim_polygon(centre, radii).ravel()],
        ellipse=rim_ellipse(centre, radii),
    )


class RimJobRunner(_JobRunnerBase):
    """Runs one rim trace at a time off the GUI thread. Starting one
    cancels whichever is running and swaps in a fresh bounded results
    queue, so a superseded trace's stragglers never drain or deadlock."""

    def track(
        self,
        steps,
        start_shapes,
        min_size,
        max_size,
        perspective=(),
        rim_width_px=RIM_WIDTH_PX_DEFAULT,
        search_px=RIM_SEARCH_PX_DEFAULT,
        start_frame=None,
        settings=None,
    ):
        """Trace each ROI across ``steps`` (drift_plan.rim_steps: every
        later frame in series order, each with the shapes the user's
        corrections restart ROIs from and the ROIs held off it), starting
        from ``start_shapes`` = {roi_id: (kind, geometry)}. A trace whose
        size (mean ellipse diameter, px — ``Candidate.size``) falls
        outside ``[min_size, max_size]`` is rejected. Every frame is
        warped by ``perspective`` first (() for none), the space the ROIs
        were drawn in. ``start_frame`` is (path, capture_time) of the
        image the start shapes were drawn on: they are traced there first,
        so the first later frame chains from a rim rather than a shape."""
        cancel, discarded, results = self._start_job(is_track=True)
        thread = threading.Thread(
            target=self._run_track,
            args=(
                steps,
                start_shapes,
                min_size,
                max_size,
                perspective,
                rim_width_px,
                search_px,
                start_frame,
                cancel,
                results,
                discarded,
                settings,
            ),
            daemon=True,
        )
        self._thread = thread
        thread.start()

    def _run_track(
        self,
        steps,
        start_shapes,
        min_size,
        max_size,
        perspective,
        rim_width_px,
        search_px,
        start_frame,
        cancel,
        results,
        discarded=None,
        settings=None,
    ):
        settings = settings or AnalysisSettings()
        smooth_frames = settings.rim_smooth_frames

        if smooth_frames % 2 == 0:
            smooth_frames += 1

        gap_seconds = settings.rim_gap_seconds
        gap_search_px = settings.rim_gap_search_px
        total = len(steps)
        traced = 0
        emitted = 0
        failure = None
        ready = queue.Queue(maxsize=2)

        segments = itertools.count()
        chains = {
            roi_id: chain_from_shape(kind, geometry, next(segments))
            for roi_id, (kind, geometry) in start_shapes.items()
        }
        smoother = RimTemporalMedian(window=smooth_frames)
        rejected_by_time = {}
        previous_time = None

        def emit(finished_frames):
            nonlocal emitted

            for capture_time, rims in finished_frames:
                rejected = rejected_by_time.pop(capture_time, {})
                candidates = {
                    roi_id: candidate_from_rim(centre, radii)
                    for roi_id, (centre, radii) in rims.items()
                }
                candidates.update(dict.fromkeys(rejected))

                if not put_cancellable(
                    results,
                    (
                        TRACK_FRAME,
                        {
                            "capture_time": capture_time,
                            "candidates": candidates,
                            "rejected": rejected,
                            "done": traced,
                            "total": total,
                        },
                    ),
                    discarded,
                ):
                    return False

                emitted += 1

            return True

        with self._job_lock:
            prefetcher = None

            try:
                if not cancel.is_set():
                    prefetcher = threading.Thread(
                        target=_prefetch,
                        args=(steps, perspective, cancel, ready),
                        daemon=True,
                    )
                    prefetcher.start()

                # Not emitted: the shown image keeps the user's shapes. A start
                # shape whose rim is not found there stays the prior.
                if start_frame is not None and not cancel.is_set():
                    start_path, previous_time = start_frame
                    image = _read_frame(start_path, perspective)

                    for chain in chains.values():
                        if cancel.is_set():
                            break

                        radii, centre, good = trace_chain(
                            image,
                            chain,
                            search_px,
                            rim_width_px,
                            gap_search_px=gap_search_px,
                        )

                        if (
                            good.any()
                            and min_size <= _rim_size(centre, radii) <= max_size
                        ):
                            chain.centre, chain.radii = centre, radii
                            chain.from_shape = False

                    del image

                while not cancel.is_set():
                    try:
                        kind, payload = ready.get(timeout=0.2)
                    except queue.Empty:
                        continue

                    if kind == "end":
                        break

                    if kind == "error":
                        raise RuntimeError(payload)

                    path, capture_time, seeds, held, image = payload
                    after_gap = (
                        previous_time is not None
                        and capture_time - previous_time > gap_seconds
                    )
                    previous_time = capture_time

                    # A user's correction restarts its chain from that shape;
                    # a long gap starts a new median segment for every chain.
                    for roi_id, (seed_kind, geometry) in seeds.items():
                        chains[roi_id] = chain_from_shape(
                            seed_kind, geometry, next(segments)
                        )

                    if after_gap:
                        for chain in chains.values():
                            chain.segment = next(segments)

                    traces = {}
                    rejected = {}
                    aborted = False

                    for roi_id, chain in chains.items():
                        if cancel.is_set():
                            aborted = True
                            break

                        if roi_id in held:
                            continue

                        radii, centre, good = trace_chain(
                            image,
                            chain,
                            search_px,
                            rim_width_px,
                            after_gap,
                            gap_search_px=gap_search_px,
                        )
                        size = _rim_size(centre, radii)

                        # An out-of-window rim (a speck ring, a background
                        # edge) counts as nothing found: chaining it would
                        # drag the ROI off the droplet.
                        if not min_size <= size <= max_size:
                            rejected[roi_id] = size
                            logger.info(
                                f"Rim trace {path}: rejected ROI {roi_id}, size "
                                f"{size:.1f} px outside {min_size}-{max_size} px"
                            )
                            continue

                        chain.centre, chain.radii, chain.from_shape = (
                            centre,
                            radii,
                            False,
                        )
                        traces[roi_id] = (chain.segment, centre, radii)
                        logger.debug(
                            f"Rim trace {path}: ROI {roi_id} rim found on "
                            f"{good.mean():.0%} of rays"
                        )

                    del image

                    if aborted:
                        break

                    traced += 1
                    rejected_by_time[capture_time] = rejected

                    if not emit(smoother.push(capture_time, traces)):
                        break

                # Stopped or finished, the frames already traced are kept
                # unless the job was discarded (experiment switch / shutdown).
                if discarded is None or not discarded.is_set():
                    emit(smoother.flush())
            except Exception as error:
                failure = str(error)
                logger.warning(f"Rim trace failed: {error}")
            finally:
                stop_prefetcher(cancel, ready, prefetcher)

                put_cancellable(
                    results,
                    (TRACK_FINISHED, {"frames_done": emitted, "total": total}),
                    discarded,
                )

                # After the finish message, so its summary does not overwrite
                # the failure on the progress readout.
                if failure is not None:
                    put_cancellable(
                        results,
                        (AI_FAILED, {"stage": "rim trace", "error": failure}),
                        discarded,
                    )


def _prefetch(steps, perspective, cancel, ready):
    """Read and warp each step's frame ahead of the tracer, handing
    ("frame", (path, capture_time, seeds, held, image)) to ``ready``,
    then ("end", None) — or ("error", message) and stop."""
    try:
        for path, capture_time, seeds, held in steps:
            if cancel.is_set():
                return

            frame = (path, capture_time, seeds, held, _read_frame(path, perspective))

            if not put_cancellable(ready, ("frame", frame), cancel):
                return
    except Exception as error:
        put_cancellable(ready, ("error", str(error)), cancel)
        return

    put_cancellable(ready, ("end", None), cancel)


def _read_frame(path, perspective):
    """The frame at ``path`` as a grayscale array, warped by
    ``perspective``."""
    image = cv2.imread(path, cv2.IMREAD_ANYDEPTH | cv2.IMREAD_GRAYSCALE)

    if image is None:
        raise RuntimeError(f"could not read frame: {path}")

    return warp_frame(image, perspective)


def _rim_size(centre, radii):
    """The rim's size as the size window reads it: the mean diameter of
    its fitted ellipse (``Candidate.size``)."""
    _cx, _cy, rx, ry, _angle = rim_ellipse(centre, radii)

    return rx + ry
