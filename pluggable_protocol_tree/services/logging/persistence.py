# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Write the collected rows to the legacy artifact set: a columnar
data_<t>.json and a data_<t>.csv under experiment_dir/data/."""

# Standard library imports.
import json
from pathlib import Path
from typing import Dict, List, Tuple

# Third-party imports.
import pandas as pd

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

_ROLLOVER = 2**32  # instrument_time_us is a uint32 microsecond counter


def reserve_stem(directory, stem, suffixes):
    """``stem``, or ``stem_2``, ``stem_3``... when a file in ``directory``
    already has that name with one of ``suffixes``: no run's file is ever
    overwritten. The name is taken by creating its first file, empty, so two
    runs written at once cannot get the same one."""
    candidate = stem
    number = 2

    while True:
        paths = [directory / f"{candidate}{suffix}" for suffix in suffixes]

        if not any(path.exists() for path in paths):
            try:
                paths[0].touch(exist_ok=False)

                return candidate

            # Another run took the name since the check.
            except FileExistsError:
                pass

        candidate = f"{stem}_{number}"
        number += 1


class LoggingPersistence:
    @staticmethod
    def to_columnar(entries: List[dict], columns: List[str]) -> Dict:
        """Transpose a list of row dicts into a {columns, data} columnar dict
        (missing keys -> None)."""
        data = []
        for col in columns:
            data.append([e.get(col) for e in entries])
        return {"columns": columns, "data": data}

    @staticmethod
    def _correct_rollover(values: List[int]) -> List[int]:
        """Make a wrapping uint32 microsecond series monotonic by adding
        2**32 each time the raw value decreases."""
        out = []
        offset = 0
        prev = None
        for v in values:
            if v is None:
                out.append(None)
                continue  # keep `prev` as the last real value
            if prev is not None and v < prev:
                offset += _ROLLOVER
            out.append(v + offset)
            prev = v
        return out

    @staticmethod
    def write_data_files(
        experiment_dir, start_time: str, entries: List[dict], columns: List[str]
    ) -> Tuple[Path, Path]:
        """Write data_<start_time>.json + .csv under experiment_dir/data/,
        numbered when another run started in the same second. Returns
        (json_path, csv_path)."""
        data_dir = Path(experiment_dir) / "data"
        data_dir.mkdir(parents=True, exist_ok=True)

        safe_time = "".join(
            c if c not in ':*?"<>|/\\' else "-" for c in str(start_time)
        )

        columnar = LoggingPersistence.to_columnar(entries, columns)
        # Rollover-correct the instrument time column in place.
        if "instrument_time_us" in columns:
            i = columns.index("instrument_time_us")
            columnar["data"][i] = LoggingPersistence._correct_rollover(
                columnar["data"][i]
            )

        payload = json.dumps(columnar)

        stem = reserve_stem(data_dir, f"data_{safe_time}", (".json", ".csv"))
        json_path = data_dir / f"{stem}.json"
        json_path.write_text(payload)

        # CSV via a DataFrame built from the columnar form.
        frame = {col: columnar["data"][idx] for idx, col in enumerate(columns)}
        csv_path = data_dir / f"{stem}.csv"
        pd.DataFrame(frame).to_csv(csv_path, index=False)

        logger.debug(f"wrote protocol data files: {json_path}, {csv_path}")
        return json_path, csv_path
