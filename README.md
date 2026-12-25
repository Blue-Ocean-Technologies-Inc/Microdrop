<p align="center">
  <img src="microdrop_style/icons/Microdrop_Icon.png" alt="MicroDrop icon" width="96">
</p>

<h1 align="center">MicroDrop</h1>

<p align="center">
  <a href="#disclaimer--license"><img src="https://img.shields.io/badge/status-beta-orange" alt="Beta"></a>
  <a href="https://github.com/Blue-Ocean-Technologies-Inc/Microdrop/actions/workflows/unit-tests.yml?query=branch%3Amain"><img src="https://github.com/Blue-Ocean-Technologies-Inc/Microdrop/actions/workflows/unit-tests.yml/badge.svg?branch=main" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPLv3-blue" alt="AGPLv3"></a>
  <a href="https://prefix.dev/channels/microdrop-plugins"><img src="https://img.shields.io/badge/plugins-prefix.dev%2Fmicrodrop--plugins-green" alt="Plugin channel"></a>
</p>

<p align="center">
  A modern, plugin-based control application for <b>digital microfluidics (DMF)</b> —
  drive <a href="https://sci-bots.com/products/dropbot">DropBot</a> and
  <a href="https://www.gaudi.ch/OpenDrop/">OpenDrop</a> hardware from an interactive
  device viewer, build droplet-handling protocols, and extend it all with plugins.
</p>

<p align="center">
  <img src="docs/images/microdrop_app.jpg" alt="MicroDrop running a protocol: DropBot status, protocol editor, device viewer with live camera feed, and the fluorescence and heater plugin panes with live temperature plots" width="900">
</p>

---

## Find the right guide

**Using MicroDrop in the lab?** Open **Help → Tutorials** in the app. The pages
work offline and are listed there in learning order. The links below open the
same pages from a copy of this repo. Tutorials for a Portable DropBot, an
OpenDrop or the simulated DropBot are in the menu only when MicroDrop runs with
that device.

| Section | Tutorials |
|---|---|
| Start here | [Getting Started with MicroDrop](user_help_plugin/resources/getting_started.html) · [How MicroDrop Works](user_help_plugin/resources/how_microdrop_works.html) · [Practise without a DropBot](mock_dropbot_status/resources/practise_without_dropbot.html) |
| The device | [Device Viewer](device_viewer/resources/device_viewer_basics.html) · [Device Files, Channels & Connections](device_viewer/resources/device_files.html) · [Camera & Alignment](device_viewer/resources/camera_alignment.html) · [Recording Viewer](device_viewer/resources/recording_viewer.html) · [Zones](device_viewer/resources/zones.html) |
| Protocols | [Protocol Tree](pluggable_protocol_tree/resources/protocol_tree.html) · [Protocol Files & Experiments](pluggable_protocol_tree/resources/protocol_files.html) |
| Hardware | [DropBot Status & Controls](dropbot_status_and_controls/resources/dropbot_status.html) · [Portable DropBot Status & Controls](portable_dropbot_status_and_controls/resources/portable_status.html) · [Portable Fluorescence & PMT Capture](portable_dropbot_status_and_controls/resources/portable_capture.html) · [Control a Portable DropBot from your computer](remote_join_status/docs/remote_join.html) · [OpenDrop](opendrop_status_and_controls/resources/opendrop.html) |
| Images | [Image Viewer](image_viewer/resources/image_viewer.html) · [Image Analysis](image_viewer/resources/analysis_help.html) |
| Managing the app | [Plugin Management](plugin_management/resources/plugin_management.html) · [Preferences](microdrop_application/resources/preferences.html) · [SSH & Remote Backend](ssh_controls_ui/resources/ssh_remote_backend.html) · [Notifications, News & Updates](notifications/resources/notifications.html) |
| Reference | [Shortcuts, Gamepad & Touch Assist](microdrop_application/resources/shortcuts.html) · [Help, Logs & Saved Files](user_help_plugin/resources/help_logs_storage.html) |

**Developing MicroDrop or a plugin?**

| Document | What's inside |
|---|---|
| [AGENTS.md](AGENTS.md) | Repository layout, architecture, code style, testing, releases |
| [docs/PLUGIN_DEVELOPMENT.md](docs/PLUGIN_DEVELOPMENT.md) | How to build and publish a plugin, and how plugins are installed and loaded |
| [docs/pluggable_protocol.md](docs/pluggable_protocol.md) | How to build a protocol column |
| [MESSAGES.md](MESSAGES.md) | Pub/sub topic map — who sends and receives what |
| [DRAMATIQ_DOCS.md](DRAMATIQ_DOCS.md) | How MicroDrop uses Dramatiq, and notes on its brokers, encoders and actors |
| [docs/ENVISAGE_TRAITS_GUIDE.md](docs/ENVISAGE_TRAITS_GUIDE.md) | Envisage / Traits / TraitsUI guide and how this repo uses them |
| [docs/PROTOCOL_REPORT.md](docs/PROTOCOL_REPORT.md) | The protocol run report: what it holds, how it is made, how to add to it |
| [device_viewer/README.md](device_viewer/README.md) | Developer overview of the device viewer |
| [examples/tutorials/README.md](examples/tutorials/README.md) | How to write an in-app tutorial |
| [docs/DESIGN_HISTORY.md](docs/DESIGN_HISTORY.md) | Why Envisage, Redis and Dramatiq were chosen, and early design briefs |

## Table of Contents

- [Find the right guide](#find-the-right-guide)
- [What is MicroDrop?](#what-is-microdrop)
- [Getting Started](#getting-started)
- [Running the Application](#running-the-application)
- [Remote / Distributed Operation](#remote--distributed-operation)
- [Architecture](#architecture)
- [Plugins](#plugins)
- [Developer Workflow](#developer-workflow)
- [Disclaimer & License](#disclaimer--license)

## What is MicroDrop?

MicroDrop is an open-source, plugin-based application for controlling [digital microfluidic](https://www.linkedin.com/pulse/digital-microfluidics-principles-practicalities-applications-ac4oc) devices, which are used to move tiny droplets across an electrode
array using electric fields — lab-on-a-chip for biology, chemistry, and
diagnostics. Use its interactive device viewer to actuate electrodes, create and run droplet-handling protocols, monitor compatible hardware, and add support for peripherals through installable plugins.
MicroDrop was built for **DropBot** by [Sci-Bots](https://sci-bots.com/), but also supports OpenDrop, and a simulated device for development and demonstrations.

Highlights:

- **Interactive device viewer** — click electrodes on an SVG chip layout to
  actuate them, watch droplets move with live capacitance feedback
- **Protocol editor** — compose, run, and repeat multi-step droplet
  protocols
- **Everything is a plugin** — built on the
  [Envisage](https://docs.enthought.com/envisage/) framework; peripherals
  (heater, magnet, fluorescence imaging) ship as separate installable plugins
- **Fully decoupled frontend/backend** — GUI and hardware controller talk
  over a Redis message bus, so they can run on the same machine or across a
  network
- **Cross-platform** — Windows, Linux (x86_64 and Raspberry Pi), and macOS
  (Apple Silicon)

Supported hardware:

| Platform | Description |
|---|---|
| [DropBot](https://sci-bots.com/products/dropbot) | Sci-Bots' DMF platform — full capacitance sensing, short detection, multi-channel actuation |
| Portable DropBot | Sci-Bots' portable instrument — DropBot actuation plus built-in magnet, heaters, and fluorescence (PMT) behind one backend, typically run on its Raspberry Pi touchscreen |
| [OpenDrop](https://www.gaudi.ch/OpenDrop/) | Open-source DMF platform by GaudiLabs |
| Mock device | No hardware needed — for development and demos |

## Getting Started

There are three ways to get MicroDrop running, from easiest to most manual.

### Option 1 — MicroDrop Launcher (recommended)

The [MicroDrop Launcher](https://github.com/Blue-Ocean-Technologies-Inc/microdrop-launcher)
is a standalone setup tool that bootstraps everything before any project
environment exists. Only **git** is required — pixi installs automatically.

Permanent links to the latest release:

| OS | Download |
|---|---|
| Windows x64 | [microdrop_setup.exe](https://github.com/Blue-Ocean-Technologies-Inc/microdrop-launcher/releases/latest/download/microdrop_setup.exe) |
| Linux x64 | [microdrop_setup-linux-x86_64](https://github.com/Blue-Ocean-Technologies-Inc/microdrop-launcher/releases/latest/download/microdrop_setup-linux-x86_64) |
| Linux ARM64 (Raspberry Pi) | [microdrop_setup-linux-aarch64](https://github.com/Blue-Ocean-Technologies-Inc/microdrop-launcher/releases/latest/download/microdrop_setup-linux-aarch64) |
| macOS Apple Silicon | [microdrop_setup-macos-arm64.dmg](https://github.com/Blue-Ocean-Technologies-Inc/microdrop-launcher/releases/latest/download/microdrop_setup-macos-arm64.dmg) |

The launcher operates in two stages:

1. **Setup** — installs [pixi](https://pixi.sh) if needed, clones
   pixi-microdrop with its Microdrop submodule into a chosen install
   directory, and prefetches the environment.
2. **Launcher** — a tabbed GUI to pick the launch **mode** (frontend /
   backend / dual), **device** (dropbot / portable / opendrop / mock), and
   per-group plugins; manage repo branches and git maintenance (pull / stash /
   reset); and edit server settings (Redis host/port, Dramatiq worker
   threads/timeout). It can save named **config profiles** and create desktop
   shortcuts, each launching its own profile via `--launch --profile <name>`.

Platform notes:

- **Linux:** make the download executable first (`chmod +x
  microdrop_setup-linux-x86_64`), and pick the asset matching `uname -m`
  (`x86_64` or `aarch64`) — the wrong one fails with "Exec format error".
- **macOS:** open the dmg and drag **microdrop_setup** into Applications.
  Apple Silicon only — there is no Intel build. The app is unsigned, so
  macOS blocks the first launch: approve it under System Settings → Privacy &
  Security → "Open Anyway", or run
  `xattr -d com.apple.quarantine /Applications/microdrop_setup.app`.

These download links are also available from inside the app under
**Help → Download MicroDrop Launcher**.

### Option 2 — pixi-microdrop (developers)

[pixi-microdrop](https://github.com/Blue-Ocean-Technologies-Inc/pixi-microdrop)
wraps this repo as a submodule inside a reproducible
[pixi](https://pixi.sh) environment — no manual dependency management, and the
plugin repos are cloned alongside for editable installs:

```bash
git clone --recursive https://github.com/Blue-Ocean-Technologies-Inc/pixi-microdrop
cd pixi-microdrop/microdrop-py
pixi run microdrop
```

Other useful tasks: `pixi run microdrop-frontend`, `pixi run
microdrop-backend`, `pixi run opendrop-microdrop`, `pixi run run_redis`,
`pixi run setup-hooks` (see [Developer Workflow](#developer-workflow)).

### Option 3 — Manual (conda)

Requires **Python 3.11 or later** (the environment file installs it) and a
running Redis server. On Windows, first uncomment the `ntfsutils` line in
[environment.yml](environment.yml).

```bash
conda env create -f environment.yml
conda activate microdrop
# start Redis (either works):
redis-server                              # plain terminal
python examples/start_redis_server.py     # bundled helper
```

## Running the Application

Redis must be running first (pixi runs handle this for you). The combined
launcher `examples/run_device_viewer_pluggable.py` can load any combination of
plugin layers via `--plugins`, so a single script covers full-app,
frontend-only, or backend-only runs:

```bash
# Full app — frontend + backend (the default)
python examples/run_device_viewer_pluggable.py

# Frontend (GUI) only — needs Redis + a backend running separately
python examples/run_device_viewer_pluggable.py --plugins frontend

# Backend only — persistent headless process, connects to an existing Redis
python examples/run_device_viewer_pluggable.py --plugins backend

# Any combination, with a device selection
python examples/run_device_viewer_pluggable.py --plugins backend services --device mock
```

`--plugins` accepts one or more space-separated values from `frontend`,
`backend`, and `services`, defaulting to `frontend backend`:

- **Services** (e.g. SSH controls) are trust-bound to the GUI host, so they
  load automatically with `frontend`, or on explicit `services` request.
- Selecting `frontend` runs the GUI application; a backend-only selection runs
  the persistent headless backend application.
- The **frontend host owns the Redis server**; a backend-only run instead
  connects to an already-running Redis (use this for a remote backend host).

`--device` selects the hardware target (`dropbot`, `portable`, `opendrop`, or
`mock`; default `dropbot`) and pulls in the matching device-specific plugins.

### Keyboard shortcuts

Shortcuts act while the device view has keyboard focus (click it first); F1 shows the same list inside the app.

| Keys | Action |
| --- | --- |
| **Selection** | |
| Arrows | Step the selection in that direction |
| Shift + Arrows | Grow the selection in that direction |
| Ctrl + Arrows | Shrink the selection from that direction |
| Ctrl + Shift + Arrows | Split step in that direction |
| **Routes** | |
| Alt + Arrows | Draw the route one electrode in that direction |
| Backspace | Erase the selected route's tail |
| Del | Delete the selected route |
| **Modes** | |
| Esc | Leave Pan mode or route drawing |
| D | Toggle Draw mode |
| E | Toggle Edit mode |
| A | Toggle Auto mode |
| N | Toggle Channel Edit mode |
| Space | Toggle Pan mode |
| **View** | |
| Ctrl++ / Ctrl+= | Zoom in |
| Ctrl+- | Zoom out |
| Ctrl+0 | Fit the device to the view |
| R | Rotate the device |
| Shift+R | Rotate the camera |
| **Actions** | |
| X | Clear electrode states |
| Shift+X | Clear all routes |
| F | Find liquid |
| T | Toggle realtime mode |
| Ctrl+Z | Undo |
| Ctrl+Y / Ctrl+Shift+Z | Redo |
| **Help** | |
| F1 / Ctrl+/ | Show keyboard shortcuts |

Alt + Arrows draw a route from the selected route's end, else from the last clicked or stepped electrode; Backspace drops the route's last electrode.

#### Image viewer

Keys act while the image view has keyboard focus (click the image first); F1 or Help › Image Viewer Keyboard Shortcuts shows the same list inside the app.

| Keys | Action |
| --- | --- |
| **Draw** | |
| O | Draw ellipse tool (O for oval) |
| B | Draw box tool |
| C | Draw capsule tool |
| P | Draw polygon (contour) tool |
| M | Toggle negative-mask mode |
| **Modes** | |
| E | Toggle Edit mode |
| V | Show / hide the ROI overlay |
| Esc | Put the draw tool away |
| **Images** | |
| Right / Left | Next / previous image |
| Shift+Right / Shift+Left | Next / previous experiment |
| X | Toggle excluding the shown image from analysis |
| **Actions** | |
| Ctrl+C / Ctrl+V | Copy / paste the selected ROI |
| Del | Delete the selected ROI from the shown image |
| Ctrl+Z | Undo |
| Ctrl+Y / Ctrl+Shift+Z | Redo |
| Ctrl+Return | Calculate (run the batch) |
| **View** | |
| Ctrl++ / Ctrl+= | Zoom in |
| Ctrl+- | Zoom out |
| Ctrl+0 | Fit the image to the pane |
| **Help** | |
| F1 / Ctrl+/ | Show keyboard shortcuts |

The draw keys toggle a tool like its toolbar button does; the draw and mode keys do nothing while a contour is half-traced (Enter closes it, Esc discards it).

## Remote / Distributed Operation

Because all communication flows through Redis, the GUI and the hardware
controller don't have to share a machine.

**Server side (the machine wired to the hardware):**

1. Ensure a Redis server is reachable (it can run anywhere — not necessarily
   on this machine).
2. Run the backend: `pixi run microdrop-backend`

**Client side (your local machine):**

- GUI: `pixi run microdrop-frontend`
- Headless: publish commands directly with `publish_message(message, topic)`

**Redis configuration:**

- On the Redis host: bind to the correct network adapter in `redis.conf` and
  disable protected mode if applicable, so external connections are accepted.
- On each client: copy
  [redis_settings.example.json](redis_settings.example.json) to
  `redis_settings.json` and set the host/port to the Redis server's.

## Architecture

MicroDrop is a three-layer, message-driven system — the GUI, the message bus,
and the hardware backend are fully decoupled:

```mermaid
flowchart LR
    subgraph FE["Frontend — PySide6 GUI"]
        DV["Device Viewer<br/>(SVG electrode layout)"]
        PG["Protocol Editor"]
        DP["Status & Controls<br/>dock panes"]
    end
    subgraph BUS["Message Bus"]
        R[("Redis + Dramatiq<br/>MQTT-style topics")]
    end
    subgraph BE["Backend — Hardware"]
        DC["Device Controllers<br/>(DropBot / OpenDrop / peripherals)"]
        HW[["USB serial RPC<br/>→ firmware"]]
    end
    FE <--> R
    R <--> DC
    DC <--> HW
```

A click on an electrode publishes a state-change message; Redis routes it to a
backend worker, which translates it into a serial RPC call to the firmware;
capacitance feedback flows back the same way to update the GUI. Plugins never
call each other directly — every interaction is a published message.

**Want the full tour?** The interactive
[**MicroDrop Architecture presentation**](user_help_plugin/resources/microdrop-architecture.html)
walks through the three-layer design, the plugin system, the message bus, and
the DropBot API with diagrams and code examples. It's also available inside
the app under **Help → About MicroDrop...**, or
[viewable in your browser](https://raw.githack.com/Blue-Ocean-Technologies-Inc/Microdrop/main/user_help_plugin/resources/microdrop-architecture.html).

The deeper reference documents are listed under
[Find the right guide](#find-the-right-guide).

## Plugins

Every major feature is an Envisage plugin — the device viewer, protocol
editor, status panes, and hardware controllers alike. Optional plugins are
installed, updated, turned on and off, and removed in **Tools → Manage
Plugins…**. Most changes take effect at once; MicroDrop says when one needs a
relaunch.

Peripheral plugins live in their own repos and are published as conda packages
to [prefix.dev/microdrop-plugins](https://prefix.dev/channels/microdrop-plugins):

| Plugin | Repo | What it does |
|---|---|---|
| Heater | [heater-microdrop-plugin-py](https://github.com/Blue-Ocean-Technologies-Inc/heater-microdrop-plugin-py) | Multi-channel heater/TEC control with PID loops, live telemetry plots, sensor configuration, and firmware upload |
| Magnet | [magnet-microdrop-plugin-py](https://github.com/Blue-Ocean-Technologies-Inc/magnet-microdrop-plugin-py) | Magnet engage/disengage control for bead-based protocols |
| Fluorescence | [fluorescence-microdrop-plugin-py](https://github.com/Blue-Ocean-Technologies-Inc/fluorescence-microdrop-plugin-py) | Fluorescence imaging & measurement (ZWO ASI camera + illumination board) |

Want to write your own? Start with
[docs/PLUGIN_DEVELOPMENT.md](docs/PLUGIN_DEVELOPMENT.md); to add a column to
the protocol tree, see [docs/pluggable_protocol.md](docs/pluggable_protocol.md).

## Developer Workflow

### Commit messages (Conventional Commits)

Every commit message must follow the
[Conventional Commits](https://www.conventionalcommits.org/) format — a CI
check ([conventional-commits.yml](.github/workflows/conventional-commits.yml))
runs `cz check` on every PR commit, so non-conforming messages block the
merge. The format matters because releases are derived from it: commitizen
reads the commit history to compute the next version number and generate the
changelog (see [Releases](#releases--changelogmd) below).

```
type(scope): subject

optional body explaining why and what

optional footer (e.g. BREAKING CHANGE: ...)
```

- **Types:** `feat` (new feature → minor bump), `fix` (bug fix → patch bump),
  `refactor`, `perf`, `docs`, `ci`, `chore`, `test`.
- **Scope** is optional but encouraged — use the plugin/package name, e.g.
  `feat(device_viewer): add electrode search`.
- **Breaking changes:** append `!` after the type/scope
  (`feat(api)!: drop legacy topics`) or add a `BREAKING CHANGE:` footer →
  major bump.
- Keep the subject imperative and ~50 characters; put the why/what in the
  body.

Examples:

```
feat(dropbot_controller): add short-detection retry
fix(protocol_grid): preserve step order on paste
docs: add developer workflow section to README
chore: release v1.1.0
```

### Git hooks (setup once per clone)

The repo ships a [pre-commit](https://pre-commit.com/) config
([.pre-commit-config.yaml](.pre-commit-config.yaml)) that enforces the commit
format locally and runs sanity checks on staged files.

**Via [pixi-microdrop](https://github.com/Blue-Ocean-Technologies-Inc/pixi-microdrop)**
(one command, run from the outer `microdrop-py/` directory — installs the
hooks into this repo **and** the heater / magnet / fluorescence plugin
clones):

```bash
pixi run setup-hooks
```

**Without pixi**, install `pre-commit` yourself (e.g. `pipx install
pre-commit`) and run once inside each repo clone:

```bash
pre-commit install --hook-type commit-msg --hook-type pre-commit
```

The hooks that run on every `git commit`:

| Hook | What it does |
|---|---|
| `commitizen` (commit-msg) | Rejects the commit if the message isn't valid Conventional Commits — the local mirror of the CI gate |
| `check-ast` | Staged `.py` files must parse (catches syntax errors before they land) |
| `check-merge-conflict` | Blocks files containing leftover merge-conflict markers |
| `check-added-large-files` | Blocks added files larger than 1500 KB |
| `ruff-check` | Lints staged Python files and sorts their imports, fixing what it can |
| `ruff-format` | Formats staged Python files |
| `insert-license` | Adds the copyright header to `.py` files that lack it |
| `stamp-import-sections` | Adds or corrects the import-section comments (`# Local imports.`, …) |
| `forbid-scratch-files` | Blocks scratch/artifact paths (`__pycache__/`, `.pixi/`, …) from ever being committed |
| `forbid-local-agent-docs` | Blocks `docs/superpowers/` and `docs/plans/`, which stay local |
| `import-linter` | Plugins may import only each other's `consts` and the shared packages listed in `.importlinter` |
| `check-package-inits` | Every package directory must have an `__init__.py` |
| `file-length-ratchet` | Checks that Python files over 500 lines do not grow past their recorded length |

A hook that fixes a file also stops the commit: stage the fixed file and commit
again.

Tips: `pre-commit run --all-files` runs the file hooks over the whole repo. A
failed hook aborts the commit — fix the issue (or the message) and retry. In a
genuine emergency a hook can be bypassed with `git commit --no-verify`, but
the CI check will still fail the PR, so fix the message instead.

If you prefer to be prompted instead of writing the message yourself,
commitizen can compose a conforming message interactively:

```bash
# via pixi-microdrop (no install needed)
pixi exec --spec "commitizen>=4,<5" -- cz commit

# without pixi (after `pipx install "commitizen>=4,<5"`)
cz commit
```

### Releases & CHANGELOG.md

[CHANGELOG.md](CHANGELOG.md) is **generated, never hand-edited**. Commitizen
(configured in [.cz.toml](.cz.toml)) builds it from the Conventional Commit
history:

- The version lives in **git tags only** (`version_provider = "scm"`, tags
  formatted `vX.Y.Z`) — there is no version string in the source to bump.
- The bump follows the commits since the last `v*` tag (`feat` → minor, `fix` →
  patch, `BREAKING CHANGE`/`!` → major), and CHANGELOG.md groups them by type
  (Feat / Fix / Refactor / …).
- Commit **scopes** become the bold prefixes in changelog entries
  (e.g. `- **plugin-management**: full Manage Plugins window`), which is why
  meaningful scopes are worth writing.

Releases go through a release PR
([release.yml](.github/workflows/release.yml)). Every push to `main` that adds a
releasable commit (`feat`/`fix`/breaking) since the last `v*` tag makes the
workflow compute the bump with commitizen, regenerate CHANGELOG.md, and open or
update the `chore: release vX.Y.Z` PR from the `ci/release` branch. **Merging
that PR is the release**: the workflow tags the merge commit `vX.Y.Z` and
publishes the GitHub Release, and installs on the "latest release" update policy
move to it at their next start. So a merge to `main` does not ship by itself, but
it is one click from shipping — merge the release PR only when `main` is ready.
Never run `cz bump` or push a release tag by hand. Commits that are not
releasable (docs/chore/ci/test) open no release PR and appear in the next
release's changelog.

The **plugin repos** (heater / magnet / fluorescence) release fully
automatically: every push to `main` containing release-worthy conventional
commits bumps the version, regenerates their CHANGELOG.md, publishes the
conda package to `prefix.dev/microdrop-plugins`, and tags — no manual
`cz bump` needed there.

## Disclaimer & License

MicroDrop is an open-source software platform currently in **beta**, provided
for testing and evaluation purposes. It is under active development and may
contain bugs, errors, or unexpected behaviour. Users are responsible for
validating the software in their own workflows and for maintaining
appropriate data backups before, during, and after use.

This software is provided under the
[GNU Affero General Public License v3 (AGPLv3)](LICENSE), without any
warranty. Use at your own risk.
