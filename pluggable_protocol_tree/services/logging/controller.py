# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""GUI-thread controller that turns executor lifecycle signals into a
run's worth of logged artifacts. Owns a LoggingIngestion per run; the
logging listener forwards capacitance/actuation/media to it. The flush is
deferred by a settling delay, during which late messages still reach the
stopped run; each stopped run is its own StoppedRun, so a run started
meanwhile cannot replace or shorten it.

Decoupled: communicates only via the listener (dramatiq) and the shared
Redis app_globals — it never imports another plugin's classes/panes. The
Qt-aware flush scheduler is injected by the view; the service default is
Qt-free."""

# Standard library imports.
import json
import threading
from datetime import datetime, timedelta
from pathlib import Path

# Enthought library imports.
from traits.api import Any, Callable, HasTraits, Instance, Int, List, Str

# Microdrop package imports.
from device_viewer.consts import (
    FILLER_CAPACITANCE_KEY,
    LIQUID_CAPACITANCE_KEY,
    MEDIA_CAPTURES_KEY,
    MediaCaptureMessageModel,
)
from microdrop_application.helpers import get_microdrop_redis_globals_manager
from notifications.consts import (
    LOG_RECORDED_EXTRA,
    SEVERITY_SUCCESS,
    notification_publisher,
)
from pluggable_protocol_tree.consts import (
    DEFAULT_LOGS_SETTLING_SECONDS,
    PKG,
    RUN_REPORT_CARD_TITLE,
    RUN_REPORT_SHOW_LABEL,
    RUN_REPORTS_CATEGORY_ID,
)
from pluggable_protocol_tree.services.logging import listener as _listener
from pluggable_protocol_tree.services.logging.consts import (
    DIELECTRIC_THICKNESS_COLUMN,
    RUN_TIMESTAMP_FMT,
    TIME_FMT,
)
from pluggable_protocol_tree.services.logging.ingestion import LoggingIngestion
from pluggable_protocol_tree.services.logging.persistence import LoggingPersistence
from pluggable_protocol_tree.services.logging.reporting import LoggingReport
from pluggable_protocol_tree.services.logging.stopped_run import StoppedRun

# Microdrop utils imports.
from microdrop_utils.remote_join import is_joined_remote

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

# Redis-backed shared state, bound once at import (the canonical idiom across
# the repo). The proxy connects lazily, so this is import-safe without Redis;
# the media-bucket reset/drain below wrap their access in try/except so the
# feature degrades gracefully when Redis is unreachable (tests/headless).
app_globals = get_microdrop_redis_globals_manager()

#: stop_logging's default: stop whichever run is being logged.
ANY_RUN = object()

#: Longest the app's exit waits for a run another thread is writing.
CLOSE_WRITE_WAIT_S = 30.0


def _default_settling_provider() -> float:
    """Service-layer default settling delay (seconds). The view injects a
    provider reading ProtocolPreferences.logs_settling_time_s in the full
    app; this prefs-free default keeps the service layer decoupled."""
    return DEFAULT_LOGS_SETTLING_SECONDS


def _threading_flush_scheduler(run) -> None:
    """Service-layer default flush scheduler: defer the flush by the settling
    delay on a plain timer — no Qt (the view injects a Qt/progress-aware
    scheduler in the full app)."""
    threading.Timer(run.settling_time_s, run.flush).start()


def run_report_card(report_path):
    """The notification for a run report just written: one card per report
    (its file name tells it apart), quiet, its name linking to its folder
    and Show opening it as the Run Summary Generated dialog's link does."""
    report_path = Path(report_path)
    experiment_name = report_path.parent.parent.name

    return {
        "title": RUN_REPORT_CARD_TITLE,
        "detail": f"{report_path.name}\nExperiment {experiment_name}",
        "severity": SEVERITY_SUCCESS,
        "source": PKG,
        "category_id": RUN_REPORTS_CATEGORY_ID,
        "occurrence": report_path.name,
        "pop_up": False,
        "action": {
            "kind": "open_path",
            "label": RUN_REPORT_SHOW_LABEL,
            "path": str(report_path),
        },
        "links": [{"text": report_path.name, "path": str(report_path)}],
    }


def _format_elapsed(delta: timedelta) -> str:
    """`H:MM:SS` for the metadata table (sub-second jitter is noise here)."""
    total = int(delta.total_seconds())
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}"


def _parse_dict_payload(message):
    """JSON-decode a listener payload, returning the dict or None when the
    payload is malformed or not an object (lenient, legacy parity)."""
    try:
        data = json.loads(message)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


def _capacitance_per_unit_area(liquid, filler):
    """liquid - filler (pF/mm^2), or None when invalid. Mirrors the legacy
    ForceCalculationService.calculate_capacitance_per_unit_area: both
    values must be present, non-negative, and liquid must exceed filler."""
    if liquid is None or filler is None:
        return None
    try:
        liquid = float(liquid)
        filler = float(filler)
    except (ValueError, TypeError):
        return None
    if liquid < 0 or filler < 0 or liquid <= filler:
        return None
    return liquid - filler


def _dielectric_thickness_note(ingestion):
    """Report footnote saying whether the run's thickness column was
    corrected by the filler calibration, and with which value."""
    filler = ingestion.filler_capacitance_per_unit_area

    if filler is None:
        return (
            "No filler calibration was available for this run. Thickness uses "
            "the raw capacitance over area and overestimates when the filler "
            "term is not negligible."
        )

    note = (
        "Thickness uses capacitance over area minus the filler calibration "
        f"({filler:.4g} pF/mm^2)."
    )

    if ingestion.filler_changed_mid_run:
        note += (
            " It changed during the run; this is the latest value, and rows "
            "logged before it may differ."
        )

    return note


class ProtocolLoggingController(HasTraits):
    # Injected collaborators (constructor kwargs). settling_provider returns
    # the settling delay (s); flush_scheduler gets the StoppedRun and calls its
    # flush after that delay; completion_callback is notified with the report
    # path (or None) after a flush.
    settling_provider = Callable
    flush_scheduler = Callable
    completion_callback = Callable  # Optional — None when not provided.
    # Optional — called with (error message, data files saved) when the data
    # files, or a report the user asked for, could not be written, so the
    # failure isn't silent. None = not wired.
    report_failure_callback = Callable
    # Per-run state.
    _ingestion = Instance(LoggingIngestion)
    _device_context = Any
    _step_idx = Int(0)
    _n_steps = Int(0)
    _start_time = Str("")
    _start_dt = Instance(datetime)
    all_report_paths = List()

    #: The stopped run still accepting late messages, if any.
    _settling_run = Instance(StoppedRun)

    #: Stopped runs whose files are not written yet.
    _unwritten_runs = List(Instance(StoppedRun))

    #: threading.RLock, set in traits_init. Guards which run messages belong
    #: to: runs start on the executor thread, stop on the GUI thread and are
    #: written on a third.
    _lock = Any()

    def traits_init(self):
        self._lock = threading.RLock()

    def _settling_provider_default(self):
        return _default_settling_provider

    def _flush_scheduler_default(self):
        return _threading_flush_scheduler

    # --- executor signal wiring ---
    def attach(self, signals) -> None:
        # Only the per-step context comes from the executor signals.
        # start_logging / stop_logging are driven by the pane: a
        # whole-protocol repeat run restarts the executor per repetition
        # (firing protocol_finished each time), so the pane stops logging
        # once at its single terminal point — keeping all repeats in one
        # log instead of stopping after the first.
        signals.observe(self._on_step_started, "step_started")

    def has_data(self) -> bool:
        """True when the active run logged something worth reporting — i.e. at
        least one step started. A run stopped before any step ran (e.g. Stop on
        the loading screen) has nothing meaningful, so the report can be
        skipped. ``_step_idx`` counts step_started signals and survives
        abort/error."""
        return self._ingestion is not None and self._step_idx > 0

    def log_metadata(self, mapping: dict) -> None:
        """Forward extra report metadata to the active run's ingestion.
        No-op when no run is logging (e.g. preview, or after stop)."""
        ing = self._ingestion
        if ing is not None:
            ing.log_metadata(mapping)

    def current_run(self):
        """An opaque token for the run being logged, None between runs. Lets
        the end-of-run dialogs tell whether a newer run took over."""
        return self._ingestion

    # --- lifecycle ---
    def detach_last_run(self):
        """Stop adding messages to the last run, settling or not stopped yet,
        and save it. Called before a new run's start hooks, so nothing of the
        new run lands in the old one."""
        with self._lock:
            superseded = None

            # The last run's end-of-run dialogs are still open.
            if self._ingestion is not None:
                superseded = self._end_run(generate_report=self.has_data())

            self.close_settling_window()

        if superseded is not None:
            logger.info("A new run started before the last one was stopped: saving it")
            threading.Thread(target=superseded.flush).start()

    def start_logging(self, device_context, n_steps: int, preview_mode: bool) -> None:
        self.detach_last_run()

        if preview_mode:
            return

        self._device_context = device_context
        self._ingestion = LoggingIngestion()
        self._ingestion.update_capacitance_per_unit_area(
            getattr(device_context, "capacitance_per_unit_area", None)
        )

        # The "Pick a dielectric..." placeholder has no constant, so a
        # material without one reads as not set rather than as the prompt.
        dielectric_constant = getattr(device_context, "dielectric_constant", None)
        self._ingestion.update_dielectric_constant(dielectric_constant)

        filler = getattr(device_context, "filler_capacitance_per_unit_area", None)
        self._ingestion.update_filler_capacitance_per_unit_area(filler)

        if dielectric_constant is None:
            dielectric_metadata = {
                "Dielectric Material": "not set",
                "Dielectric Constant": "not set",
            }
        else:
            dielectric_metadata = {
                "Dielectric Material": getattr(
                    device_context, "dielectric_material", ""
                ),
                "Dielectric Constant": dielectric_constant,
            }

        self._step_idx = 0
        self._n_steps = int(n_steps)
        self._start_time = datetime.now().strftime(RUN_TIMESTAMP_FMT)
        self._start_dt = datetime.now()
        self._ingestion.log_metadata(
            {
                "Experiment Directory": str(device_context.experiment_directory),
                "Device SVG": str(getattr(device_context, "device_svg_path", "")),
                **dielectric_metadata,
                "Filler Capacitance Over Area (pF/mm^2)": (
                    "not set" if filler is None else filler
                ),
                "Steps": f"0 / {self._n_steps}",
            }
        )
        # Reset the shared media-captures bucket so only THIS run's camera
        # output ends up in this run's report — close_settling_window drains
        # it back, and did so above for a run still settling. The
        # camera capture path (device_viewer's _cache_media_capture actor)
        # publishes DEVICE_VIEWER_MEDIA_CAPTURED live on every capture since
        # #695, and the listener routes it straight to on_media while a run
        # is active. The app_globals[MEDIA_CAPTURES_KEY] bucket is still
        # drained for captures the live topic missed; LoggingIngestion.log_media
        # dedupes by path, so a capture landing both ways is listed once.
        try:
            app_globals[MEDIA_CAPTURES_KEY] = []
        except Exception as e:  # pragma: no cover - defensive
            logger.debug(f"could not reset media_captures bucket: {e}")
        _listener.set_active_logger(self)

    def _on_step_started(self, event) -> None:
        if self._ingestion is None:
            return
        row, _step_index, _step_total = event.new
        self._step_idx += 1
        self._ingestion.set_step(
            step_id=getattr(row, "uuid", ""), step_idx=self._step_idx
        )

    def stop_logging(self, *, run_log=ANY_RUN, generate_report: bool = True) -> None:
        """Stop the run being logged and schedule its files. With ``run_log``,
        a current_run() token (None included), only if it is still that run:
        a newer one, started on the executor thread, is left alone."""
        with self._lock:
            if self._ingestion is None:
                return

            if run_log is not ANY_RUN and run_log is not self._ingestion:
                return

            run = self._end_run(generate_report)

        try:
            run.settling_time_s = float(self.settling_provider())
            self.flush_scheduler(run)

        # Nothing would write the run later.
        except Exception as e:
            logger.error(f"could not delay the run's flush, writing it now: {e}")
            run.flush()

    def _end_run(self, generate_report):
        """Move the current run into a StoppedRun, which still accepts late
        messages until close_settling_window. Call with the lock held."""
        # Overwrite the "Steps" row seeded in start_logging so the metadata
        # reflects what actually ran (start_logging seeded "0 / n_steps").
        # self._step_idx is the count of step_started signals received,
        # which is the true completed-step count and survives abort/error
        # (unlike the pane's _repeats_completed which resets on abort).
        stop_dt = datetime.now()
        meta = {"Steps": f"{self._step_idx} / {self._n_steps}"}

        if self._start_dt is not None:
            elapsed = stop_dt - self._start_dt
            meta["Start Time"] = self._start_dt.strftime(TIME_FMT)
            meta["Stop Time"] = stop_dt.strftime(TIME_FMT)
            meta["Elapsed Time"] = _format_elapsed(elapsed)

        self._ingestion.log_metadata(meta)
        self._ingestion.end_steps()

        run = StoppedRun(
            ingestion=self._ingestion,
            device_context=self._device_context,
            start_time=self._start_time,
            generate_report=generate_report,
        )
        run.flush = lambda: self._flush(run)

        self._unwritten_runs.append(run)
        self._settling_run = run
        self._ingestion = None

        return run

    def close_settling_window(self):
        """Stop adding late messages to the last stopped run, which is still
        written when its delay is over."""
        with self._lock:
            run = self._settling_run

            if run is None:
                return

            self._settling_run = None
            self._drain_media_captures(run.ingestion)
            _listener.clear_active_logger()

    def close(self):
        """Write every run not written yet, one still being logged included,
        for the app's exit: its settling timers never fire. The report dialog
        is skipped, a failure is still reported."""
        self.completion_callback = None

        with self._lock:
            if self._ingestion is not None:
                self._end_run(generate_report=False)

            runs = list(self._unwritten_runs)

        for run in runs:
            run.flush()

            # Another thread may already be writing it.
            if not run.written.wait(CLOSE_WRITE_WAIT_S):
                logger.error(f"run log {run.start_time} was not written in time")

    def _drain_media_captures(self, ing) -> None:
        """Pull every camera capture cached this run out of the shared
        app_globals bucket and into its ingestion. Mirrors legacy
        ``protocol_data_logger.generate_and_save_report`` which sweeps
        the same Redis key with ``force=True`` because captures land
        asynchronously and may arrive after stop_logging."""
        if is_joined_remote():
            logger.debug("Joined remote: the portable logs its media captures")
            return

        try:
            captures = list(app_globals.get(MEDIA_CAPTURES_KEY) or [])
        except Exception as e:  # pragma: no cover - defensive
            logger.debug(f"could not read media_captures bucket: {e}")
            return
        for payload in captures:
            try:
                ing.log_media(MediaCaptureMessageModel.model_validate_json(payload))
            except Exception as e:  # pragma: no cover - defensive
                logger.warning(f"media drain entry failed: {e}")

    def _flush(self, run) -> None:
        """Write ``run``'s files, unless another caller already does."""
        with self._lock:
            if run.claimed:
                return

            run.claimed = True

            if self._settling_run is run:
                self.close_settling_window()

        try:
            self._write_run(run)
        finally:
            with self._lock:
                self._unwritten_runs.remove(run)

            run.written.set()

    def _write_run(self, run) -> None:
        ing = run.ingestion
        experiment_directory = run.device_context.experiment_directory
        data_saved = False
        report_path = None
        report_error = None
        try:
            entries, late_entries, columns, metadata, media = ing.snapshot()
            json_path, csv_path = LoggingPersistence.write_data_files(
                experiment_directory,
                run.start_time,
                entries + late_entries,
                columns,
            )
            data_saved = True

            if run.generate_report:
                # Late rows belong to no step, so the charts, the summary and
                # the heatmap leave them out.
                html = LoggingReport.build_html(
                    entries=entries,
                    columns=columns,
                    metadata=metadata,
                    media=media,
                    device_context=run.device_context,
                    notes=None,
                    data_files=[json_path, csv_path],
                    column_notes={
                        DIELECTRIC_THICKNESS_COLUMN: _dielectric_thickness_note(ing)
                    },
                )
                report_path = LoggingReport.write_report(experiment_directory, html)
                self.all_report_paths.append(report_path)
                logger.info(f"Report written to {report_path}")

        except Exception as e:
            # Listed by the failure dialog when one is shown.
            shown = self.report_failure_callback is not None
            logger.error(
                f"protocol logging flush failed: {e}",
                extra=LOG_RECORDED_EXTRA if shown else None,
            )
            report_path = None
            report_error = str(e)

        # Posted where the report is written, so every report has its card.
        if report_path is not None:
            self._post_report_card(report_path)

        # Notify the GUI (report saved / skipped). Outside the try so a
        # callback error is not misreported as a flush failure.
        if self.completion_callback is not None:
            try:
                self.completion_callback(report_path)
            except Exception as e:
                logger.error(f"logging completion callback failed: {e}")
        # Surface lost data or a missing report instead of leaving the user
        # with the same silence as an intentional skip.
        if report_error is not None and self.report_failure_callback is not None:
            try:
                self.report_failure_callback(report_error, data_saved)
            except Exception as e:
                logger.error(f"logging failure callback failed: {e}")

    @staticmethod
    def _post_report_card(report_path):

        try:
            notification_publisher.publish(run_report_card(report_path))

        # The report is written whatever happens to its card.
        except Exception as e:
            logger.warning(f"run report card not posted: {e}")

    # --- listener forwards (may run on a worker thread) ---
    def _receiving(self):
        """The (ingestion, device context) messages belong to now: the current
        run's, else the settling run's, else (None, None)."""
        with self._lock:
            if self._ingestion is not None:
                return self._ingestion, self._device_context

            if self._settling_run is not None:
                run = self._settling_run

                return run.ingestion, run.device_context

        return None, None

    def on_capacitance(self, message) -> None:
        ing, _device_context = self._receiving()
        if ing is not None:
            ing.log_capacitance(message)

    def on_actuation(self, message) -> None:
        ing, device_context = self._receiving()
        if ing is None:
            return
        data = _parse_dict_payload(message)
        if data is None:
            return
        channels = data.get("channels", []) or []
        areas = getattr(device_context, "channel_areas", {}) or {}
        area = sum(float(areas.get(int(ch), 0.0)) for ch in channels)
        ing.set_actuation(actuated_channels=channels, actuated_area=area)

    def on_media(self, message) -> None:
        ing, _device_context = self._receiving()
        if ing is None:
            return

        if is_joined_remote():
            logger.debug("Joined remote: the portable logs its media captures")
            return

        try:
            ing.log_media(MediaCaptureMessageModel.model_validate_json(message))
        except Exception as e:  # pragma: no cover - defensive
            logger.warning(f"media log failed: {e}")

    def on_calibration(self, message) -> None:
        """CALIBRATION_DATA payload --> capacitance-per-unit-area and the
        filler calibration. Lets the Force column populate and the
        thickness column pick up the filler on a live run (legacy parity);
        ignored until calibration data arrives, and invalid data leaves the
        previous values untouched. A stopped run keeps the calibration its
        steps used, which the report's footnote quotes."""
        ing = self._ingestion
        if ing is None:
            return
        data = _parse_dict_payload(message)
        if data is None:
            return
        cpa = _capacitance_per_unit_area(
            data.get(LIQUID_CAPACITANCE_KEY), data.get(FILLER_CAPACITANCE_KEY)
        )
        if cpa is not None:
            ing.update_capacitance_per_unit_area(cpa)

        try:
            filler = float(data[FILLER_CAPACITANCE_KEY])
        except (KeyError, ValueError, TypeError):
            return

        if filler >= 0:
            ing.update_filler_capacitance_per_unit_area(filler)

    def on_metadata_contribution(self, message) -> None:
        """PROTOCOL_LOGGING_METADATA_CONTRIBUTION payload --> report
        Metadata table. Lets any plugin merge extra key/value rows into
        the report without coupling to the logger."""
        ing, _device_context = self._receiving()
        if ing is None:
            return
        data = _parse_dict_payload(message)
        if data is not None:
            ing.log_metadata(data)

    def on_data_contribution(self, message) -> None:
        """PROTOCOL_LOGGING_DATA_CONTRIBUTION payload --> one data row.
        Numeric columns automatically flow into the report's Data Summary
        / Data Trends sections and the persisted data files; the current
        step context is stamped when the payload omits it."""
        ing, _device_context = self._receiving()
        if ing is None:
            return
        data = _parse_dict_payload(message)
        if data is not None:
            ing.log_contributed_data(data)

    def update_capacitance_per_unit_area(self, value) -> None:
        ing = self._ingestion
        if ing is not None:
            ing.update_capacitance_per_unit_area(value)
