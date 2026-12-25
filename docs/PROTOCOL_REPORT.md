# Protocol Run Report

Every real run of the pluggable protocol tree is logged. When the run ends,
MicroDrop writes the raw data as JSON and CSV and, unless you decline,
renders an HTML **run report** (also called the "run summary"). This
document covers both sides:

- **Users**: what the report is, where it lands, and how to read it.
- **Developers**: how the pipeline is built, which messages feed it, and
  how a plugin adds its own content.

The message-level topic map lives in `MESSAGES.md`, section "Protocol tree
run logging: report data collection + external contributions". This file
links to it rather than repeating it. Where the two disagree, see
[Open questions](#open-questions).

---

## 1. Overview

**What it is.** A self-contained HTML page summarising one protocol run:
run metadata, links to the raw data files, per-column statistics, per-step
bar charts, a device actuation heatmap, and the camera captures taken
during the run.

**When it is generated.** Once per run, at the end of the run, for a run
that is not a preview and that started at least one step:

| Run outcome | Data files (`data/`) | HTML report (`reports/`) |
|---|---|---|
| Preview run | none | none |
| Stopped before any step started (for example Stop on the loading screen) | written, but empty | none |
| Finished | written | written |
| Stopped or errored after at least one step | written | written only if you answer **Yes** to "Generate Run Summary?" |

A whole-protocol repeat run (Repeat > 1) produces **one** report covering
all repetitions, not one per repetition.

**Where it is written.** Under the current *experiment directory*:

```
<Experiments root>/<experiment id>/
├── data/
│   ├── data_<run start>.json      # columnar raw data
│   └── data_<run start>.csv       # same data, one row per sample
├── reports/
│   └── report_<report time>.html  # the run report
├── protocols/
│   └── protocol_<UTC time>.json   # protocol auto-saved at run end
├── captures/                      # camera stills (device viewer)
└── recordings/                    # camera videos (device viewer)
```

- `<Experiments root>` is the `EXPERIMENTS_DIR` application preference.
  Its default is `~/Documents/Sci-Bots/Microdrop/Experiments`
  (`microdrop_application/preferences.py:_EXPERIMENTS_DIR_default`, with
  `ETSConfig.user_data` set in `microdrop_application/application.py`).
- `<experiment id>` is a UTC timestamp `YYYY_MM_DD-HH_MM_SS`
  (`microdrop_utils/datetime_helpers.py:UTC_TIME_FORMAT`). It is taken when
  the app starts (`microdrop_application/consts.py:EXPERIMENT_DIR`) and
  replaced when you start a new experiment
  (`ExperimentManager.initialize_new_experiment`). The active id is shared
  through app_globals key `"experiment_directory"`.
- `<run start>` and `<report time>` use the local-time format
  `YYYYMMDD_HHMMSS` (`services/logging/consts.py:RUN_TIMESTAMP_FMT`). They
  are **different clocks**: the data files are stamped with the run start,
  the report with the moment it was written. Pair them by time order, or by
  the "Data Files" links inside the report.

The experiment directory is captured when the run starts. Starting a new
experiment from the end-of-run prompt does not move this run's report; it
still lands in the old experiment folder.

---

## 2. User guide

### Producing a report

1. Make sure the experiment you want is active. The experiment id is shown
   on the protocol tree's navigation bar; clicking it opens the folder.
   **File > Experiments > New Experiment** starts a fresh folder.
2. Run the protocol normally (not **Preview**). The pre-flight check runs
   first; a blocked run writes nothing.
3. At the end of the run MicroDrop asks the DropBot to switch all
   electrodes off (a request, not a confirmation), then:
   - **Finished**: the protocol's end message shows first, if it has one
     ("Protocol Finished"). Then you are asked "Would you like to start a
     new experiment?". Either answer still produces the report. If a joined
     laptop started another run before you answered **Yes**, the experiment
     is not changed and an "Experiment Not Changed" dialog says so.
   - **Stopped / error**: you are asked "Generate Run Summary?". **No**
     keeps the data files but skips the HTML. If a joined laptop started
     another run before you answered, the HTML is written either way.
4. A "Generating Run Report..." dialog appears. It waits the **Logs
   Accepted Post-Protocol (s)** setting (Protocol Settings tab, default
   3 s, range 0.5 to 15 s) and then builds the page.
5. A "Run Summary Generated" dialog shows a clickable link to the file, and
   a **Report generated** card appears in the Notifications panel. If
   generation fails, a "Run Summary Failed" dialog shows the error. If the
   data files themselves cannot be written, a "Run Data Not Saved" dialog
   says so, whether or not you asked for a report.

When a laptop is joined to a portable DropBot, the portable runs the
protocol, asks the end-of-run questions and keeps the report.

### Finding reports later

- **Browse session reports** quick action (toolbar button, shortcut `R`)
  lists every report generated **since the app started**. It does not scan
  the disk, so older reports are not listed there.
- The **Report generated** card in the Notifications panel: **Show** opens
  the report. The separate **Protocol finished** card, with its chime, means
  the steps are done, not that the report is saved.
- **File > Experiments > Open Experiment Folder**, or click the experiment
  id label, then open `reports/`.
- Reports are plain HTML files. Open them in any browser. Charts load
  plotly.js from a CDN, so the charts need internet access to render.

### Reading the report, section by section

**Metadata.** A two-column table, in insertion order:

| Row | Meaning |
|---|---|
| Experiment Directory | Link to the experiment folder |
| Device SVG | Link to the device file loaded at run start (`None` if no device was loaded) |
| Dielectric Material | The dielectric picked in the DropBot status pane at run start. `not set` when none is picked (the "Pick a dielectric..." prompt) or the pane never published one |
| Dielectric Constant | Relative permittivity of that material, from `DIELECTRIC_MATERIALS`. `not set` in the same cases |
| Filler Capacitance Over Area (pF/mm^2) | The device viewer's filler calibration at run start, subtracted for `Dielectric Thickness`. `not set` when none was measured. A live calibration change during the run is not shown here; the thickness footnote reports it |
| Steps | `<steps executed> / <steps per repetition>`. With Repeat > 1 the left number can exceed the right one (for example `15 / 5` for 3 repetitions) |
| *(contributed rows)* | Rows added by plugins, for example `PMT Captures Folder`, `Fluorescence Captures Folder` |
| Protocol Path | Link to the protocol copy auto-saved in `protocols/` |
| Start Time / Stop Time | Local time. Start is when logging began, just before the pre-run settle wait. Stop is when you answered the end-of-run prompt, not when the last step finished |
| Elapsed Time | `H:MM:SS` between those two, so it includes the settle wait and the time the end-of-run prompt was open |

Values whose key is a path (the three fixed keys above, or any key ending
in ` Directory`, ` Folder` or ` Path`) render as clickable `file://` links
showing the file or folder name.

**Data Files.** Links to `data_<t>.json` and `data_<t>.csv` for this run.

**Data Summary.** One row per numeric column: mean, standard deviation,
min and max over **all** rows of the run. Book-keeping columns
(`step_idx`, `utc_time`, `instrument_time_us`, `step_id`,
`actuated_channels`) are excluded. A column with no numeric value is
skipped, so `Force (mN/m)` disappears when no calibration was
available and `Dielectric Thickness` when no dielectric was picked. A
column with a single value shows `nan` for std.

**Data Trends.** Each chart sits in its own collapsible `<details>`
section whose summary line names it. Click the name to fold the chart away.
Every section starts open: plotly sizes a chart from its container, and a
chart first drawn inside a closed section gets zero width. A chart can
carry a small grey footnote under it; today only `Dielectric Thickness`
has one, saying whether the filler correction was applied.

- *Device actuation heatmap* (only when a device SVG was loaded and
  capacitance samples exist): each electrode is coloured by its estimated
  total actuation time. The estimate is "number of capacitance samples
  taken while the channel was on" times "average sample interval". The
  tooltip auto-scales seconds to minutes or hours.
- One horizontal bar chart per numeric column, titled with the column
  name: the mean per step with a standard-deviation error bar. Step 1 is
  at the top.

**How the error bars are computed** (`reporting.py:_trends_section`). The
rows are grouped by `step_idx` and pandas `agg(["mean", "std"])` runs on
the column. The bar is the group mean. The error bar is the group's
**sample standard deviation** (pandas default `ddof=1`), passed to
`plotly.express.bar` as `error_x`, so it is drawn symmetric: mean minus
std to mean plus std. It is not a standard error of the mean and not a
confidence interval.

- "Group" means one executed step, so a step that ran three times gives
  three bars, each with its own std.
- For a capacitance column the samples are every `CAPACITANCE_UPDATED`
  message received while that step ran. The sample count depends on the
  step's duration and the DropBot's update rate, so a short step has a
  less reliable std than a long one, and no bar shows how many samples
  went in.
- A step with a single sample has std `NaN`, so plotly draws no error bar
  for it. The same happens for a contributed column that publishes one
  row per step (for example the PMT means), where the chart carries no
  error bars at all.
- Values that do not parse as numbers are coerced to `NaN` and skipped by
  both mean and std.

The Data Summary table's `std` column is the same sample standard
deviation taken over all rows of the run, not per step.

**Why `Actuated Area` has an error bar.** The area is not a measurement.
Each `ELECTRODES_STATE_CHANGE` message sets the current channel list and
their summed area (`controller.py:on_actuation`), and every capacitance row
after it copies that number. The chart treats the column like any other,
so the std only says "the electrode set was not constant across this
step's rows". Two things make it non-zero:

- *Routes.* A step with routes publishes a new electrode set per phase, so
  the area really changes inside the step. The mean is the phase areas
  weighted by how many capacitance samples each phase received.
- *Boundary lag.* `step_idx` is bumped directly from the executor's
  `step_started` signal, but the actuation message takes two dramatiq hops
  before the listener processes it. The first capacitance rows of a step
  still carry the previous step's area, and a state change at the end of a
  step can land its last rows with a different value. Even a static step
  gets a few mismatched rows, enough for a visible bar.

A long route shows a wide bar; a static step a thin one from the boundary
rows only. The same lag affects `actuated_channels` and the per-channel
attribution behind the heatmap. `Capacitance Over Area` and `Dielectric
Thickness` divide by this area, so they inherit both effects: a boundary
row pairs a fresh capacitance with the previous step's area and gives an
outlier.

**How `Dielectric Thickness` is estimated.** Each capacitance row treats
the actuated electrodes as a parallel-plate capacitor:
`d = eps_r * eps_0 / (C/A - filler)`, with `C/A` the row's `Capacitance
Over Area`, `filler` the filler calibration in pF/mm^2 and `eps_r` the
run's `Dielectric Constant`. In the column's units this is
`d_um = eps_r * 8.8541878128 / (cpa_pF_mm2 - filler_pF_mm2)`
(`services/logging/consts.py:VACUUM_PERMITTIVITY_PF_UM_PER_MM2`).
`Capacitance Over Area` itself stays raw.

- With a filler calibration, the row subtracts it. The value comes from
  `app_globals[FILLER_CAPACITANCE_KEY]` at run start and follows live
  `CALIBRATION_DATA` updates. A row where `C/A - filler <= 0` is empty.
- Without one, the row uses the raw `C/A`. That overestimates the
  thickness when the filler term is not negligible.
- The footnote under the chart says which applied. With a filler it shows
  the value used; if the filler changed during the run, it shows the latest
  value and warns that earlier rows may differ. Without one it says no
  filler calibration was available.
- It is only valid while the actuated electrodes are fully covered by
  liquid. A partly covered or empty electrode lowers `C/A` and inflates the
  thickness.
- The DropBot status pane also subtracts the filler, but from the liquid
  calibration rather than from each live sample
  (`dropbot_status_and_controls/model.py:_recalculate_dielectric_thickness`).
  The two agree only when a row's `C/A` matches the liquid calibration.
- The material is read once, at run start. Changing it mid-run does not
  change the run's rows.

**How "Step N" maps to the tree.** `N` is the order in which steps were
**executed** in this run, starting at 1. It is not the tree position:

- Repetitions keep counting: a 5-step protocol repeated 3 times has Steps
  1 to 15. Group repetitions also count once per pass.
- "Run Selected" and "Play from selected step" start at Step 1 at the first
  step that actually ran.
- `Step 0` holds contributed rows that arrived before the first step
  started.

To map a row back to the tree, use the `step_id` column in the data files.
It is the step's `uuid`, which is also stored in the auto-saved protocol
JSON (`protocols/protocol_<t>.json`, `rows[*][1]`). For example, to find
"Step 7":

1. In `data_<t>.csv`, find the rows with `step_idx` 7 and copy their
   `step_id`.
2. Open the protocol copy that the report's **Protocol Path** links to.
3. Search it for that id. The row that holds it also holds the step's name
   and settings.

Give steps distinct names before a long run: the name is the quickest way
back to the tree.

**Media Captures.** Camera output saved during the run, grouped as Video
Captures, Image Captures and Other Captures. Images show a 360x240
thumbnail. Videos show a black play placeholder; clicking it swaps in an
inline player (declared as `video/x-matroska`, so playback depends on the
browser). Each item is also a link to the file. The section is omitted
when there are no captures.

### Units and columns of the core data

Rows produced from DropBot capacitance samples carry:

| Column | Unit / meaning |
|---|---|
| `step_idx` | Executed-step counter described above |
| `utc_time` | Host reception time, Unix epoch **seconds**, truncated to an integer |
| `instrument_time_us` | DropBot clock in microseconds. In the files it is corrected for the uint32 rollover, so it is monotonic |
| `step_id` | Step uuid |
| `Capacitance (pF)` | Measured capacitance |
| `Voltage (V)` | Measured actuation voltage |
| `Force (mN/m)` | `0.5 * c * V^2` via `microdrop_utils.force_math_helpers.force_for_step` (the DropBot status pane's helper), where `c` is liquid minus filler capacitance per area (pF/mm^2). A force per unit length of the droplet edge. Empty when no valid calibration was received during the run (see [Open questions](#open-questions)) |
| `Actuated Area (mm^2)` | Sum of the electrode areas of the channels on at that moment |
| `Capacitance Over Area (pF/mm^2)` | `Capacitance (pF)` divided by `Actuated Area (mm^2)`. Empty when nothing is actuated. The chart reads "Mean Capacitance Over Area"; each row is a single sample |
| `Dielectric Thickness (um)` | Parallel-plate estimate from `Capacitance Over Area` minus the filler calibration (raw when there is none) and the run's `Dielectric Constant` (see above). Empty when either is missing or the corrected `C/A` is not positive |
| `actuated_channels` | List of channel numbers on at that moment |

Contributed rows (from plugins) carry `step_idx`, `step_id` and the
plugin's own columns. Columns a row does not have are empty.

### Loading the raw data

The CSV is the easiest:

```python
import pandas as pd

df = pd.read_csv("data/data_20260525_155656.csv")
```

`actuated_channels` comes back as a string such as `"[5, 6]"`. Use
`df["actuated_channels"].apply(json.loads)` to get lists back, or load the
JSON file, which keeps them as lists:

```python
import json
import pandas as pd

with open("data/data_20260525_155656.json") as f:
    d = json.load(f)

df = pd.DataFrame(dict(zip(d["columns"], d["data"])))
```

The JSON is **column-major**: `d["data"][i]` is the whole column
`d["columns"][i]`.

---

## 3. Architecture

All of it lives in `pluggable_protocol_tree/services/logging/` (issue #421),
plus a lifecycle handler and the dock pane that owns it.

| Component | File | Responsibility |
|---|---|---|
| Topics + publishers | `pluggable_protocol_tree/consts.py` | `PROTOCOL_LOGGING_*_CONTRIBUTION` topics, publisher singletons, `ACTOR_TOPIC_DICT[LOGGING_LISTENER_NAME]` |
| Contribution contracts | `pluggable_protocol_tree/models/report_contributions.py` | Pydantic `RootModel` flat-mapping payloads + `ValidatedTopicPublisher` subclasses |
| Listener + registry | `services/logging/listener.py` | One dramatiq actor for all logging topics. A module-level "active logger" slot, lock-guarded, decides whether a message is kept |
| Controller | `services/logging/controller.py` | `ProtocolLoggingController`: run lifecycle, step counting, payload parsing, flush |
| Stopped run | `services/logging/stopped_run.py` | `StoppedRun`: one run waiting to be written, with everything its files need |
| Ingestion | `services/logging/ingestion.py` | `LoggingIngestion`: per-run rows, column order, metadata, media buckets, force math. No Qt, no broker |
| Device context | `services/logging/models.py` | `LoggingDeviceContext`: experiment dir, device SVG path, channel areas, calibration snapshot, filler calibration, dielectric material and constant |
| Persistence | `services/logging/persistence.py` | `LoggingPersistence`: columnar JSON + CSV, rollover correction |
| Reporting | `services/logging/reporting.py` | `LoggingReport`: HTML sections, plotly charts, heatmap, media |
| Start trigger | `execution/lifecycle/logging.py` | `LoggingHandler.on_pre_protocol_start` calls `start_logging` |
| Owner + stop trigger | `views/dock_pane.py` | Builds the controller, wires callbacks, `_run_completion_flow` calls `stop_logging` |
| GUI bridge | `views/protocol_tree_pane.py` | Progress dialog, flush worker thread, success/failure dialogs |

The logger never imports another plugin's classes. It receives everything
through dramatiq topics and reads device data from Redis app_globals
(`CHANNEL_AREAS_KEY`, `DEVICE_SVG_PATH_KEY`, `MEDIA_CAPTURES_KEY` from
`device_viewer/consts.py`, `DIELECTRIC_MATERIAL_KEY` from
`dropbot_status_and_controls/consts.py`).

### Lifecycle

1. **Construction** (`PluggableProtocolDockPane`, `views/dock_pane.py`).
   The pane builds one `ProtocolLoggingController` for the app's lifetime
   and injects `completion_callback`, `report_failure_callback` (Qt signals
   with queued connections), `flush_scheduler`
   (`ProtocolTreePane._schedule_flush_with_progress`) and `settling_provider`
   (reads `ProtocolPreferences.logs_settling_time_s`). `attach()` observes
   only `executor.signals.step_started`.
2. **Start** (`LoggingHandler.on_pre_protocol_start`,
   `execution/lifecycle/logging.py`). Priority 1000, so it runs after
   every column's `on_pre_protocol_start` and after `RealtimeModeHandler`
   (900). It builds a `LoggingDeviceContext` with the experiment directory,
   asks for the step count of one repetition, and calls
   `start_logging(device_ctx, n_steps, preview_mode)`. This runs on the
   executor worker thread.
   - Before the executor starts, so before any start hook runs, the pane
     calls `detach_last_run()`. It closes the settling window of the last run
     (see step 6), and stops and saves a run whose end-of-run prompt is still
     open, which a joined laptop's start can cause.
   - `start_logging` does the same for callers without a pane, then returns in
     preview mode. Otherwise it creates a fresh `LoggingIngestion`, hands it the
     dielectric constant and the filler calibration, seeds metadata
     (Experiment Directory, Device SVG, Dielectric Material, Dielectric
     Constant, Filler Capacitance Over Area, `Steps: 0 / n`), records the start
     time, **empties** `app_globals[MEDIA_CAPTURES_KEY]`, and registers
     itself with `listener.set_active_logger(self)`.
3. **Steps.** Each `step_started` event (`execution/executor.py:_run_one_frame`)
   increments the controller's own `_step_idx` and sets the step context
   (`step_id` = row uuid) on the ingestion (`controller.py:_on_step_started`).
   The executor's own `step_index` in the event payload is ignored.
4. **Messages during the run.** The `protocol_tree_logging_listener` actor
   forwards each message to the active controller
   (`listener.py:route_to_active_logger`), which parses it and updates the
   ingestion. See [section 4](#4-built-in-data-sources).
5. **Stop** (`dock_pane.py:_run_completion_flow`). After hardware teardown
   the pane:
   - auto-saves the protocol and adds `Protocol Path` via
     `controller.log_metadata`,
   - shows the protocol's end message, for a finished run that has one,
   - decides `generate_report = controller.has_data()` (at least one step
     started), then lets the "Generate Run Summary?" answer turn it off (a
     finished run asks "Create New Experiment?" instead),
   - calls `stop_logging(run_log=..., generate_report=...)`, which writes
     Steps / Start / Stop / Elapsed metadata, moves the run into a `StoppedRun`
     and hands that to the flush scheduler. `run_log` names the run that
     ended: if a newer run has started, the call does nothing, as the newer
     run's start saved this one. If the flush cannot be scheduled, the files
     are written at once.
6. **Settling + flush.** The stopped run still receives messages for
   `settling_provider()` seconds, unless a new run (preview included) starts
   first. The scheduler then calls the run's `flush()`:
   - with a report: on a `QThread` under a modal "Generating Run Report..."
     progress dialog,
   - without a report: directly on the GUI thread via `QTimer.singleShot`,
   - service default (tests, demos): a `threading.Timer`,
   - pane destroyed (app exit): `controller.close()` writes every waiting run
     at once, and the data files of a run still logging.
7. **`_flush`** closes the settling window (drains
   `app_globals[MEDIA_CAPTURES_KEY]` into the media buckets, except on a
   joined laptop, where the portable logs the captures, and clears the
   listener), writes the data files, builds and writes the HTML if requested
   and appends the path to `all_report_paths`. For a written report it posts
   the "Report generated" notification card (`_post_report_card`). It then calls
   `completion_callback(report_path or None)` and, if the data files or a
   requested report failed, `report_failure_callback(message, data_saved)`.
   A run is written once, from its own `StoppedRun`, whatever run is
   logging by then.

### Data flow

```mermaid
sequenceDiagram
    participant Exec as Executor (worker thread)
    participant LH as LoggingHandler
    participant Ctl as ProtocolLoggingController
    participant Reg as listener registry
    participant Bus as Redis / MessageRouterActor
    participant Act as logging_listener actor
    participant Ing as LoggingIngestion
    participant Pane as Dock pane (GUI)

    Exec->>LH: on_pre_protocol_start
    LH->>Ctl: start_logging(ctx, n_steps, preview)
    Ctl->>Ing: new ingestion, seed metadata
    Ctl->>Reg: set_active_logger(ctl)
    loop each executed step
        Exec->>Ctl: step_started (row, i, n)
        Ctl->>Ing: set_step(uuid, ++step_idx)
        Bus->>Act: CAPACITANCE_UPDATED / ELECTRODES_STATE_CHANGE / ...
        Act->>Reg: get_active_logger()
        Act->>Ctl: on_capacitance / on_actuation / on_media / ...
        Ctl->>Ing: log_capacitance / set_actuation / log_media / ...
    end
    Exec-->>Pane: protocol_finished / aborted / error
    Pane->>Ctl: log_metadata(Protocol Path)
    Pane->>Ctl: stop_logging(generate_report)
    Ctl->>Pane: flush_scheduler(stopped run)
    Note over Pane: wait logs_settling_time_s, late messages still kept
    Pane->>Ctl: run.flush() (QThread)
    Ctl->>Ing: drain app_globals media
    Ctl->>Reg: clear_active_logger()
    Ctl->>Ctl: write data_<t>.json/.csv, report_<t>.html
    Ctl-->>Pane: completion_callback(path)
```

### Threading

- `start_logging` and `_on_step_started` run on the **executor worker
  thread** (`step_started` is observed with the default dispatch).
- `on_*` handlers run on **dramatiq worker threads**.
- `detach_last_run` (before a run) and `stop_logging` run on the GUI thread.
  `_flush` runs on a `QThread` (report), the GUI thread (no report) or a plain
  thread (a run saved by the next run's start).
- `LoggingIngestion.log_data`, `log_metadata` and `log_media` hold a
  `threading.Lock`, as do the step setters. The actuation setter does not.
- The registry (`listener._active`) has its own lock. The controller's
  `_lock` decides which run a message belongs to (`_receiving`): the current
  run, else the settling one, else none. `_flush` works on a snapshot.

---

## 4. Built-in data sources

All are subscribed through `ACTOR_TOPIC_DICT[LOGGING_LISTENER_NAME]` in
`pluggable_protocol_tree/consts.py` and dispatched in
`listener.py:route_to_active_logger`.

| Topic | Producer | Handler | Lands in |
|---|---|---|---|
| `CAPACITANCE_UPDATED` (`dropbot/signals/capacitance_updated`) | `dropbot_controller/dropbot_controller_base.py:_capacitance_updated_wrapper`, `mock_dropbot_controller` | `on_capacitance` → `LoggingIngestion.log_capacitance` | One data row per sample: Data Summary, Data Trends, heatmap, data files. The row also carries the derived `Capacitance Over Area` and `Dielectric Thickness`. Dropped before the first step |
| `ELECTRODES_STATE_CHANGE` (`hardware/requests/electrodes_state_change`) | `routes_column` per phase, seek display (`protocol_status_controller`), end-of-run clear (`dock_pane._on_protocol_terminated`), channel-refresh replay (`dropbot_controller_base.on_refresh_channels_request`) | `on_actuation` → `set_actuation` | No row of its own. Sets `actuated_channels` and `Actuated Area (mm^2)` stamped on following capacitance rows, and the area that `Capacitance Over Area` divides by |
| `CALIBRATION_DATA` (`ui/calibration_data`) | `device_viewer_publish_controller.publish_calibration_message`, on calibration change | `on_calibration` → `update_capacitance_per_unit_area`, `update_filler_capacitance_per_unit_area` | Enables the Force column for following rows, and updates the filler that `Dielectric Thickness` subtracts |
| `DEVICE_VIEWER_MEDIA_CAPTURED` (`ui/device_viewer/camera/media_captured`) | `device_viewer/services/media_capture_cache.py:_cache_media_capture` (stills and videos) | `on_media` → `log_media` | Media Captures section |
| `PROTOCOL_LOGGING_METADATA_CONTRIBUTION` | any plugin | `on_metadata_contribution` → `log_metadata` | Metadata table |
| `PROTOCOL_LOGGING_DATA_CONTRIBUTION` | any plugin | `on_data_contribution` → `log_contributed_data` | Data row: Data Summary, Data Trends, data files |

Non-message sources:

- `LoggingDeviceContext` defaults read `app_globals[CHANNEL_AREAS_KEY]`
  (electrode area per channel) and `app_globals[DEVICE_SVG_PATH_KEY]`
  (heatmap and "Device SVG" row).
- `LoggingDeviceContext` also reads `app_globals[DIELECTRIC_MATERIAL_KEY]`
  and looks the name up in `DIELECTRIC_MATERIALS` for the dielectric
  metadata rows and the thickness column. The DropBot status pane writes
  the key at startup and on every change of its dielectric picker
  (`dropbot_status_and_controls/controller.py:_publish_dielectric_material`).
  An unreachable Redis reads as not set.
- `LoggingDeviceContext` reads `app_globals[FILLER_CAPACITANCE_KEY]`
  (`device_viewer/consts.py`, pF/mm^2, written by
  `device_viewer/models/calibration.py`) as the run-start filler for the
  thickness column. Unset or an unreachable Redis means no filler.
- `app_globals[MEDIA_CAPTURES_KEY]` is drained in `_flush`
  (`controller.py:_drain_media_captures`). `_cache_media_capture` appends
  every capture there as well as publishing it live.
- The pane adds `Protocol Path` directly through `controller.log_metadata`.

Parsing is lenient everywhere: malformed JSON, non-object payloads and
`"-"` capacitance/voltage values are skipped silently. Capacitance and
voltage strings such as `"12.5pF"`, `"12.5 pF"` or `"12.5"` are accepted
(`ingestion.py:_parse_number`).

As of this tree, only `dropbot_controller` (and the mock) publish
`CAPACITANCE_UPDATED`. On rigs whose backend does not publish it, the
report contains only contributed data.

---

## 5. Contributing from a plugin

Any plugin can add content without importing the logger. Publish on one of
two topics while a run is logging.

| Topic | Publisher (in `pluggable_protocol_tree/consts.py`) | Effect |
|---|---|---|
| `microdrop/protocol_tree/logging/metadata` | `protocol_logging_metadata_contribution_publisher` | Keys merged into the Metadata table (a repeated key overwrites the earlier value) |
| `microdrop/protocol_tree/logging/data` | `protocol_logging_data_contribution_publisher` | One data row appended |

Importing the publisher from `pluggable_protocol_tree.consts` is allowed by
`.importlinter` (sibling `consts` imports).

### Payload contract

`models/report_contributions.py`: both payloads are a **non-empty flat
mapping** `dict[str, str | int | float | bool | None]`. They are
`RootModel`s, so the wire format is the bare JSON object with no wrapper
key. The publisher validates before sending and raises
`pydantic.ValidationError` for an empty mapping or a nested value. That
exception is raised in the caller, so a bad payload inside a column hook
fails the step.

### Step stamping

`LoggingIngestion.log_contributed_data` prepends the logger's current
`step_idx` and `step_id`, then applies your payload on top. A payload that
carries its own `step_idx` / `step_id` wins.

The stamp is taken when the **listener processes** the message, not when
you publish it. The message makes two dramatiq hops (router, then
listener), so a row published at the very end of a step can be stamped
with the next step. See [Open questions](#open-questions).

### Timing window

A contribution is kept only while the controller is registered as the
active logger:

- **Opens** in `LoggingHandler.on_pre_protocol_start`, after every column's
  own `on_pre_protocol_start`. Anything a column publishes in
  `on_pre_protocol_start` is dropped. `on_protocol_start` (per repetition)
  and all step hooks are inside the window.
- **Closes** when the settling delay after `stop_logging` is over, or when
  the next run starts, whichever comes first. `stop_logging` runs when the
  user answers the end-of-run prompt.
- **During the settling delay** metadata and media are added as usual. Data
  and capacitance rows no longer belong to a step: they go at the end of the
  data files with `step_idx` 0 and an empty `step_id`, and are left out of
  the summary, charts and heatmap. A contributed row that names its own
  `step_idx` still counts for that step. `CALIBRATION_DATA` is ignored.
- Outside the window, messages are dropped silently.

### What happens to your columns

- Every key becomes a column in `data_<t>.json` / `.csv`, in first-seen
  order.
- Every column with at least one numeric value gets a Data Summary row and
  a per-step Data Trends chart. This includes identifier-like numbers (for
  example `PMT spot`, `PMT gain`), so give non-measurement numbers a string
  value if you do not want them charted.
- String columns are kept in the files but not charted.
- A metadata key ending in ` Directory`, ` Folder` or ` Path` renders as a
  `file://` link (`reporting.py:_PATH_METADATA_KEY_SUFFIXES`).
- Camera images and videos do not need a contribution. Anything saved
  through the device viewer reaches Media Captures on its own.

### Minimal example

From a column handler, after your hardware reports back:

```python
# Microdrop package imports.
from pluggable_protocol_tree.consts import (
    protocol_logging_data_contribution_publisher,
    protocol_logging_metadata_contribution_publisher,
)
from pluggable_protocol_tree.models.column import BaseColumnHandler


class HeaterHandler(BaseColumnHandler):

    def on_protocol_start(self, ctx):
        protocol_logging_metadata_contribution_publisher.publish(
            {"Heater Firmware": "v2.1.0", "Heater Log Folder": "C:/heater/logs"}
        )

    def on_post_step(self, row, ctx):
        reading = self._read_temperature()

        protocol_logging_data_contribution_publisher.publish(
            {"Temperature (C)": reading, "Heater Zone": "A"}
        )
```

`Temperature (C)` gets a Data Summary row and a per-step chart. `Heater
Zone` is stored but not charted. `Heater Log Folder` renders as a link.

Real producers in this tree:

- `portable_dropbot_protocol_controls/protocol_columns/pmt_capture_column.py:_contribute_to_report`:
  a `PMT Captures Folder` metadata row plus one data row per spot
  (`PMT phase`, `PMT spot`, `PMT gain`, `PMT exposure (s)`, `PMT samples`,
  `PMT mean (counts)`, `PMT mean (V)`, `PMT mean (A)`, `PMT file`,
  `PMT error`). Published before the `ok` check, so partial captures are
  still reported.
- `portable_dropbot_protocol_controls/protocol_columns/fluorescence_capture_column.py:_contribute_to_report`:
  a `Fluorescence Captures Folder` metadata row only. Its PNGs arrive via
  `DEVICE_VIEWER_MEDIA_CAPTURED`.
- `zone_protocol_controls/protocol_columns/zone_target_column.py:ZoneTargetHandler.on_pre_step`:
  one data row per Zone Target step (`Zone Target`, `Zone Target
  Criterion`, `Zone Target Region`), all strings, so stored but not
  charted.
- `views/dock_pane.py:_run_completion_flow`: `Protocol Path`, via
  `controller.log_metadata` (not a topic).

The heater, magnet and fluorescence plugin repos do not publish
contributions yet.

### Trying it headless

```bash
pixi run python -m examples.demos.protocol_report_contribution_demo
```

It starts Redis and dramatiq workers, subscribes the real listener, fakes
two steps with capacitance samples and a "heater" contributing metadata and
a `Temperature (C)` column, then prints the report path. A lighter,
broker-free variant that calls the controller directly is
`pluggable_protocol_tree/demos/run_logging_manual_test.py`.

---

## 6. Persistence formats

**`data/data_<run start>.json`** (`persistence.py:write_data_files`)

```json
{"columns": ["step_idx", "utc_time", "..."],
 "data":    [[1, 1, 2], [1700000001, 1700000002, 1700000004], ["..."]]}
```

Column-major. `columns` is the first-seen key order over all rows (core and
contributed). A row missing a column gets `null`. `instrument_time_us` is
rollover-corrected (`_correct_rollover` adds `2**32` each time the raw value
decreases; `null` passes through). The derived capacitance columns
`Capacitance Over Area (pF/mm^2)` and `Dielectric Thickness (um)` are
written like any other; a row where one cannot be computed has `null`.

**`data/data_<run start>.csv`**: the same table through
`pandas.DataFrame.to_csv(index=False)`, one row per entry. Lists become
their Python `repr`. A run with no rows writes an empty CSV.

**`reports/report_<report time>.html`** (`reporting.py:write_report`):
UTF-8, inline CSS, plotly figures embedded with
`include_plotlyjs="cdn"` on the first figure only. Do not add a hardcoded
`plotly-latest.min.js` script tag; that URL is plotly.js 1.x and renders
every chart blank (comment in `LoggingReport.build_html`). The heatmap
and each per-column chart are wrapped in `<details open><summary>`
(`reporting.py:_collapsible`), styled by the inline `summary` rule.
`build_html(column_notes=...)` maps a column name to a footnote, rendered
as `<p class="footnote">` under that column's chart. `_flush` passes the
`Dielectric Thickness` note (`controller.py:_dielectric_thickness_note`).

**Dedupe rules**

- Media: `LoggingIngestion.log_media` keeps a path once per bucket, so a
  capture seen both live and in the flush-time drain is listed once.
- Metadata: `dict.update`, last write wins, original key position kept.
- Data rows: **no dedupe**. A contribution published twice is two rows.

---

## 7. Known limitations and gotchas

There are no `# fixme:` comments in the logging package. The points below
come from reading the code.

- **Force is usually empty.** `LoggingDeviceContext.capacitance_per_unit_area`
  is never set by `LoggingHandler`, and the context has no app_globals
  default for it. Force appears only if `CALIBRATION_DATA` is published
  during the run, which happens only when calibration values change.
- **Dielectric thickness is an estimate.** It uses each row's capacitance
  over the actuated area, minus the filler calibration when one exists
  (the footnote says which). It is only right while the actuated
  electrodes are fully wetted, and it inherits the `Actuated Area`
  boundary lag (section 2).
- **Elapsed time includes dialogs.** Start is before the pre-run settle
  wait; Stop is after the end-of-run prompt is answered.
- **Step numbering is execution order**, not tree position (section 2).
- **Steps metadata with repeats** reads like `15 / 5`; the denominator is
  per repetition.
- **Captures before `start_logging` are discarded.** `start_logging`
  empties `MEDIA_CAPTURES_KEY`, so the drain only adds captures that land
  between the run start and the flush (for example a video finalised after
  stop).
- **Same-second names are numbered** (`data_<t>_2.json`), never overwritten.
- **Report and data timestamps differ** (`report_<flush time>` vs
  `data_<start time>`).
- **Session-only report browser.** `all_report_paths` is in memory and
  starts empty on every launch.
- **Charts need internet** (plotly.js from CDN).
- **Empty data files** are written for a run stopped before its first step.
- **`Device SVG` shows `None`** when no device is loaded (`str(None)`).

---

## 8. Source map

| Concern | Where |
|---|---|
| Topic constants, publishers, actor subscriptions | `pluggable_protocol_tree/consts.py:PROTOCOL_LOGGING_METADATA_CONTRIBUTION`, `PROTOCOL_LOGGING_DATA_CONTRIBUTION`, `LOGGING_LISTENER_NAME` |
| Contribution payload contracts | `pluggable_protocol_tree/models/report_contributions.py` |
| Active-logger registry, dispatch by topic | `pluggable_protocol_tree/services/logging/listener.py:set_active_logger`, `route_to_active_logger`, `logging_listener` |
| Run start (once per run) | `pluggable_protocol_tree/execution/lifecycle/logging.py:LoggingHandler.on_pre_protocol_start` |
| Controller construction and wiring | `pluggable_protocol_tree/views/dock_pane.py` (`self.logging_controller = ProtocolLoggingController(...)`) |
| Start / stop / has_data | `pluggable_protocol_tree/services/logging/controller.py:start_logging`, `stop_logging`, `has_data` |
| Step counting | `controller.py:_on_step_started`, fired by `execution/executor.py:_run_one_frame` |
| Payload handlers | `controller.py:on_capacitance`, `on_actuation`, `on_media`, `on_calibration`, `on_metadata_contribution`, `on_data_contribution` |
| Capacitance row, force | `pluggable_protocol_tree/services/logging/ingestion.py:log_capacitance`, `_calculate_force`, `_parse_number` |
| Capacitance over area, dielectric thickness | `ingestion.py:log_capacitance`, `_calculate_dielectric_thickness`, `update_dielectric_constant`, `update_filler_capacitance_per_unit_area`; `services/logging/consts.py:VACUUM_PERMITTIVITY_PF_UM_PER_MM2`, `DIELECTRIC_THICKNESS_COLUMN` |
| Filler calibration and thickness footnote | Snapshot in `models.py:LoggingDeviceContext` (`FILLER_CAPACITANCE_KEY` from `device_viewer/consts.py`); live in `controller.py:on_calibration`; metadata row in `start_logging`; footnote text in `_dielectric_thickness_note`, rendered by `reporting.py:_trends_section` via `column_notes` |
| Dielectric material and constant | Written by `dropbot_status_and_controls/controller.py:_publish_dielectric_material` (`DIELECTRIC_MATERIAL_KEY`, `DIELECTRIC_MATERIALS` in `dropbot_status_and_controls/consts.py`); read by `services/logging/models.py:LoggingDeviceContext`; metadata rows seeded in `controller.py:start_logging` |
| Contributed rows | `ingestion.py:log_contributed_data` |
| Media buckets, dedupe | `ingestion.py:log_media`, `controller.py:_drain_media_captures` |
| Flush | `controller.py:_flush` |
| End-of-run UX, report decision | `views/dock_pane.py:_run_completion_flow` |
| Progress dialog, flush thread | `views/protocol_tree_pane.py:_schedule_flush_with_progress` |
| Success / failure dialogs | `protocol_tree_pane.py:_on_logging_complete`, `_on_report_failed` |
| Report notification card | `controller.py:_post_report_card`, `run_report_card` |
| Data files | `pluggable_protocol_tree/services/logging/persistence.py:write_data_files`, `_correct_rollover` |
| HTML sections | `pluggable_protocol_tree/services/logging/reporting.py:build_html`, `_metadata_section`, `_data_files_section`, `_summary_section`, `_trends_section`, `_collapsible`, `_media_section` |
| Heatmap | `reporting.py:_heatmap`, `_channel_durations_seconds`, `microdrop_utils/plotly_helpers.py:create_plotly_svg_dropbot_device_heatmap` |
| Settling preference | `pluggable_protocol_tree/services/preferences.py:logs_settling_time_s` |
| Experiment directory | `pluggable_protocol_tree/services/experiment_manager.py`, `microdrop_application/application.py:_get_current_experiment_directory` |
| Camera capture cache | `device_viewer/services/media_capture_cache.py:_cache_media_capture` |
| Report browser | `protocol_quick_action_tools/quick_actions/browse_reports.py`, `views/report_browser_dialog.py` |
| Tests | `pluggable_protocol_tree/tests/test_logging_*.py`, `test_report_contribution_publishers.py` |
| Demos | `examples/demos/protocol_report_contribution_demo.py`, `pluggable_protocol_tree/demos/run_logging_manual_test.py` |

---

## Open questions

Things that look surprising, inconsistent or buggy. Not changed here.

1. **Readings during the end-of-run prompt count for the last step.** The
   run is stopped when the prompt is answered, so samples that arrive while
   it is open are stamped with the last step and enter its averages, with no
   actuated channels once the end-of-run clear has arrived. Rows that arrive
   later, during the settling delay, belong to no step and stay out of the
   report (see [Timing window](#timing-window)).
2. **Late step stamping.** Contributed rows and capacitance rows are
   stamped with the step current when the listener runs. A PMT `at_end`
   row published in `on_post_step` can be stamped with the next step. A
   publish-time stamp (for example the executor passing `step_idx` through
   the step context) would fix it.
3. **Force column never seeded.** `LoggingDeviceContext` defaults
   `channel_areas` and `device_svg_path` from app_globals but not
   `capacitance_per_unit_area`, and `LoggingHandler` does not pass it.
   `dropbot_protocol_controls/services/force_math.py:current_full_electrode_capacitance_per_unit_area`
   already reads the calibration from app_globals and could seed it.
4. **Heatmap diluted by contributed rows.** `_channel_durations_seconds`
   averages `diff()` over all rows. Contributed rows have no
   `instrument_time_us`, become NaN, and `fillna(0)` turns them into zero
   intervals. Each contributed row lowers the average interval, so PMT rows
   shrink every electrode's estimated actuation time.
5. **`step_idx` override is untyped.** The contract allows any scalar.
   A string `step_idx` mixed with ints would make `_trends_section` sort
   fail, which fails the whole flush and the report.
6. **`utc_time` is seconds, truncated.** `reception_time` is a float epoch
   from `datetime.now(UTC).timestamp()`, cast to `int`. Sub-second timing
   lives only in `instrument_time_us`.
7. **Docstring drift.** `ingestion.py` says step context updates arrive on
   the GUI thread; they arrive on the executor worker thread.
   `_channel_durations_seconds` mentions an on-disk
   `corr_instrument_time_us` column; persistence corrects
   `instrument_time_us` in place and writes no such column.
8. **Dead code.** `LoggingReport._notes_section` is unreachable (`_flush`
   always passes `notes=None`; the sticky-note feature does not feed it).
   `ProtocolTreePane._logs_settling_time_s` is unused (the dock pane
   passes its own lambda). `ProtocolLoggingController.update_capacitance_per_unit_area`
   has no caller in application code.
9. **Media bucket race.** `_cache_media_capture` does a read-modify-write
   on `app_globals[MEDIA_CAPTURES_KEY]` without a lock, so two concurrent
   captures can lose one entry from the bucket. The live topic still
   delivers it during a run.
10. **Committed scratch output.** `logging_manual_test_output/` (a CSV and
    an HTML report from `run_logging_manual_test.py`) is tracked at the repo
    root.
11. **`docs/pluggable_protocol.md`** is the original design brief and has
    no logging section, so there was nothing there to align with.
