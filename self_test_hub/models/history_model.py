# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Manage the hub's run capture, history rows and selection."""

# Standard library imports.
from datetime import datetime
from pathlib import Path

# Enthought library imports.
from traits.api import (
    Bool,
    Button,
    Dict,
    HasTraits,
    Instance,
    List,
    Property,
    Str,
)
from traits.etsconfig.api import ETSConfig

# Local imports.
from ..consts import HISTORY_DIRECTORY, HISTORY_FILENAME, HISTORY_SCHEMA_VERSION
from .run_history import (
    StoredRun,
    is_run_folder,
    load_run,
    local_now,
    rewrite_run,
    run_date,
    save_run,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class HistoryRow(HasTraits):
    """A saved run as the History table shows it."""

    #: The run's own folder.
    folder = Instance(Path)

    started = Instance(datetime)
    date = Str()
    outcome = Str()
    tests = Str()
    duration = Str()
    device = Str()
    tooltip = Str()

    @classmethod
    def from_run(cls, folder, run):
        reported = run.test_outcomes()
        outcomes = list(reported.values())
        titles = {message.name: message.title for message in run.results}
        verdicts = outcomes.count("Passed") + outcomes.count("Failed")
        counts = []

        if verdicts:
            counts.append(f"{outcomes.count('Passed')} of {verdicts} passed")

        elif "Done" in outcomes:
            counts.append(f"{outcomes.count('Done')} done")

        for outcome in ("Error", "Stopped", "No data"):
            if outcome in outcomes:
                counts.append(f"{outcomes.count(outcome)} {outcome.lower()}")

        details = [
            f"{titles.get(name, name)}: {word}" for name, word in reported.items()
        ]

        if run.device:
            details.insert(0, f"Board ID: {run.device}")

        if run.partial:
            details.insert(0, "Partial run")

        tooltip = "\n".join(details)
        duration = run.finished.timestamp() - run.started.timestamp()

        return cls(
            folder=folder,
            started=run.started,
            date=run_date(run),
            outcome=run.outcome,
            tests=", ".join(counts),
            duration=f"{max(0, duration):.1f} s" if not run.partial else "",
            device=run.short_device,
            tooltip=tooltip,
        )


class SelfTestHistory(HasTraits):
    """The saved runs of one device, and the capture of the current run."""

    #: Optional root override, including the device directory.
    root_override = Instance(Path)

    #: The device's folder under the Self-Tests folder.
    device_folder = Str()

    #: The saved runs, newest first.
    rows = List(Instance(HistoryRow))

    #: The runs to show, compare or delete.
    selected = List(Instance(HistoryRow))
    has_selection = Property(Bool, observe="selected.items")
    #: Exactly one run can be exported at a time.
    has_single_selection = Property(Bool, observe="selected.items")
    delete_button = Button()
    #: Create and open the selected run's report.
    report_button = Button()
    open_button = Button()

    #: Cache only table metadata so rescans avoid parsing unchanged results.
    _cached_rows = Dict()

    #: The captured run. Kept after its save, as its finished message may
    #: still follow a preflight reply that declared it lost.
    _started = Instance(datetime)
    _request = Dict()
    _partial = Bool()
    _messages = List(Dict)

    #: Where the captured run was saved; None until then.
    _saved_folder = Instance(Path)

    def _get_has_selection(self):
        return bool(self.selected)

    def _get_has_single_selection(self):
        return len(self.selected) == 1

    def root(self):
        if self.root_override is not None:
            return self.root_override

        return Path(ETSConfig.user_data) / HISTORY_DIRECTORY / self.device_folder

    def refresh(self, select=None):
        """Scan for manual additions or removals and retain the selection."""
        prior = {row.folder for row in self.selected} if select is None else {select}
        cache = {}

        try:
            root = self.root()
            folders = list(root.iterdir())

        except FileNotFoundError:
            folders = []

        except OSError as exc:
            logger.warning(f"Could not list self-test history: {exc}")
            folders = []

        for folder in folders:
            cache[folder] = self._read_row(folder)

        self._cached_rows = cache
        rows = sorted(
            (row for _, row in cache.values() if row is not None),
            key=lambda row: (row.started, row.folder.name),
            reverse=True,
        )

        if rows != self.rows:
            self.rows = rows

        self.selected = [row for row in rows if row.folder in prior]

    def _read_row(self, folder):
        signature = None

        try:
            if not folder.is_dir():
                return None, None

            stat = (folder / HISTORY_FILENAME).stat()
            signature = (stat.st_mtime_ns, stat.st_size, stat.st_ino)
            cached = self._cached_rows.get(folder)

            if cached is not None and cached[0] == signature:
                return cached

            return signature, HistoryRow.from_run(folder, load_run(folder))

        except (OSError, ValueError, RuntimeError) as exc:
            if (
                folder not in self._cached_rows
                or self._cached_rows[folder][0] != signature
            ):
                logger.warning(f"Skipping self-test folder {folder}: {exc}")

            return signature, None

    def begin(self, request=None):
        self.selected = []
        self._started = local_now()
        self._request = request or {}
        self._partial = request is None
        self._messages = []
        self._saved_folder = None

    def add_result(self, message):
        if self._started is not None:
            self._messages.append(message.model_dump())

    def complete(self, finished, summary, outputs):
        """Save the captured run, or correct its earlier save."""
        started = self._started

        if started is None or not self._messages or finished.refused_reason:
            return

        try:
            identify = getattr(outputs.provider, "history_device_id", None)
            run = StoredRun(
                schema_version=HISTORY_SCHEMA_VERSION,
                run_id=finished.run_id,
                started=started,
                finished=local_now(),
                requested_tests=self._request.get("tests", []),
                run_all=self._request.get("run_all", False),
                test_kwargs=self._request.get("test_kwargs", {}),
                cancelled=finished.cancelled,
                error=finished.error,
                restore_note=finished.restore_note,
                summary=summary,
                partial=self._partial,
                results=self._messages,
                device=identify(outputs.results) if identify is not None else "",
                verdicts=finished.verdicts,
                errored=getattr(finished, "errored", []),
                device_state=outputs.archive_state(),
            )
            folder = save_run(self.root(), run, self._saved_folder)

        except Exception as exc:
            logger.error(f"Could not save self-test run {finished.run_id}: {exc}")
            outputs.report_status = f"History save FAILED: {exc}"

            return

        self._saved_folder = folder
        self.refresh(select=folder)

    def amend(self, outputs):
        """Update the captured run's device state in its existing archive."""
        folder = self._saved_folder

        if folder is None:
            return

        try:
            root = self.root()

            if not is_run_folder(root, folder):
                return

            run = load_run(folder)
            run.device_state = outputs.archive_state()
            rewrite_run(root, folder, run)

        except Exception as exc:
            logger.error(f"Could not update self-test run in {folder}: {exc}")
            outputs.report_status = f"History save FAILED: {exc}"
