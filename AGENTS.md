# AGENTS.md — Microdrop

Microdrop is a plugin-based GUI for digital microfluidics instruments
(DropBot, OpenDrop, Portable DropBot). It is built on the Enthought Tool
Suite — Envisage plugins, Traits/TraitsUI models, Pyface — with PySide6/Qt
widgets and a Dramatiq + Redis pub/sub message layer between frontend and
hardware backends.

This is the single project-instructions file. `docs/CLAUDE.md` and the
launcher repo's `CLAUDE.md` only import it. Message topics are in
`MESSAGES.md`, Dramatiq notes in `DRAMATIQ_DOCS.md`.

## What is MicroDrop?

MicroDrop is an open-source digital microfluidics (DMF) control system built
by [Sci-Bots](https://sci-bots.com/). DMF uses electric fields to manipulate
tiny droplets on a chip — lab-on-a-chip for biology, chemistry, and
diagnostics.

Supported hardware:

- **[DropBot](https://sci-bots.com/products/dropbot)** — Sci-Bots' DMF
  platform. Teensy 3.x-based, USB serial RPC. Full capacitance sensing,
  short detection, multi-channel actuation.
- **[OpenDrop](https://www.gaudi.ch/OpenDrop/)** — open-source DMF platform
  by GaudiLabs. Simpler hardware, community-driven.
- **Portable DropBot** — Sci-Bots' portable instrument: DropBot actuation
  plus built-in magnet, heaters, and fluorescence/PMT, typically run on its
  Raspberry Pi touchscreen.

Key repos: [MicroDrop](https://github.com/Blue-Ocean-Technologies-Inc/Microdrop)
(issues at `/issues/`), [dropbot.py](https://github.com/Blue-Ocean-Technologies-Inc/dropbot.py).

## Repository Layout

Plugin packages live at the repo root, one directory per Envisage plugin
(`device_viewer/`, `dropbot_controller/`, `pluggable_protocol_tree/`,
`portable_dropbot_controller/`, …), plus the shared support packages
`microdrop_utils/`, `microdrop_style/`, and `logger/`. Run scripts and
cross-plugin tests are in `examples/`; docs and design specs in `docs/`.

This repo is normally checked out as the `microdrop-py/src` submodule of
the `pixi-microdrop` launcher repo, which owns the environment. The
submodule remote is `https://github.com/Blue-Ocean-Technologies-Inc/Microdrop.git`,
main branch `main`. The heater, magnet, and fluorescence plugins for the
classic DropBot rig live in their own repos and are deliberately not part
of this tree.

## Environment

The environment is managed by **pixi** from `microdrop-py/` in the outer
repo (`pyproject.toml` is the pixi manifest, `pixi.lock` the lockfile).
Run everything through it — the interpreter in `.pixi/envs/default` has
the right Qt/numpy DLL setup that a bare `python` does not. Redis must be
running before the app starts (`redis-server`, or
`python examples/start_redis_server.py`).

```bash
cd microdrop-py
pixi run python -m examples.run_device_viewer_pluggable            # full app
pixi run python -m examples.run_device_viewer_pluggable_frontend   # frontend only (needs redis + backend)
pixi run python -m examples.run_device_viewer_pluggable_backend    # backend only
```

Run modules with `-m` from `src/` rather than by file path, so package
imports resolve without `sys.path` surprises.

Useful environment variables:

- `USE_CV2=1` — force OpenCV camera backend instead of QMultimedia
- `DEBUG_QT_PLUGINS=1` — Qt plugin debug logs
- `QT_LOGGING_RULES="*=true"` — maximal Qt debug logging
- `QT_FFMPEG_DECODING_HW_DEVICE_TYPES=` / `QT_FFMPEG_ENCODING_HW_DEVICE_TYPES=`
  — force software encoding/decoding

### Dependencies

Runtime pins live in `[tool.pixi.dependencies]` in `microdrop-py/pyproject.toml`.
The core stack: `traits`, `traitsui`, `pyface`, `envisage`, `apptools`
(Enthought); `pyside6` (Qt); `dramatiq`, `redis-py` (messaging); `shapely`,
`pydantic`, `numpy`/`pandas` (data). Consult the manifest rather than this
list for versions. After changing dependencies in `pyproject.toml`, relock
with `pixi install` (or `pixi lock`) and commit `pixi.lock` alongside it.

## Architecture

Three-layer, message-driven system:

1. **Frontend** (PySide6/Qt6 GUI) — interactive SVG device viewer + protocol
   grid, built on the [Envisage](https://docs.enthought.com/envisage/)
   plugin framework.
2. **Message Server** (Redis + Dramatiq) — pub/sub message router with
   MQTT-style topic matching. Can run on localhost, LAN, or cloud, which
   enables remote hardware control.
3. **Backend** (DropBot Controller) — receives messages via Dramatiq
   workers, translates them to hardware commands via `SerialProxy`
   (auto-generated Python RPC from C++ firmware via `arduino-rpc` +
   protobuf), sends over USB serial.

**Data flow**: user clicks electrode → frontend publishes
`electrodes_state_change` (toggles on/off state, does NOT apply voltage) →
Redis routes to backend worker → backend calls
`proxy.state_of_channels = [...]` → SerialProxy sends RPC over USB →
firmware applies high voltage → capacitance feedback flows back → GUI
updates.

### Plugin System (Envisage)

Every major component is an Envisage plugin. Plugins are instantiated in
run scripts via `examples/plugin_consts.py`, and **load order matters** —
earlier plugins' service contributions take priority.

Plugin groups in that file:

- **Required:** `CorePlugin`, `MessageRouterPlugin`, `LoggerPlugin`
- **Frontend (UI), any device:** `MicrodropPlugin`, `TasksPlugin`,
  `StatusBarPlugin`, `NotificationsPlugin`, `PluginManagementPlugin`,
  `AppUpdatesPlugin`, `DeviceViewerPlugin`, `PluggableProtocolTreePlugin`,
  the protocol-column plugins (`DropbotProtocolControlsPlugin`,
  `VideoProtocolControlsPlugin`, …), etc.
- **Deferred frontend** (loaded after the window paints):
  `ImageViewerPlugin`, `UserHelpPlugin`, `NewsPlugin`, `SSHUIPlugin`
- **Service** (deferred, no UI): `SSHControlsPlugin`
- **Device frontend:** `DropbotStatusAndControlsPlugin`,
  `OpendropStatusAndControlsPlugin`,
  `PortableDropbotStatusAndControlsPlugin`, `MockDropbotStatusPlugin`, plus
  each device's preferences, tools and protocol-column plugins
- **Backend (hardware):** `ElectrodeControllerPlugin` +
  `DropbotControllerPlugin`; or `OpenDropControllerPlugin`,
  `PortableDropbotControllerPlugin`, `MockDropbotControllerPlugin`

The heater, magnet and fluorescence plugins are not listed there: they are
installed through Tools > Manage Plugins….

Standard plugin layout:

```
<plugin_name>/
├── plugin.py       # Envisage Plugin class
├── consts.py       # Constants, ACTOR_TOPIC_DICT
├── MVC.py          # Model-View-Controller (UI plugins)
└── services/       # Service implementations
```

`DropbotControllerPlugin` composes mixin services implementing
`IDropbotControlMixinService`: `DropbotMonitorMixinService`,
`DropbotStatesSettingMixinService`, `DropbotSelfTestsMixinService`,
`DropbotSelfTestRunMixinService`, `DropletDetectionMixinService`,
`DropbotChangeSettingsService`.

### Message Passing (Dramatiq + Redis)

All inter-plugin communication goes through a pub/sub message router —
plugins never call each other directly.

- `publish_message(topic, message)` from
  `microdrop_utils/dramatiq_pub_sub_helpers.py` sends messages;
  `MessageRouterActor` in the same file receives and fans them out
- Topics follow MQTT-style naming: `dropbot/requests/set_voltage`,
  `hardware/signals/connected`; wildcards `+` (single level) and `#`
  (multi-level) are supported
- `ValidatedTopicPublisher` (same module) provides Pydantic-validated
  publishing
- `MESSAGES.md` is the full topic map of which plugins send/receive what

Handler naming distinguishes the two sides:

- **Frontend** (`DramatiqControllerBase` in
  `microdrop_utils/dramatiq_controller_base.py`): methods named
  `_on_{topic}_triggered()` are called reflectively when a matching topic
  arrives; used for UI state updates
- **Backend** (`DropbotControllerBase` in
  `dropbot_controller/dropbot_controller_base.py`): methods named
  `on_{specific_sub_topic}_request()` or `on_{specific_sub_topic}_signal()`;
  `_request` handlers only run when a DropBot is connected

### SVG Device Handling

Electrode layouts are defined in SVG files. Metadata is parsed from SVG
path elements (`data-channels` attribute). Centers are computed from path
vertices and neighbors from distance calculations. Straight path commands
(M, L, H, V, Z) contribute endpoints; curved segments (arcs, Béziers —
e.g. Inkscape circles) are flattened into polygon vertices by sampling
(`CURVE_SEGMENT_SAMPLES` per segment). See `device_viewer/utils/dmf_utils.py`.

Electrode zones (#596): `device_viewer/models/zones.py` holds
`ZoneLayerManager` (types by id, regions whose electrode set is the source
of truth, outlines computed by shapely union + gap closing). Regions
persist in the device SVG's `Zones` layer, zone types in preferences, and
the whole snapshot in app_globals under `ZONES_KEY`.

### Source Updates

The app no longer pulls `main` at startup. Moving the source checkout is
owned by the `app_updates` plugin (Help > "Check for Updates…") plus
`microdrop_utils/source_version.py` (git) and `source_update_startup.py`
(the startup step). The policy is "always the latest release" (default) or
"stay on this release"; latest means the newest `vX.Y.Z` tag whose tree has
the Updates panel, never the tip of `main`. Tags are fetched in the
background after startup and applied locally at the next start, which then
re-runs itself on the new code.

Which checkouts move: a clean checkout on `main`, detached at a release
tag, or detached at a commit of `origin/main` is "managed", and under the
default policy it IS moved to the newest release at startup — a developer
on `main` included. A checkout with modified tracked files, on any other
branch, in the middle of a git operation (bisect, rebase, merge,
cherry-pick, revert), or detached at a commit not on `origin/main` is a
development checkout and is never moved, so a feature-branch worktree or a
bisect is left alone. A developer machine that wants none of this chooses
"stay" in the dialog or sets `MICRODROP_SKIP_GIT_UPDATE` (in the
environment or saved for the user), which turns the automatic part off.

The policy lives in its own `app_updates.ini` in the application home, not
in `preferences.ini`: every frontend and backend process saves its
start-time copy of `preferences.ini` when it stops, which would undo a
policy changed meanwhile; only the `app_updates` plugin writes
`app_updates.ini`, the moment the policy changes. The panel loads with
every frontend: `examples/run_device_viewer_pluggable.py` adds
`AppUpdatesPlugin` to any plugin list that has `MicrodropPlugin` without
it, such as a launcher's saved selection. pixi-microdrop and the
environment are still updated by the Setup & Launcher. Tests of this code
build their own git repos (`microdrop_utils/tests/git_repo_fixtures.py`),
never the real checkout.

### DropBot Python API

```python
import dropbot as db
proxy = db.SerialProxy()  # auto-detects connected DropBot

# Read / set state
proxy.voltage, proxy.frequency, proxy.state_of_channels, proxy.number_of_channels
proxy.voltage = 100
proxy.frequency = 1e4
proxy.hv_output_enabled = True
proxy.state_of_channels = channel_array  # 1D numpy array, 0/1
proxy.update_state(hv_output_enabled=True, hv_output_selected=True, voltage=100, frequency=10e3)

# Measurements
proxy.measure_voltage(), proxy.measure_capacitance(), proxy.measure_temperature(), proxy.detect_shorts()

# Signals: connected, disconnected, no-power, halted, shorts-detected,
#   capacitance-updated, capacitance-exceeded, channels-updated,
#   drops-detected, output_enabled, output_disabled
proxy.signals.signal('capacitance-updated').connect(callback_fn)

# Thread safety
with proxy.transaction_lock:
    pass
```

## Testing

Tests use plain **pytest** functions and are partitioned by external needs:

- pure unit tests: `tests/` subpackages next to the code, and `examples/tests/`
- `tests_with_redis_server_need/` — require a running Redis
- `tests_with_dropbot_connection_need/` — require physical hardware

GUI imports construct a `QApplication`; run headless with
`QT_QPA_PLATFORM=offscreen pixi run pytest <path>`.

**Agent guidance — keep verification light.** The maintainer evaluates
changes quickly in the running GUI. The standard check for touched files is
compile + format:

```bash
pixi run python -m py_compile <files>
pixi run ruff format --check <files>
pixi run ruff check <files>
```

Do not run the pytest suite or write ad-hoc smoke scripts unless asked.
When a change genuinely needs a regression test (pure logic, message
routing), add a focused pytest in the right partition.

CI (`.github/workflows/unit-tests.yml`) runs the pure-unit partition
headless on every PR and on pushes to `main`, via `pixi run pytest` against
the launcher repo's manifest. This does not change the local guidance above
— agents still verify touched files with compile + format, not a pytest run.

## Linting and Formatting

Style is enforced by **ruff** — both formatter and linter, one config:

```bash
pixi run ruff format .        # black-compatible formatting
pixi run ruff check --fix .   # lint + import sorting
```

Key settings (`ruff.toml` at the repo root):

- **Line length**: 88 (ruff's default); **target**: py312
- **Lint rules**: `CPY001` (copyright header), `E`, `F`, `W`, `I` (import
  sorting)
- **Import sections**: custom sections mirror the ordering below, so the
  import layout is machine-enforced, not just documented
- **ruff version**: pinned `>=0.16,<0.17` in the pixi manifest — ruff
  changes formatting in minor releases, so raising the bound means
  reformatting in the same change

**Adoption is incremental.** The legacy codebase is not yet ruff-clean, and
there was deliberately no big-bang reformat (it would conflict with every
open branch). The pre-commit hooks run only on staged files, so each file
is brought clean as it is touched. Run ruff on the files you changed, never
repo-wide.

**God files get the same ratchet, not a size limit.** ruff has no
file-length rule, and a flat cap would fail the legacy tree on day one
(#615). The `file-length-ratchet` pre-commit hook checks staged `*.py`
files against `tools/file_length_baseline.json`: a file already over the
500-line threshold fails if it grew past its baseline, a new file starting
out over the threshold warns, and a file that shrank passes with a hint to
lower its baseline via `python tools/check_file_length_ratchet.py --update`
(never raised automatically — a deliberate growth is a manual edit to the
baseline JSON, visible in review). Tests and demos are excluded. See
`tools/check_file_length_ratchet.py` for the rollout state (#643).

## Code Style Guidelines

### Copyright Header

Every non-empty `.py` file starts with the standard header, enforced by
ruff's `CPY001` rule (the regex in `ruff.toml` accepts any year range —
state the years the file was created/last substantially revised):

```python
# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!
```

The `insert-license` hook adds it to new files; `.copyright-header.txt` is
the text it inserts.

### Import Ordering

Imports are grouped into sections, each introduced by a **labeled comment
header**, in this order:

1. `# Standard library imports.`
2. `# Third-party imports.` (`PySide6`, `shapely`, `dramatiq`, `numpy`, …)
3. `# Enthought library imports.` (`apptools`, `envisage`, `pyface`,
   `traits`, `traitsui`)
4. `# Microdrop package imports.` — other Microdrop packages
   (`device_viewer`, `dropbot_controller`, …)
5. `# Microdrop style imports.` — `microdrop_style`, always its own chunk
6. `# Microdrop utils imports.` — `microdrop_utils`, always its own chunk
7. `# Local imports.` — relative imports
8. `# Logger import.` — `logger`, always last

Ruff's isort sorts imports *into* these sections but cannot generate the
headers — the `stamp-import-sections` pre-commit hook (run after the ruff
hooks) stamps and corrects them on staged files instead (only for the
sections a module actually has), so you never need to write them by hand.
Run it manually with `pre-commit run stamp-import-sections --files <files>`;
the hook lives in the shared `microdrop-dev-hooks` repo.

The module-setup globals sit immediately after the imports, closing the
prologue: the logger first, then the Redis app-globals manager where the
module uses it, then module constants.

```python
# Standard library imports.
import json
from pathlib import Path

# Third-party imports.
from shapely.geometry import Polygon

# Enthought library imports.
from pyface.qt import QtWidgets
from traits.api import HasTraits, Instance, Str, observe
from traitsui.api import Item, View

# Microdrop package imports.
from device_viewer.models.electrodes import Electrodes
from microdrop_application.helpers import get_microdrop_redis_globals_manager

# Microdrop style imports.
from microdrop_style.colors import GREY, WHITE
from microdrop_style.icons.icons import ICON_DELETE

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

# Local imports.
from .consts import PKG

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)
app_globals = get_microdrop_redis_globals_manager()
```

Always import Enthought packages from their `.api` modules
(`from traits.api import ...`, never `from traits.has_traits import ...`).

### Type System

Typing is done through the **Traits type system**, not PEP 484 annotations —
do not add annotations to signatures or variables in traits-based code.

- Prefer `HasTraits` models over plain classes or dataclasses
- Use precise trait types; prefer `Union`/`Either` over `Any`
- Wire reactions with `@observe` decorators using extended trait names —
  never imperative `.observe()` calls
- Reuse an existing trait or Qt signal when the state already carries the
  information; don't add a parallel one
- Voltage (V) and frequency (Hz) are `Int` end-to-end, never `Float`

### Naming Conventions

- **Classes**: `PascalCase` — `DeviceViewerPlugin`, `ZoneLayerManager`
- **Interfaces**: `I`-prefix — `IDropbotControlMixinService`
- **Functions/methods**: `snake_case`, descriptive over terse —
  `capture_electrode_ids_touching`, not `capture_ids`
- **Private methods/traits**: single leading underscore
- **Constants**: `UPPER_SNAKE_CASE`, defined in the plugin's `consts.py`
- **Module logger**: always `logger = get_logger(__name__)` from
  `logger.logger_service` — never stdlib `logging.getLogger`
- Never mint a new name or constant when an existing one already expresses
  the value

### Docstrings

- Imperative mood, concise: `"""Run the application."""`
- PEP 257 plus NumPy-style `Parameters`/`Returns` sections where a signature
  genuinely needs them; skip boilerplate sections that restate the obvious
- Class attributes — traits especially — are documented with `#:` comments
  above the declaration, not in the class docstring
- Documentation should be clear and concise; a docstring that says what the
  name already says is noise

### Trait Documentation

```python
#: SOURCE OF TRUTH for the region — ids of the member electrodes.
electrode_ids = List(Str)
```

### Error Handling

- Report failures through the module logger: `logger.error(...)` for
  handled failures, `logger.exception(...)` when catching and re-raising
- User-facing errors go through `microdrop_application.dialogs.pyface_wrapper`
  dialogs — never a raw `QMessageBox`
- Never swallow an exception silently; a bare `except: pass` needs a comment
  explaining why ignoring is correct
- Mark known issues with a lowercase `# fixme:` comment carrying a GitHub
  issue reference

### String Formatting

**f-strings everywhere**, including logger calls:
`logger.info(f"Loaded device SVG {svg_path}")`. Do not use `%`-style or
`.format()` in new code.

### Readability

- Organize code into logical chunks separated by blank lines; whitespace is
  structure, not decoration. Concretely, inside a function body: a blank line
  before every `if`/`for`/`while`/`try`/`with` that follows other statements,
  a blank line after the block ends, a blank line between the setup
  assignments and the work that uses them, and one before the final
  `return`. Only two- or three-line bodies are exempt. A body with no blank
  lines is wrong even when ruff passes.
- Clean, elegant, human-readable code beats clever compression
- Comments state constraints the code cannot show — not what the next line
  does, and not the history of the change
- Match the surrounding file's idiom, comment density, and layout

### Style Exemplars

Before writing new code, pattern-match against these files — they carry the
idiom (chunking, comment density, method order) that rules alone can't:

- **MVC trio, the frontend template**:
  `portable_dropbot_status_and_controls/` `models/calibration_model.py` +
  `controllers/calibration_controller.py` + `views/calibration_view.py` —
  Qt-free `HasTraits` model, a controller whose `@observe` handlers are
  one-liners publishing to topics, a declarative module-level TraitsUI
  `View` of named groups with `enabled_when`. The `advanced_controls` trio
  is the larger sibling and shows `pyface_wrapper.confirm` for destructive
  actions.
- **Backend mixin service**:
  `dropbot_controller/services/dropbot_states_setting_mixin_service.py` —
  specific exception tuples, f-strings, no cross-plugin imports.
- **Plugin package overall**: `portable_dropbot_status_and_controls/` —
  many small files, consts-only cross-plugin imports, `#:` trait docs.

### Architecture Conventions

- **Design first**: lean on established software design principles and
  patterns — separation of concerns above all, plus the patterns the app is
  already built from (MVC, observer via Traits, dependency injection via
  Envisage services, pub/sub via Dramatiq). Reach for the fitting pattern
  before inventing structure.
- **MVC split**: Qt-free `HasTraits` models; controllers translate signals
  into model changes or published topics; views observe the model. Views are
  the volatile layer — view preferences change often — so keep business
  logic out of them entirely, and make every view instantiable standalone
  against just its model (no plugin/app scaffolding) so it can be prototyped
  and tested alone.
- **TraitsUI first**: build views with TraitsUI/Pyface abstractions
  (`View`/`Item`/`Group`, editors, Handlers); drop to raw Qt widgets only
  when TraitsUI genuinely cannot express the widget or behavior. When raw Qt
  is needed, import it through the binding shim —
  `from pyface.qt import QtCore, QtGui, QtWidgets` — never `from PySide6...`
  directly in new code (existing PySide6 imports are converted as files are
  touched, not in sweeps).
- **Decoupling**: plugins never call each other directly — communicate via
  Dramatiq pub/sub topics or the Redis app-globals hash. This is enforced
  mechanically, not just by review: `.importlinter` at the repo root
  (`import-linter`) declares an `independence` contract over every plugin
  package, allowing siblings to import only each other's `consts` module
  plus a short list of genuinely shared infrastructure documented in that
  file (`microdrop_application.helpers`/`dialogs`, the
  `pluggable_protocol_tree` extension-point API). Run it with
  `pixi run lint-microdrop-imports` from `microdrop-py/` (the task sets `cwd = "src"`; the bare
  `lint-imports` executable only works with this repo's root, `microdrop-py/src`, as the
  working directory, where `.importlinter` and the packages live) before pushing. Pre-existing violations
  are seeded as an explicit, commented `ignore_imports` debt list in
  `.importlinter` — that list may only shrink: fix the underlying coupling
  when you touch a file on it, never add a new entry to work around a
  failing check.
- **Validated publishing**: new topics publish through
  `ValidatedTopicPublisher` (`microdrop_utils/dramatiq_pub_sub_helpers.py`)
  with a Pydantic message model colocated with the topic constant in the
  owning plugin's `consts.py` — the topic and its payload schema are one
  importable contract. Raw `publish_message` is legacy, converted as call
  sites are touched.
- Every plugin has a `consts.py` with `PKG`, its topics, and
  `ACTOR_TOPIC_DICT`
- **App-globals keys**: every plugin declares the Redis app_globals keys it
  owns (writes to) as `*_KEY` string constants plus an `APP_GLOBALS_KEYS`
  list in its `consts.py` — see `device_viewer/consts.py`
  (`CHANNEL_AREAS_KEY`, `ZONES_KEY`, …) and `dropbot_preferences_ui/consts.py`
  (`VOLTAGE_FREQUENCY_RANGE_APP_GLOBALS_KEYS`, for a preferences helper that
  seeds several keys at once). Readers — including a preferences helper's own
  `app_globals.get(...)` defaults — import the owner's constant, never a
  literal string; a cross-plugin reader imports it from the owner's `consts`
  module (allowed by `.importlinter`).
- **New runtime dependency behind a UI feature**: when a feature needs a
  package the launcher environment does not have yet, never import it at
  module level unguarded. Import it lazily at the call site, catch
  `ImportError`, and call `offer_environment_update(feature, package,
  application)` from `microdrop_utils.environment_update_dialog`; when it
  returns True, retry the action once (exemplar: `image_viewer/discovery.py`
  with `_trash_experiment` in `image_viewer/controller.py`). The helper
  explains what is missing and, once the user agrees, resets the
  pixi-microdrop launcher checkout onto its default branch, pulls, re-adds
  plugins installed through Manage Plugins, runs `pixi install` for the
  running environment, and imports the package into the running app — no
  restart. Pair every such feature with a pixi-microdrop PR that pins the
  package in `[tool.pixi.dependencies]` and relocks; the guarded import
  makes merge order irrelevant.
- Styling goes through `microdrop_style/` helpers (colors, button styles,
  icon fonts)

## Filing Issues

Issue metadata is **structured data, not prose**. Set it through the GitHub
API when filing — never write "Low priority" or "blocks #123" in the body,
where no board, filter, or query can see it.

Set on every issue: **type** (`Task` / `Bug` / `Feature`), **labels** (only
ones that already exist — `gh label list`), **Priority**, **Effort**,
**assignee**, and any **sub-issue relationship** to a parent epic.

```bash
R=Blue-Ocean-Technologies-Inc/Microdrop

gh api -X PATCH repos/$R/issues/N -f type=Task

# org issue fields: Priority=34156766 (Urgent|High|Medium|Low)
#                   Effort=34156769 (High|Medium|Low)
gh api -X PUT repos/$R/issues/N/issue-field-values \
  -H "X-GitHub-Api-Version: 2026-03-10" --input - <<'EOF'
{"issue_field_values":[{"field_id":34156766,"value":"Low"},
                       {"field_id":34156769,"value":"Medium"}]}
EOF

# sub-issue link takes the database id, not the issue number
gh api -X POST repos/$R/issues/PARENT/sub_issues \
  -F sub_issue_id=$(gh api repos/$R/issues/CHILD --jq .id)
```

Discover the current fields and types with
`gh api orgs/Blue-Ocean-Technologies-Inc/issue-fields` and `.../issue-types`
rather than trusting the ids above. Quote label names containing spaces
(`--add-label "UI View"`) or the edit silently no-ops.

## Commits, PRs, and Changelog

- **Conventional Commits**, CI-enforced: `type(scope): subject` with types
  `feat`/`fix`/`refactor`/`perf`/`docs`/`ci`/`chore`/`test`; append `!` or a
  `BREAKING CHANGE:` footer for breaking changes. These messages drive
  versioning and CHANGELOG.md generation (commitizen).
- One-time per clone: `pixi run setup-hooks` (from `microdrop-py/`) installs
  the shared git hooks — commit-format enforcement, scratch-file block,
  syntax check; config in `.pre-commit-config.yaml`
- Small, single-purpose commits scoped with explicit pathspecs; never one
  bulk commit for iterative work
- Branch per issue; never commit directly to `main`
- Link the PR to its issue with a **closing keyword** (`Closes #123`, `Fixes
  #123`) rather than a bare mention — the closing reference is what moves the
  issue on the project board and closes it on merge; a prose mention leaves
  both stale
- A PR created with agent assistance must say so in its description
- `CHANGELOG.md` is generated by commitizen from the commit messages — do
  not edit it by hand

### Releases

- **This repo (the app)**: version = git tags (`.cz.toml`,
  `version_provider = "scm"`). Releases go through a release PR
  (`.github/workflows/release.yml`). Every push to `main` that adds a
  releasable commit (`feat`/`fix`/breaking) since the last `v*` tag makes
  the workflow compute the bump with commitizen, regenerate CHANGELOG.md,
  and open or update the `chore: release vX.Y.Z` PR from the `ci/release`
  branch. **Merging that PR is the release**: the workflow tags the merge
  commit `vX.Y.Z` and publishes the GitHub Release, and installs on the
  "latest release" update policy move to it at their next start. So a
  merge to `main` does not ship by itself, but it is one click from
  shipping — merge the release PR only when `main` is ready. Never run
  `cz bump` or push a release tag by hand. Commits that are not
  releasable (docs/chore/ci/test) open no release PR and appear in the
  next release's changelog.
- **heater/magnet plugin repos**: releases are fully automatic — every push
  to `main` with release-worthy conventional commits bumps, updates
  CHANGELOG.md, publishes the conda package to
  `prefix.dev/microdrop-plugins`, and tags. Non-release commits
  (docs/ci/chore/non-conventional) skip publishing.

## Key Documentation

- `README.md` — user-facing front page (getting started, architecture
  overview, plugin links, developer workflow)
- `MESSAGES.md` — complete pub/sub topic map (who sends/receives what)
- `DRAMATIQ_DOCS.md` — Dramatiq broker/encoder/actor API notes
- `docs/PROTOCOL_REPORT.md` — protocol run report: user guide, logging
  pipeline architecture, how plugins contribute report content
- `docs/ENVISAGE_TRAITS_GUIDE.md` — Envisage/Traits/TraitsUI framework guide
  + how this repo uses them
- `docs/PLUGIN_DEVELOPMENT.md` — writing, packaging and publishing a plugin
- `docs/pluggable_protocol.md` — how to build a protocol column
- `docs/DESIGN_HISTORY.md` — archived pre-development research &
  tech-selection rationale (why Envisage/Redis/Dramatiq), and the original
  protocol-tree design brief
- `user_help_plugin/resources/microdrop-architecture.html` +
  `docs/PRESENTATION-GUIDE.md` —
  self-contained architecture presentation and its slide/brand/CSS guide.
  Corrections not to revert: `electrodes_state_change` toggles state only
  (not voltage); the architecture is three-way decoupled
  (Frontend/Backend/Server); the DropBot API slides reflect the actual
  Python API.
