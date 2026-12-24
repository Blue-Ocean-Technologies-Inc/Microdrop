# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Controller for the AI (SAM) ROI tools: reacts to the pick/detect/track
toolbuttons and canvas events, gates every launch on the model being
downloaded, and drains the off-GUI job runner's results into the shared
analysis model. The rim tracer (Trace rims) lives here too: it needs no
model, but follows the ROIs through later frames as Track does and
reports through the same messages. All observers run on the GUI thread;
the only off-thread work is inside SamJobRunner and RimJobRunner.

Sanctioned exception to the analysis package's Qt-free rule: the model
gate below (``_ensure_model_ready``) deliberately imports
``download_ai_model`` from ``..sam_download``, a Qt view-layer module,
because the blocking cancellable download progress dialog lives there."""

# Standard library imports.
import queue
import time
from contextlib import contextmanager

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    Dict,
    Either,
    Float,
    HasTraits,
    Instance,
    Int,
    Str,
    Tuple,
    observe,
)

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import information

# Local imports.
from ..discovery import capture_timestamp
from ..model import ImageViewerModel
from ..sam_download import download_ai_model, model_is_cached
from .analysis_settings import analysis_settings_from
from .consts import (
    AI_DRAIN_MAX_FRAMES_PER_TICK,
    AI_DRAIN_TIME_BUDGET_S,
)
from .drift_plan import drift_steps, rim_steps
from .perspective import embedding_id, warp_frame
from .protocol_guard import proceed_despite_protocol
from .rim_jobs import RimJobRunner
from .roi_geometry import centre_of
from .roi_model import RoiAnalysisModel
from .sam_detect import (
    DEFAULT_AI_MODEL,
    SamRefiner,
    gpu_encoder_available,
    sam_available,
    set_gpu_encoder_enabled,
)
from .sam_jobs import (
    AI_FAILED,
    DETECT_PROGRESS,
    DETECT_RESULT,
    PICK_RESULT,
    TRACK_FINISHED,
    TRACK_FRAME,
    SamJobRunner,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


def _ordinal(number):
    """English ordinal for a positive integer (1st, 2nd, 3rd, 11th, ...)."""
    if 11 <= number % 100 <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")

    return f"{number}{suffix}"


def drift_start_text(checked, total, interval):
    """Status-bar text shown before the first drift-check frame finishes."""
    step = max(interval, 1)

    if step == 1 or checked == total:
        noun = "frame" if checked == 1 else "frames"

        return f"Drift check starting ({checked} {noun})…"

    return (
        f"Drift check starting ({checked} of {total} frames, every {_ordinal(step)})…"
    )


class AiRoiController(HasTraits):
    """Glue between the viewer model (image + preferences), the analysis
    model (AI toolbar/candidate state), and the SAM job runner."""

    viewer_model = Instance(ImageViewerModel)
    analysis_model = Instance(RoiAnalysisModel)
    runner = Instance(SamJobRunner, ())

    #: Runs Trace rims; only one of it and the SAM track runs at a time.
    rim_runner = Instance(RimJobRunner, ())

    #: The active refiner, rebuilt whenever the preferred model changes.
    refiner = Either(None, Instance(SamRefiner))

    #: The preference's model name as of the last successful switch, for
    #: reverting a change to an uncached model that could not download.
    _last_ai_model = Str()

    #: Guards the preference observer against reacting to its own revert.
    _reverting_model = Bool(False)

    #: Capture time of the frame the last Detect-all pass ran on — the
    #: anchor accepted candidates (and immediate pick accepts) attach to.
    _detect_anchor = Float(0.0)

    #: Clipped seeds skipped during the current drift check (kept prior
    #: geometry), reported separately from size rejects.
    _track_clipped = Int(0)

    #: Normalization percentiles the active refiner's cached embeddings
    #: were built with; a change clears or rebuilds before the next run.
    _refiner_norm_bounds = Either(None, Tuple(Float, Float))

    #: Settings the most recent pick, detect-all, track or rim-trace run
    #: was started with: ``{"kind", "started_at", "settings"}``, None
    #: before any run. Read-only for callers; set on the GUI thread only.
    last_run_settings = Either(None, Dict(Str, Any))

    @property
    def session(self):
        return self.analysis_model.session

    # ------------------------------------------------------------------ #
    # Setup                                                                #
    # ------------------------------------------------------------------ #
    @observe("viewer_model, analysis_model")
    def _on_models_ready(self, event):
        """Both models are constructor arguments, and traits assigns
        them one at a time — so this watches both and acts when the
        second arrives, whichever order the caller passed them in."""
        if self.viewer_model is None or self.analysis_model is None:
            return

        preferences = self.viewer_model.preferences
        model = self.analysis_model
        model.ai_available = sam_available()
        self._last_ai_model = preferences.ai_model
        set_gpu_encoder_enabled(preferences.ai_use_gpu)
        self._apply_analysis_defaults(model, preferences)

    @staticmethod
    def _apply_analysis_defaults(model, preferences):
        """Seed the session-only AI and rim panel traits from preferences."""
        model.ai_significance = preferences.ai_significance
        min_size = min(preferences.ai_min_size, preferences.ai_max_size)
        max_size = max(preferences.ai_min_size, preferences.ai_max_size)

        # Assign the bound that moves away from the other first so the
        # size-window coupling observers never clamp either end.
        if max_size >= model.ai_min_size:
            model.ai_max_size = max_size
            model.ai_min_size = min_size
        else:
            model.ai_min_size = min_size
            model.ai_max_size = max_size

        model.ai_drift_interval = preferences.ai_drift_interval
        model.rim_width_px = preferences.rim_width_px
        model.rim_search_px = preferences.rim_search_px

    def _snapshot_settings(self):
        """Plain immutable settings snapshot taken on the GUI thread."""
        return analysis_settings_from(self.viewer_model.preferences)

    def _record_run_settings(self, kind, settings):
        """Publish the snapshot a run was handed as ``last_run_settings``."""
        self.last_run_settings = {
            "kind": kind,
            "started_at": time.time(),
            "settings": dict(settings._asdict()),
        }

    # ------------------------------------------------------------------ #
    # Model gate + refiner lifecycle                                       #
    # ------------------------------------------------------------------ #
    def _ensure_model_ready(self):
        """Whether the preferred SAM model is available for use, prompting
        a download (blocking, cancellable dialog) if it is not yet cached.
        False aborts the calling launcher with a progress-text message."""
        if not sam_available():
            self.analysis_model.progress_text = "AI model not available"

            return False

        name = self.viewer_model.preferences.ai_model

        if model_is_cached(name) or download_ai_model(name):
            return True

        self.analysis_model.progress_text = "AI model not available"

        return False

    def _refiner_for_current_model(self, settings=None):
        settings = settings or self._snapshot_settings()
        name = self.viewer_model.preferences.ai_model
        norm_bounds = (
            settings.ai_normalize_low_percentile,
            settings.ai_normalize_high_percentile,
        )

        if (
            self.refiner is None
            or self.refiner.model_name != name
            or self.refiner.work_width != settings.ai_encode_work_width_px
            or self.refiner.work_cache_size != settings.ai_cache_size
        ):
            self.refiner = SamRefiner(
                model_name=name,
                work_width=settings.ai_encode_work_width_px,
                work_cache_size=settings.ai_cache_size,
            )
            self._refiner_norm_bounds = norm_bounds
        elif (
            self._refiner_norm_bounds is not None
            and self._refiner_norm_bounds != norm_bounds
        ):
            # Contrast stretch feeds the encoder: drop stale embeddings
            # when percentiles change, without mutating an active refiner.
            if self.runner.active:
                self.refiner = SamRefiner(
                    model_name=name,
                    work_width=settings.ai_encode_work_width_px,
                    work_cache_size=settings.ai_cache_size,
                )
            else:
                self.refiner.clear_cache()

            self._refiner_norm_bounds = norm_bounds
        elif self._refiner_norm_bounds is None:
            self._refiner_norm_bounds = norm_bounds

        return self.refiner

    @observe("viewer_model:preferences:ai_model")
    def _on_preferred_model_changed(self, event):
        if self._reverting_model:
            return
        new = event.new
        if not sam_available():
            # No download is possible without the stack, but the AI tools
            # are disabled in the UI in that case anyway — just track it.
            self._last_ai_model = new
            return
        if model_is_cached(new) or download_ai_model(new):
            self._last_ai_model = new
            self.refiner = None  # rebuilt on next use
            return
        self._reverting_model = True
        self.viewer_model.preferences.ai_model = self._last_ai_model or DEFAULT_AI_MODEL
        self._reverting_model = False

    @observe("viewer_model:preferences:ai_use_gpu")
    def _on_use_gpu_changed(self, event):
        set_gpu_encoder_enabled(event.new)
        # Encoder sessions pick their provider when built: drop the
        # refiner so the next use rebuilds with the new setting.
        self.refiner = None
        if event.new and sam_available() and not gpu_encoder_available():
            information(
                message="GPU encoding is not available: the installed "
                "onnxruntime has no DirectML provider (the "
                "CPU-only build is present), so the encoder "
                "keeps running on the CPU.\n\n"
                "On Windows, Help > Install AI ROI Support installs "
                "the DirectML build: re-run it and restart MicroDrop."
            )

    # ------------------------------------------------------------------ #
    # Interaction mode (pick tool)                                         #
    # ------------------------------------------------------------------ #
    def _rest_mode(self):
        return "edit" if self.analysis_model.edit_mode else "pan"

    @observe("analysis_model:ai_pick_button")
    def _toggle_ai_pick(self, event):
        """Arm the pick tool, or put it away if it is already armed —
        the same idiom RoiAnalysisController._arm uses for the draw
        tools, replicated locally to keep the controllers decoupled."""
        model = self.analysis_model
        model.interaction_mode = (
            self._rest_mode() if model.interaction_mode == "ai_pick" else "ai_pick"
        )

    @observe("analysis_model:session")
    def _on_session_changed(self, event):
        """An experiment switch swapped the session: abort in-flight work
        and drop cached embeddings so stale results never land here."""
        if event.old is not None:
            self._cancel_all(discard=True, clear_cache=True)

        self._apply_analysis_defaults(
            self.analysis_model, self.viewer_model.preferences
        )

    @observe("analysis_model:session:rois.items")
    def _on_rois_changed(self, event):
        """Clearing all ROIs while a tracker runs stops the tracker."""
        if self.analysis_model.ai_track_running and not self.session.positive_rois:
            self._cancel_all(discard=True)

    def shutdown(self):
        """Stop all background AI/rim work and release cached embeddings."""
        self._cancel_all(discard=True, clear_cache=True)

    def _cancel_all(self, discard=True, clear_cache=False):
        self.runner.cancel(discard=discard)
        self.rim_runner.cancel(discard=discard)

        if self.analysis_model is not None:
            self.analysis_model.trait_set(
                ai_track_running=False,
                ai_pick_running=False,
                ai_detect_running=False,
            )

            if discard:
                self.analysis_model.ai_candidates = []

        if clear_cache and self.refiner is not None:
            if self.runner.active:
                self.refiner = None
            else:
                self.refiner.clear_cache()

    # ------------------------------------------------------------------ #
    # Launchers                                                            #
    # ------------------------------------------------------------------ #
    @contextmanager
    def _launching(self, running_trait):
        """Wrap the runner call that starts ``running_trait``'s job, and the
        status text that follows it. The launch supersedes a running pick
        or Detect all, so their flags clear first; ``running_trait`` itself
        never reads False on a relaunch. A launch that raises leaves no
        flag and no status text claiming a job."""
        model = self.analysis_model
        superseded = {"ai_pick_running", "ai_detect_running"} - {running_trait}
        model.trait_set(**dict.fromkeys(superseded, False))

        try:
            yield
        except Exception:
            model.trait_set(**{running_trait: False, "progress_text": ""})
            raise

        model.trait_set(**{running_trait: True})

    @observe("analysis_model:canvas_ai_pick")
    def _on_canvas_ai_pick(self, event):
        if not self._ensure_model_ready():
            # Download was cancelled/failed: disarm the pick tool so the
            # next canvas click doesn't re-open the modal download dialog.
            if self.analysis_model.interaction_mode == "ai_pick":
                self.analysis_model.interaction_mode = self._rest_mode()
            return
        current = self.viewer_model.current_path
        if not current or self.viewer_model.array is None:
            return
        self._stop_running_tracker(discard=True)
        x, y = event.new
        settings = self._snapshot_settings()
        refiner = self._refiner_for_current_model(settings)
        perspective = self.session.perspective.effective_matrix()
        self._record_run_settings("pick", settings)
        frame = warp_frame(self.viewer_model.array, perspective)
        cache_id = embedding_id(current, perspective)

        with self._launching("ai_pick_running"):
            self.runner.pick(
                refiner, str(current), frame, x, y, cache_id=cache_id, settings=settings
            )
            self.analysis_model.progress_text = "Segmenting…"

    @observe("analysis_model:ai_detect_button")
    def _on_detect(self, event):
        if not proceed_despite_protocol(self.analysis_model):
            return

        if not self._ensure_model_ready():
            return

        current = self.viewer_model.current_path

        if not current or self.viewer_model.array is None:
            self.analysis_model.progress_text = "No image loaded"
            return

        self._stop_running_tracker(discard=True)
        self.analysis_model.ai_candidates = []
        settings = self._snapshot_settings()
        refiner = self._refiner_for_current_model(settings)
        perspective = self.session.perspective.effective_matrix()
        self._record_run_settings("detect_all", settings)
        frame = warp_frame(self.viewer_model.array, perspective)
        cache_id = embedding_id(current, perspective)

        with self._launching("ai_detect_running"):
            self.runner.detect_all(
                refiner,
                str(current),
                frame,
                capture_timestamp(current),
                cache_id=cache_id,
                settings=settings,
            )
            self.analysis_model.progress_text = "AI detecting…"

    @observe("analysis_model:ai_track_button")
    def _on_track(self, event):
        if self._stop_running_tracker():
            return

        if not proceed_despite_protocol(self.analysis_model):
            return

        if not self._ensure_model_ready():
            return

        frames = self._later_frames()

        if not frames:
            return

        # Negative masks stay where they were drawn: only the measured
        # ROIs follow the droplets. Each starts from its shape on the
        # shown image — a single-image correction there included — and
        # restarts from any the user made further on (drift_steps).
        rois = self.session.positive_rois
        start_time = capture_timestamp(self.viewer_model.current_path)
        start_shapes = {
            roi.roi_id: (roi.kind, roi.effective_geometry(start_time)) for roi in rois
        }
        start_geometries = {
            roi_id: centre_of(kind, geometry)
            for roi_id, (kind, geometry) in start_shapes.items()
        }

        if not start_geometries:
            self.analysis_model.progress_text = "No ROIs to track"
            return

        settings = self._snapshot_settings()
        refiner = self._refiner_for_current_model(settings)
        self._record_run_settings("track", settings)
        interval = self.analysis_model.ai_drift_interval
        steps = drift_steps(frames, rois, interval)

        with self._launching("ai_track_running"):
            self.runner.track(
                refiner,
                steps,
                start_geometries,
                self.analysis_model.ai_min_size,
                self.analysis_model.ai_max_size,
                self.session.perspective.effective_matrix(),
                start_shapes=start_shapes,
                settings=settings,
            )
            # The first frame's encode takes seconds, and until it finishes
            # no TRACK_FRAME arrives to say anything.
            self._start_track_progress(
                drift_start_text(len(steps), len(frames), interval)
            )

    @observe("analysis_model:trace_rims_button")
    def _on_trace_rims(self, event):
        """Follow every measured ROI's droplet by its bright rim through
        the later frames. No AI model is involved, so nothing is gated on
        one; frames, starts and restarts are as Track's, but every frame
        is traced (the rim may only move a few px from one to the next)."""
        if self._stop_running_tracker():
            return

        if not proceed_despite_protocol(self.analysis_model):
            return

        frames = self._later_frames()

        if not frames:
            return

        model = self.analysis_model
        current = self.viewer_model.current_path
        rois = self.session.positive_rois
        start_time = capture_timestamp(current)
        start_shapes = {
            roi.roi_id: (roi.kind, roi.effective_geometry(start_time)) for roi in rois
        }

        if not start_shapes:
            model.progress_text = "No ROIs to track"
            return

        settings = self._snapshot_settings()
        self._record_run_settings("rim", settings)
        self.rim_runner.track(
            rim_steps(frames, rois),
            start_shapes,
            model.ai_min_size,
            model.ai_max_size,
            self.session.perspective.effective_matrix(),
            model.rim_width_px,
            model.rim_search_px,
            start_frame=(str(current), start_time),
            settings=settings,
        )
        self._start_track_progress(f"Rim trace starting ({len(frames)} frames)…")
        model.ai_track_running = True

    def _stop_running_tracker(self, discard=False):
        """Stop whichever tracker runs, Track's or Trace rims': either
        button stops it, so the two never run at once. Whether one ran."""
        running = [
            runner for runner in (self.runner, self.rim_runner) if runner.track_running
        ]

        for runner in running:
            runner.cancel(discard=discard)

        if discard and running and self.analysis_model is not None:
            self.analysis_model.ai_track_running = False

        return bool(running)

    def stop_drift_tracking(self):
        """Stop drift tracking, Track's or Trace rims', without pressing
        either toggle; frames it finishes later are discarded. Whether one
        was running."""
        if not self._stop_running_tracker(discard=True):
            return False

        self.analysis_model.progress_text = "Tracking stopped"

        return True

    def cancel_ai_pick(self):
        """Cancel a running AI pick, leaving a running Detect all alone;
        its late result is discarded. Whether one was running."""
        return self._cancel_sam_job("ai_pick_running", "AI pick stopped")

    def cancel_detect_all(self):
        """Cancel a running Detect all, leaving a running AI pick alone;
        its late candidates are discarded. Whether one was running."""
        return self._cancel_sam_job("ai_detect_running", "AI detect stopped")

    def _cancel_sam_job(self, running_trait, stopped_text):
        """Cancel the SAM runner's job when ``running_trait`` says it is
        the one running, swapping its queue so late results never drain."""
        model = self.analysis_model

        if model is None or not getattr(model, running_trait):
            return False

        self.runner.cancel(discard=True)
        model.trait_set(**{running_trait: False, "progress_text": stopped_text})

        return True

    def _later_frames(self):
        """[(path, capture_time), ...] of the frames after the shown one
        that the analysis does not exclude; [] with the reason on the
        progress readout when there are none."""
        current = self.viewer_model.current_path
        paths = self.viewer_model.paths
        strings = [str(path) for path in paths]
        later = []

        if current in strings:
            later = [
                path
                for path in paths[strings.index(current) + 1 :]
                if not self.session.is_excluded(path)
            ]

        if not later:
            self.analysis_model.progress_text = "No later frames to track"

        return [(str(path), capture_timestamp(path)) for path in later]

    def _start_track_progress(self, text):
        """Zero the tracking progress counts and show ``text`` while the
        first frame is worked on; the launcher sets ai_track_running once
        its job is launched."""
        model = self.analysis_model
        model.ai_track_done = 0
        model.ai_track_total = 0
        model.ai_track_rejected = 0
        self._track_clipped = 0
        model.progress_text = text

    # ------------------------------------------------------------------ #
    # Candidate review                                                     #
    # ------------------------------------------------------------------ #
    @observe("analysis_model:canvas_candidate_clicked")
    def _on_candidate_clicked(self, event):
        index = event.new
        candidates = self.analysis_model.ai_candidates
        if 0 <= index < len(candidates):
            candidates[index].discarded = not candidates[index].discarded

    @observe("analysis_model:ai_accept_button")
    def _on_accept(self, event):
        model = self.analysis_model
        pairs = [
            candidate.geometry_for(model.ai_output_kind)
            for candidate in model.ai_candidates
            if not candidate.discarded
            and candidate.passes(
                model.ai_significance, model.ai_min_size, model.ai_max_size
            )
        ]
        if pairs:
            model.ai_rois_accepted = (pairs, self._detect_anchor)
        model.ai_candidates = []

    @observe("analysis_model:ai_clear_button")
    def _on_clear(self, event):
        self.analysis_model.ai_candidates = []

    @observe(
        "analysis_model:ai_candidates.items, analysis_model:ai_candidates, "
        "analysis_model:ai_significance, analysis_model:ai_min_size, "
        "analysis_model:ai_max_size, "
        "analysis_model:ai_candidates:items:discarded"
    )
    def _update_accept_count(self, event):
        model = self.analysis_model
        model.ai_accept_count = len(
            [
                candidate
                for candidate in model.ai_candidates
                if not candidate.discarded
                and candidate.passes(
                    model.ai_significance, model.ai_min_size, model.ai_max_size
                )
            ]
        )

    # ------------------------------------------------------------------ #
    # Draining the job runner                                              #
    # ------------------------------------------------------------------ #
    def drain_results(self):
        """Called by the dock pane's drain QTimer (GUI thread): move
        finished job results from both runners' queues into the model.
        At most AI_DRAIN_MAX_FRAMES_PER_TICK tracked frames (and at most
        AI_DRAIN_TIME_BUDGET_S after the first frame) are absorbed per
        tick so the GUI stays responsive with 10-20+ ROIs, and
        detect-progress ticks coalesce to the latest one."""
        if self.analysis_model is None:
            return

        frames_absorbed = 0
        started = time.monotonic()

        for runner in (self.runner, self.rim_runner):
            from_rim = runner is self.rim_runner
            latest_detect_progress = None

            while True:
                if frames_absorbed >= AI_DRAIN_MAX_FRAMES_PER_TICK or (
                    frames_absorbed > 0
                    and time.monotonic() - started >= AI_DRAIN_TIME_BUDGET_S
                ):
                    break

                try:
                    kind, payload = runner.results.get_nowait()
                except queue.Empty:
                    break

                if kind == DETECT_PROGRESS:
                    latest_detect_progress = payload
                    continue

                if latest_detect_progress is not None:
                    self._safe_handle(DETECT_PROGRESS, latest_detect_progress, from_rim)
                    latest_detect_progress = None

                self._safe_handle(kind, payload, from_rim)

                if kind == TRACK_FRAME:
                    frames_absorbed += 1

            if latest_detect_progress is not None:
                self._safe_handle(DETECT_PROGRESS, latest_detect_progress, from_rim)

    def _safe_handle(self, kind, payload, from_rim_tracer):
        try:
            self._handle_result(kind, payload, from_rim_tracer)
        except Exception as error:
            logger.warning(f"AI result handling failed ({kind}): {error}")

    def _handle_result(self, kind, payload, from_rim_tracer=False):
        model = self.analysis_model
        results = self.runner.results
        running_trait = {
            PICK_RESULT: "ai_pick_running",
            DETECT_RESULT: "ai_detect_running",
        }.get(kind)

        if kind == AI_FAILED and not from_rim_tracer:
            running_trait = {
                "pick": "ai_pick_running",
                "detect": "ai_detect_running",
            }.get(payload.get("stage"))

        if kind == TRACK_FINISHED:
            runner = self.rim_runner if from_rim_tracer else self.runner
            runner.finish_track()

        try:
            self._apply_result(kind, payload, from_rim_tracer)
        finally:
            # Synchronous result observers can launch another job.
            if running_trait and self.runner.results is results:
                setattr(model, running_trait, False)

            if kind == TRACK_FINISHED and not (
                self.runner.track_running or self.rim_runner.track_running
            ):
                model.ai_track_running = False

    def _apply_result(self, kind, payload, from_rim_tracer):
        model = self.analysis_model

        if kind == PICK_RESULT:
            candidate = payload["candidate"]

            if candidate is None:
                model.progress_text = "No droplet found there"
                return

            # Anchor to the launch-time frame (payload["image_id"]), not
            # viewer_model.current_path: the frame can have changed during
            # the encode (slideshow advance or user navigation) by the
            # time this result drains.
            image_id = payload["image_id"]
            anchor = capture_timestamp(image_id) if image_id else 0.0
            model.ai_rois_accepted = (
                [candidate.geometry_for(model.ai_output_kind)],
                anchor,
            )
            model.progress_text = "AI ROI added"
        elif kind == DETECT_PROGRESS:
            model.progress_text = f"AI detect {payload['done']}/{payload['total']}"
        elif kind == DETECT_RESULT:
            self._detect_anchor = payload["capture_time"]
            model.ai_candidates = payload["candidates"]
            model.progress_text = (
                f"{len(payload['candidates'])} candidates — filter, then Accept"
            )
        elif kind == TRACK_FRAME:
            model.ai_track_done = payload["done"]
            model.ai_track_total = payload["total"]
            model.ai_track_rejected += len(payload["rejected"])
            self._track_clipped += len(payload.get("clipped", ()))
            rejected = model.ai_track_rejected
            clipped = self._track_clipped
            details = []

            if rejected:
                details.append(f"{rejected} rejected by size")

            if clipped:
                details.append(f"{clipped} skipped (clipped)")

            detail_text = f", {', '.join(details)}" if details else ""
            label = "Rim trace" if from_rim_tracer else "Drift check"
            model.progress_text = (
                f"{label} {payload['done']}/{payload['total']} frames{detail_text}"
            )

            # Written in each ROI's own kind (roi_controller), not the
            # Output Shape new ROIs take.
            for roi_id, candidate in payload["candidates"].items():
                if candidate is not None:
                    model.ai_roi_tracked = (roi_id, payload["capture_time"], candidate)
        elif kind == TRACK_FINISHED:
            # frames_done counts segmented frames actually processed (every
            # interval-th frame, plus the last); total counts every later
            # frame including the skipped ones the segmenter never touches
            # -- the two aren't the same unit, so "m/n" always read like an
            # early stop when interval > 1. Report only the honest count.
            rejected = model.ai_track_rejected
            clipped = self._track_clipped
            noun = "traces" if from_rim_tracer else "detections"
            details = []

            if rejected:
                details.append(f"{rejected} {noun} rejected by size")

            if clipped:
                details.append(f"{clipped} clipped seeds skipped")

            detail_text = f", {', '.join(details)}" if details else ""
            summary = (
                f"Rim tracing done ({payload['frames_done']} frames traced)"
                if from_rim_tracer
                else f"Drift tracking done ({payload['frames_done']} frames checked)"
            )
            model.progress_text = f"{summary}{detail_text}"
        elif kind == AI_FAILED:
            # Already logged (with more detail) by the runner itself.
            model.progress_text = (
                f"Rim trace failed: {payload['error']}"
                if from_rim_tracer
                else f"AI {payload['stage']} failed: {payload['error']}"
            )

            if model.interaction_mode == "ai_pick":
                # Disarm the pick tool: a failed pick left it armed, so the
                # next canvas click would just relaunch into the same
                # failure instead of doing nothing.
                model.interaction_mode = self._rest_mode()
