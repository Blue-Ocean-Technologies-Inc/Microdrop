# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Store and summarize self-test runs in independent folders."""

# Standard library imports.
import re
from datetime import datetime
from html import escape
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Literal

# Third-party imports.
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

# Local imports.
from ..consts import (
    HISTORY_DATE_FORMAT,
    HISTORY_DEVICE_ID_LENGTH,
    HISTORY_FILENAME,
    HISTORY_FOLDER_FORMAT,
    HISTORY_SCHEMA_VERSION,
    SelfTestResult,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class StoredRun(BaseModel):
    """Persist the original messages so the provider can shape them again."""

    model_config = ConfigDict(ser_json_inf_nan="constants")

    schema_version: Literal[HISTORY_SCHEMA_VERSION]
    run_id: str = Field(min_length=1)
    started: AwareDatetime
    finished: AwareDatetime
    requested_tests: list[str]
    run_all: bool
    test_kwargs: dict
    cancelled: bool
    error: str
    restore_note: str
    summary: str
    partial: bool
    results: list[SelfTestResult] = Field(min_length=1)
    device: str = ""
    verdicts: dict[str, bool | None] = {}
    errored: list[str] = []
    device_state: dict = {}

    def test_outcomes(self):
        """Summarize tests reported in a result or in the final message."""
        outcomes = {
            name: "No data" if verdict is None else "Passed" if verdict else "Failed"
            for name, verdict in self.verdicts.items()
        }
        outcomes.update(dict.fromkeys(self.errored, "Error"))
        outcomes.update(
            (message.name, outcome_word(message)) for message in self.results
        )

        return outcomes

    @property
    def outcome(self):
        if self.error:
            return "Error"

        if self.cancelled:
            return "Stopped"

        outcomes = self.test_outcomes().values()

        for outcome in ("Error", "Failed", "Passed"):
            if outcome in outcomes:
                return outcome

        return "Done"

    @property
    def short_device(self):
        return self.device[:HISTORY_DEVICE_ID_LENGTH]


def local_now():
    return datetime.now().astimezone()


def save_run(root, run, saved_folder=None):
    """Write the run's JSON with an atomic replace: into ``saved_folder``
    when an earlier save of the run is still there, else a new folder."""
    payload = run.model_dump_json().encode("utf-8")

    if saved_folder is not None and is_run_folder(root, saved_folder):
        _write_json(saved_folder, payload)

        return saved_folder

    root.mkdir(parents=True, exist_ok=True)
    stem = run.started.astimezone().strftime(HISTORY_FOLDER_FORMAT)
    folder = root / stem
    suffix = 1

    while True:
        try:
            folder.mkdir()
            break

        except FileExistsError:
            suffix += 1
            folder = root / f"{stem}-{suffix}"

    try:
        _write_json(folder, payload)

    except OSError:
        try:
            folder.rmdir()

        except OSError as exc:
            logger.warning(f"Could not clean up self-test folder {folder}: {exc}")

        raise

    return folder


def _write_json(folder, payload):
    with NamedTemporaryFile(dir=folder, delete=False) as stream:
        temporary = Path(stream.name)

        try:
            stream.write(payload)

        except OSError:
            stream.close()
            temporary.unlink(missing_ok=True)

            raise

    try:
        temporary.replace(folder / HISTORY_FILENAME)

    except OSError:
        temporary.unlink(missing_ok=True)

        raise


def rewrite_run(root, folder, run):
    """Replace a saved run's JSON only while its folder is still valid."""
    if is_run_folder(root, folder):
        _write_json(folder, run.model_dump_json().encode("utf-8"))


def load_run(folder):
    if not is_run_folder(folder.parent, folder):
        raise ValueError(f"Invalid self-test run folder: {folder}")

    return StoredRun.model_validate_json((folder / HISTORY_FILENAME).read_bytes())


def is_run_folder(root, folder):
    """Reject links and any folder outside the device's history root."""
    return (
        folder.parent == root
        and folder.is_dir()
        and folder.resolve().parent == root.resolve()
        and folder.resolve().name == folder.name
        and not folder.is_symlink()
        and not (folder / HISTORY_FILENAME).is_symlink()
        and (folder / HISTORY_FILENAME).is_file()
    )


def trash_run(root, folder, send_to_trash):
    if not is_run_folder(root, folder):
        raise ValueError(f"Invalid self-test run folder: {folder}")

    send_to_trash(str(folder))


def outcome_word(message):
    """One word for a test; Done says it ran and gives no verdict."""
    if message.cancelled:
        return "Stopped"

    if message.error:
        return "Error"

    if message.verdict is None:
        return "Done"

    return "Passed" if message.verdict else "Failed"


def run_date(run):
    return run.started.astimezone().strftime(HISTORY_DATE_FORMAT)


def comparison_markdown(runs, titles=None):
    """Compare reported tests in chronological run order."""
    runs = sorted(runs, key=lambda run: run.started)
    by_name = [{message.name: message for message in run.results} for run in runs]
    outcomes = [run.test_outcomes() for run in runs]
    tests = dict.fromkeys(
        name
        for run, reported in zip(runs, outcomes, strict=True)
        for name in (*run.requested_tests, *reported)
    )
    labels = dict(titles or {})

    for messages in by_name:
        labels.update((name, message.title) for name, message in messages.items())

    headers = [f"{run_date(run)} · {run.outcome}" for run in runs]

    for index, run in enumerate(runs):
        if run.device:
            headers[index] += f" · {run.short_device}"

        if run.partial:
            headers[index] += " · Partial"

    lines = [
        _markdown_row(["Test", *headers]),
        _markdown_row(["---"] * (len(runs) + 1)),
    ]

    for name in tests:
        cells = [
            _comparison_cell(reported.get(name, "Not run"), messages.get(name))
            for reported, messages in zip(outcomes, by_name, strict=True)
        ]
        lines.append(_markdown_row([labels.get(name, name), *cells]))

    return "\n".join(lines)


def _comparison_cell(outcome, message):
    duration = message.duration if message is not None else None

    # A no-break space keeps the unit on the number's line.
    return f"{outcome} ({duration:.1f}\u00a0s)" if duration is not None else outcome


def _markdown_row(cells):
    escaped = [
        escape(re.sub(r"[ \t\r\n]+", " ", cell))
        .replace("\\", "&#92;")
        .replace("|", "&#124;")
        for cell in cells
    ]

    return f"| {' | '.join(escaped)} |"
