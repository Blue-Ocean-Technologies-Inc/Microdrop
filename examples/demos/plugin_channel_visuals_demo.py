# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Standalone visual prototype launcher for the redesigned plugin dialogs.

Opens a compact launcher window with one button per dialog (Browse Plugins,
Add Channel, Manage Plugins on the Installed Packages tab, Plugin Updates) plus
a button to trigger a 5-second fake background job. Uses fake data and fake
workers throughout — never invokes pixi or the network.

Run::

    python -m examples.demos.plugin_channel_visuals_demo
    python -m examples.demos.plugin_channel_visuals_demo --auto-quit 8
"""

# Standard library imports.
import argparse
import sys
import time

# Enthought library imports.
from pyface.qt import QtCore, QtWidgets
from traits.api import Bool, Button, Enum, HasTraits, Instance, Str, observe
from traitsui.api import CustomEditor, HGroup, Item, Label, UItem, VGroup, View

# Microdrop package imports.
from microdrop_application.touch_mode.controller import TouchModeController
from microdrop_application.touch_mode.help_controls import make_help_toggle_button
from plugin_management.add_channel_dialog import make_add_channel_view
from plugin_management.browse_channels_model import (
    BrowseChannelsModel,
    ChannelUrlEntry,
)
from plugin_management.browse_controller import BrowseChannelsController
from plugin_management.browse_model import BrowsePluginsModel
from plugin_management.browse_view import make_browse_view
from plugin_management.consts import (
    INSTALLED_STATE_CURRENT,
    INSTALLED_STATE_OFFLINE,
    INSTALLED_STATE_SIGN_IN_REQUIRED,
    INSTALLED_STATE_UNKNOWN_SOURCE,
    INSTALLED_STATE_UPGRADE_AVAILABLE,
    PLUGIN_CHANNEL_URL,
)
from plugin_management.dialog_styles import (
    muted_label_css,
    outlined_button_css,
    primary_button_css,
    section_title_css,
)
from plugin_management.dialog_touch_theme import attach_dialog_touch_theme
from plugin_management.job_runner import PluginJobRunner
from plugin_management.jobs_model import PluginJobsModel
from plugin_management.manage_controller import ManagePluginsController
from plugin_management.manage_model import (
    GroupRow,
    InstalledPackageRow,
    ManagePluginsModel,
)
from plugin_management.manage_view import manage_plugins_view
from plugin_management.update_controller import UpdateDialogHandler
from plugin_management.update_model import UpdateDialogModel, UpdateReport
from plugin_management.update_view import make_update_view

# Microdrop style imports.
from microdrop_style.fonts.fontnames import ICON_FONT_FAMILY
from microdrop_style.helpers import apply_color_scheme, style_app
from microdrop_style.icons import icons as icon_consts

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

_LAB_TOOLS_URL = "https://prefix.dev/acme/lab-tools"
_RESEARCH_URL = "https://prefix.dev/acme/research"
_PARTNER_URL = "https://prefix.dev/acme/partner"
_BETA_URL = "https://prefix.dev/acme/beta"
_FIELD_KIT_URL = "https://prefix.dev/acme/field-kit"

_DEMO_INSTALLED_DISTS = {
    "heater-microdrop-plugin": "2.0.0",
    "magnet-microdrop-plugin": "1.4.0",
    "syringe-pump-plugin": "0.9.0",
    "plate-reader-plugin": "1.2.0",
    "camera-optics-plugin": "3.0.0",
    "field-calibration": "0.4.2",
    "legacy-valve-driver": "1.0.0",
}

_DEMO_INSTALLED_CHANNELS = {
    "heater-microdrop-plugin": PLUGIN_CHANNEL_URL,
    "magnet-microdrop-plugin": PLUGIN_CHANNEL_URL,
    "syringe-pump-plugin": _LAB_TOOLS_URL,
    "plate-reader-plugin": _LAB_TOOLS_URL,
    "camera-optics-plugin": _RESEARCH_URL,
    "field-calibration": _FIELD_KIT_URL,
}


def _pkg(name, version, channel_url, *, size_kb=142, depends=None):
    """Build a realistic conda-index package dict for fake channel tabs."""
    fn = f"{name}-{version}-py_0.conda"

    return {
        "name": name,
        "version": version,
        "build": "py_0",
        "subdir": "noarch",
        "noarch": "python",
        "size": int(size_kb * 1024),
        "timestamp": 1764000000000,
        "fn": fn,
        "url": f"{channel_url}/noarch/{fn}",
        "md5": "d41d8cd98f00b204e9800998ecf8427e",
        "sha256": ("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
        "depends": list(depends or ["python >=3.12", "traits >=6.4"]),
    }


def _public_packages():
    return [
        _pkg(
            "heater-microdrop-plugin",
            "2.1.0",
            PLUGIN_CHANNEL_URL,
            size_kb=218,
            depends=["python >=3.12", "numpy >=1.26", "traits >=6.4"],
        ),
        _pkg(
            "heater-microdrop-plugin",
            "2.0.0",
            PLUGIN_CHANNEL_URL,
            size_kb=204,
            depends=["python >=3.11", "traits >=6.4"],
        ),
        _pkg("magnet-microdrop-plugin", "1.4.0", PLUGIN_CHANNEL_URL, size_kb=164),
        _pkg("magnet-microdrop-plugin", "1.3.0", PLUGIN_CHANNEL_URL, size_kb=158),
        _pkg("fluorescence-plugin", "0.8.2", PLUGIN_CHANNEL_URL, size_kb=312),
        _pkg("droplet-tracker", "1.1.0", PLUGIN_CHANNEL_URL, size_kb=486),
        _pkg("impedance-monitor", "0.5.0", PLUGIN_CHANNEL_URL, size_kb=195),
        _pkg("protocol-exporter", "2.0.1", PLUGIN_CHANNEL_URL, size_kb=98),
    ]


def _lab_tools_packages():
    return [
        _pkg("syringe-pump-plugin", "1.0.0", _LAB_TOOLS_URL, size_kb=178),
        _pkg("syringe-pump-plugin", "0.9.0", _LAB_TOOLS_URL, size_kb=172),
        _pkg("plate-reader-plugin", "1.2.0", _LAB_TOOLS_URL, size_kb=245),
        _pkg("temp-logger", "0.4.1", _LAB_TOOLS_URL, size_kb=114),
        _pkg("valve-array", "1.3.0", _LAB_TOOLS_URL, size_kb=204),
    ]


def _research_packages():
    return [
        _pkg("camera-optics-plugin", "3.1.0", _RESEARCH_URL, size_kb=512),
        _pkg("camera-optics-plugin", "3.0.0", _RESEARCH_URL, size_kb=498),
        _pkg("spectral-analyzer", "0.3.0", _RESEARCH_URL, size_kb=384),
    ]


def _partner_packages():
    return [
        _pkg(
            "assay-sequencer",
            "1.5.0",
            _PARTNER_URL,
            size_kb=326,
            depends=["python >=3.12", "scipy >=1.12"],
        ),
        _pkg("barcode-scanner", "0.7.1", _PARTNER_URL, size_kb=154),
    ]


def _field_kit_packages():
    return [
        _pkg("field-calibration", "0.4.2", _FIELD_KIT_URL, size_kb=132),
        _pkg("battery-telemetry", "0.2.0", _FIELD_KIT_URL, size_kb=88),
    ]


class DemoJobRunner(PluginJobRunner):
    """Runs 5-second fake background jobs instead of pixi."""

    def run_fake_job(self, description, duration_s=5.0):
        """Submit a fake job on ``self.jobs`` so busy states can be observed."""
        return self.jobs.submit(description, lambda: time.sleep(duration_s))

    def submit_install(
        self, name, version, channel_url, *, work, on_relaunch_needed=None
    ):
        return self.run_fake_job(f"Installing {name} {version}…")

    def submit_install_version(
        self,
        label,
        dist_name,
        manifest_name,
        version,
        channel_url,
        *,
        work,
        on_relaunch_needed=None,
    ):
        return self.run_fake_job(f"Installing {label} {version}…")

    def submit_upgrade(
        self,
        label,
        dist_name,
        manifest_name,
        target_version,
        channel_url,
        *,
        work,
        on_relaunch_needed=None,
    ):
        return self.run_fake_job(f"Upgrading {label} to {target_version}…")

    def submit_uninstall(
        self,
        label,
        dist_name,
        manifest_name,
        *,
        work,
        captured_modules=None,
        on_relaunch_needed=None,
    ):
        return self.run_fake_job(f"Removing {label}…")

    def submit_bulk_update(self, updates, *, work, on_relaunch_needed=None):
        return self.run_fake_job(f"Updating {len(updates)} plugins…")

    def submit_channel_cleanup(self, preferences, *, post_cleanup=None):
        return self.run_fake_job("Cleaning up removed channel…", duration_s=1.5)


class DemoBrowseTab(BrowsePluginsModel):
    """Fake channel tab that never touches pixi or the network."""

    def __init__(self, fake_packages=None, stale_result=False, **traits):
        super().__init__(**traits)
        self._fake_packages = list(fake_packages or [])
        self._stale_result = stale_result

    def _read_installed_state(self):
        return dict(_DEMO_INSTALLED_DISTS), dict(_DEMO_INSTALLED_CHANNELS)

    def fetch_data(self):
        time.sleep(0.4)

        return list(self._fake_packages), self._stale_result

    def do_sign_in(self, token):
        time.sleep(0.8)

        return list(self._fake_packages), False

    def do_sign_in_with_browser(self, *, cancel=None):
        for _ in range(12):
            if cancel is not None and cancel.cancelled:
                return None

            time.sleep(0.1)

        return list(self._fake_packages), False

    def do_sign_out(self):
        time.sleep(0.4)

        return list(self._fake_packages), False


class DemoBrowseChannelsModel(BrowseChannelsModel):
    """Pre-populated tabbed Browse model covering all six channel states:
    public, access-unknown, restricted, signed-in, offline-with-cache, and
    not-found."""

    def _tabs_default(self):
        public_tab = DemoBrowseTab(
            fake_packages=_public_packages(),
            channel_url=PLUGIN_CHANNEL_URL,
            tab_label="MicroDrop",
            removable=False,
        )
        public_tab.set_packages(_public_packages(), stale=False)

        lab_tab = DemoBrowseTab(
            fake_packages=_lab_tools_packages(),
            channel_url=_LAB_TOOLS_URL,
            tab_label="Lab Tools",
            removable=True,
        )
        lab_tab.set_packages(_lab_tools_packages(), stale=False)

        research_tab = DemoBrowseTab(
            fake_packages=_research_packages(),
            channel_url=_RESEARCH_URL,
            tab_label="Research",
            removable=True,
        )
        research_tab.show_access_error()

        partner_tab = DemoBrowseTab(
            fake_packages=_partner_packages(),
            channel_url=_PARTNER_URL,
            tab_label="Partner",
            removable=True,
            authenticated=True,
        )
        partner_tab.set_packages(_partner_packages(), stale=False)

        field_tab = DemoBrowseTab(
            fake_packages=_field_kit_packages(),
            stale_result=True,
            channel_url=_FIELD_KIT_URL,
            tab_label="Field Kit",
            removable=True,
        )
        field_tab.set_packages(_field_kit_packages(), stale=True)

        beta_tab = DemoBrowseTab(
            fake_packages=[],
            channel_url=_BETA_URL,
            tab_label="Beta",
            removable=True,
        )
        beta_tab.show_not_found("HTTP 404 Not Found for https://prefix.dev/acme/beta")

        return [public_tab, lab_tab, research_tab, partner_tab, field_tab, beta_tab]

    def _added_channel_urls(self):
        return [
            _LAB_TOOLS_URL,
            _RESEARCH_URL,
            _PARTNER_URL,
            _FIELD_KIT_URL,
            _BETA_URL,
        ]

    def add_channel(self, url):
        new_tab = DemoBrowseTab(
            fake_packages=[],
            channel_url=url,
            tab_label=url.rsplit("/", 1)[-1],
            removable=True,
        )
        self.tabs.append(new_tab)
        self.selected_tab = new_tab

        return new_tab

    def channel_in_use(self, channel_url):
        return channel_url in _DEMO_INSTALLED_CHANNELS.values()

    def remove_channel(self, tab, *, remove_from_manifest=True):
        if tab in self.tabs:
            self.tabs.remove(tab)

        if self.tabs:
            self.selected_tab = self.tabs[0]


class DemoManagePluginsModel(ManagePluginsModel):
    """Fake Manage Plugins model covering all five installed-row states."""

    def _build_rows(self):
        return [
            GroupRow(name="heater_ui", label="Heater controls", enabled=True),
            GroupRow(name="magnet_ui", label="Magnet / Z-Stage", enabled=True),
            GroupRow(
                name="camera_optics",
                label="Camera optics",
                enabled=True,
                locked=True,
                channel_url=_RESEARCH_URL,
                lock_tooltip="Sign in to research on prefix.dev to use this plugin.",
            ),
        ]

    def lock_private_host(self, host):
        """Simulate signing out of ``host``: lock private-channel rows while
        preserving every group's saved enabled checkbox state."""
        clean_host = (host or "").strip().lower()

        for row in self.rows:
            if row.channel_url and clean_host in row.channel_url.lower():
                row.locked = True
                row.lock_tooltip = (
                    f"Sign in to {row.channel_url.rsplit('/', 1)[-1]} on "
                    f"{clean_host} to use this plugin."
                )

        for row in self.installed_rows:
            if (
                row.channel_url
                and row.channel_url != PLUGIN_CHANNEL_URL
                and clean_host in row.channel_url.lower()
            ):
                row.locked = True
                row.check_state = INSTALLED_STATE_SIGN_IN_REQUIRED
                row.lock_tooltip = (
                    f"Sign in to {row.channel_url.rsplit('/', 1)[-1]} on "
                    f"{clean_host} to use this plugin."
                )

        self._update_installed_details(None)

    def traits_init(self):
        super().traits_init()
        self.installed_rows = self._demo_installed_rows()

    def _demo_installed_rows(self):
        return [
            InstalledPackageRow(
                name="heater-microdrop-plugin",
                dist_name="heater-microdrop-plugin",
                label="Heater",
                manifest_name="heater",
                group_names=["heater_ui"],
                version="2.0.0",
                available_versions=["2.1.0", "2.0.0", "1.9.0"],
                channel_url=PLUGIN_CHANNEL_URL,
                check_state=INSTALLED_STATE_UPGRADE_AVAILABLE,
                doc_url="https://github.com/Blue-Ocean-Technologies-Inc/Microdrop",
                busy=self.busy,
            ),
            InstalledPackageRow(
                name="magnet-microdrop-plugin",
                dist_name="magnet-microdrop-plugin",
                label="Magnet",
                manifest_name="magnet",
                group_names=["magnet_ui"],
                version="1.4.0",
                available_versions=["1.4.0", "1.3.0"],
                channel_url=PLUGIN_CHANNEL_URL,
                check_state=INSTALLED_STATE_CURRENT,
                doc_url="https://github.com/Blue-Ocean-Technologies-Inc/Microdrop",
                busy=self.busy,
            ),
            InstalledPackageRow(
                name="camera-optics-plugin",
                dist_name="camera-optics-plugin",
                label="Camera Optics",
                manifest_name="camera_optics",
                group_names=["camera_optics"],
                version="3.0.0",
                available_versions=["3.0.0"],
                channel_url=_RESEARCH_URL,
                check_state=INSTALLED_STATE_SIGN_IN_REQUIRED,
                locked=True,
                lock_tooltip="Sign in to research on prefix.dev to use this plugin.",
                busy=self.busy,
            ),
            InstalledPackageRow(
                name="field-calibration",
                dist_name="field-calibration",
                label="Field Calibration",
                manifest_name="field_calibration",
                group_names=["field_calibration"],
                version="0.4.2",
                available_versions=["0.4.2"],
                channel_url=_FIELD_KIT_URL,
                check_state=INSTALLED_STATE_OFFLINE,
                busy=self.busy,
            ),
            InstalledPackageRow(
                name="legacy-valve-driver",
                dist_name="legacy-valve-driver",
                label="Legacy Valve Driver",
                manifest_name="legacy_valve",
                group_names=["legacy_valve"],
                version="1.0.0",
                available_versions=["1.0.0"],
                channel_url="",
                check_state=INSTALLED_STATE_UNKNOWN_SOURCE,
                busy=self.busy,
            ),
        ]

    def apply(self):
        logger.info(f"[demo] apply groups: {self.desired()}")

    def refresh(self):
        pass

    def installed_plugins(self):
        return [
            (r.manifest_name, r.label, r.dist_name, list(r.group_names))
            for r in self.installed_rows
        ]

    def removable_plugin_dependencies(self, dist_name):
        return {}

    def do_search_channel_with_status(self):
        time.sleep(0.5)
        by_channel = {
            PLUGIN_CHANNEL_URL: _public_packages(),
            _LAB_TOOLS_URL: _lab_tools_packages(),
            _RESEARCH_URL: [],
            _FIELD_KIT_URL: _field_kit_packages(),
        }
        states = {
            _RESEARCH_URL: INSTALLED_STATE_SIGN_IN_REQUIRED,
            _FIELD_KIT_URL: INSTALLED_STATE_OFFLINE,
        }

        return by_channel, states


class DemoManageController(ManagePluginsController):
    """Opens directly on the Installed Packages tab and routes Browse to demo."""

    def __init__(self, open_browse=None, **traits):
        super().__init__(auto_load_installed=False, **traits)
        self._open_browse = open_browse

    def init(self, info):
        ok = super().init(info)
        control = getattr(info.ui, "control", None)

        if control is not None:
            tabs = control.findChildren(QtWidgets.QTabWidget)

            if tabs:
                tabs[0].setCurrentIndex(1)

        return ok

    def _open_browse_for_channel(self, channel_url=""):
        if self._open_browse is not None:
            self._open_browse(channel_url=channel_url)


def _demo_update_report():
    return UpdateReport(
        updates=[
            ("heater-microdrop-plugin", "2.0.0", "2.1.0"),
            ("syringe-pump-plugin", "0.9.0", "1.0.0"),
        ],
        update_channels={
            "heater-microdrop-plugin": PLUGIN_CHANNEL_URL,
            "syringe-pump-plugin": _LAB_TOOLS_URL,
        },
        failed_channels=[("Research", True)],
        failed_channel_urls={"Research": _RESEARCH_URL},
    )


class DemoLauncher(HasTraits):
    """Small launcher window with Touch/Theme/Help controls and one button per
    redesigned plugin dialog."""

    touch_mode = Bool(False)
    color_scheme = Enum("light", "dark")

    jobs = Instance(PluginJobsModel)
    runner = Instance(DemoJobRunner)
    _touch_controller = Instance(TouchModeController, ())

    open_browse = Button("Browse Plugins")
    open_add_channel = Button("Add Channel")
    open_manage = Button("Manage Plugins (Installed Packages)")
    open_updates = Button("Plugin Updates")
    run_busy_job = Button("Run 5s fake job")
    sign_out_private = Button("Sign out of prefix.dev (lock private)")
    busy_status = Str("Idle — click 'Run 5s fake job' to preview busy states.")
    _manage_model = Instance(DemoManagePluginsModel)

    def _jobs_default(self):
        return PluginJobsModel()

    def _runner_default(self):
        return DemoJobRunner(jobs=self.jobs)

    @observe("touch_mode")
    def _on_touch_mode_changed(self, event):
        self._touch_controller.enabled = self.touch_mode

    @observe("color_scheme")
    def _on_color_scheme_changed(self, event):
        apply_color_scheme(self.color_scheme)

    @observe("jobs:busy,jobs:status_text")
    def _sync_busy_status(self, event):
        if self.jobs.busy:
            self.busy_status = self.jobs.status_text or "Working…"
        else:
            self.busy_status = "Idle — click 'Run 5s fake job' to preview busy states."

    def launch_browse(self, *, channel_url="", kind="live"):
        model = DemoBrowseChannelsModel(jobs=self.jobs)

        if channel_url:
            model.select_channel(channel_url)

        controller = BrowseChannelsController(
            model=model,
            job_runner=self.runner,
            on_credentials_changed=self._on_demo_credentials_changed,
        )

        return controller.edit_traits(view=make_browse_view(), kind=kind)

    def launch_add_channel(self, *, kind="live"):
        entry = ChannelUrlEntry(
            existing_urls=[
                _LAB_TOOLS_URL,
                _RESEARCH_URL,
                _PARTNER_URL,
                _BETA_URL,
                _FIELD_KIT_URL,
            ],
        )

        return entry.edit_traits(view=make_add_channel_view(), kind=kind)

    def launch_manage(self, *, kind="live"):
        model = DemoManagePluginsModel(jobs=self.jobs)
        self._manage_model = model
        controller = DemoManageController(
            model=model,
            job_runner=self.runner,
            open_browse=lambda channel_url="": self.launch_browse(
                channel_url=channel_url
            ),
        )

        return model.edit_traits(
            view=manage_plugins_view, handler=controller, kind=kind
        )

    def launch_updates(self, *, kind="live"):
        report = _demo_update_report()
        model = UpdateDialogModel(report=report, jobs=self.jobs)
        handler = UpdateDialogHandler(
            job_runner=self.runner,
            on_sign_in=lambda row: self.launch_browse(channel_url=row.channel_url),
        )

        return model.edit_traits(
            view=make_update_view(len(report.updates)), handler=handler, kind=kind
        )

    @observe("open_browse")
    def _on_open_browse(self, event):
        self.launch_browse()

    @observe("open_add_channel")
    def _on_open_add_channel(self, event):
        self.launch_add_channel()

    @observe("open_manage")
    def _on_open_manage(self, event):
        self.launch_manage()

    @observe("open_updates")
    def _on_open_updates(self, event):
        self.launch_updates()

    @observe("run_busy_job")
    def _on_run_busy_job(self, event):
        self.runner.run_fake_job("Installing heater-microdrop-plugin 2.1.0…")

    @observe("sign_out_private")
    def _on_sign_out_private(self, event):
        self._on_demo_credentials_changed("prefix.dev", signed_out=True)

    def _on_demo_credentials_changed(self, host, *, signed_out):
        if signed_out and self._manage_model is not None:
            self._manage_model.lock_private_host(host)
            self.busy_status = f"Private plugins locked · Signed out of {host}."


def _launcher_view():
    switches_group = HGroup(
        Item("touch_mode", label="Touch mode"),
        Item("color_scheme", label="Theme"),
        Item(
            "_touch_controller",
            show_label=False,
            editor=CustomEditor(lambda parent, editor: make_help_toggle_button()),
        ),
    )

    return View(
        VGroup(
            Label("Plugin Dialog Visuals Demo", style_sheet=section_title_css()),
            Label(
                "Opens each redesigned dialog with fake data (no pixi, no network).",
                style_sheet=muted_label_css(),
            ),
            switches_group,
            UItem("open_browse", style_sheet=primary_button_css()),
            UItem("open_add_channel", style_sheet=outlined_button_css()),
            UItem("open_manage", style_sheet=outlined_button_css()),
            UItem("open_updates", style_sheet=outlined_button_css()),
            HGroup(UItem("run_busy_job", style_sheet=outlined_button_css())),
            HGroup(UItem("sign_out_private", style_sheet=outlined_button_css())),
            UItem("busy_status", style="readonly", style_sheet=muted_label_css()),
        ),
        title="Plugin Visuals Demo",
        width=400,
        resizable=True,
    )


_KNOWN_ICON_LIGATURES = {
    value
    for name, value in vars(icon_consts).items()
    if name.startswith("ICON_") and isinstance(value, str) and value
}


def _self_check_dialog(dialog_name, ui, totals):
    """Verify icon labels use the icon font and glyph buttons have tooltips
    and accessible names."""
    control = getattr(ui, "control", None)

    if control is None:
        return

    totals["dialogs"] += 1

    for label in control.findChildren(QtWidgets.QLabel):
        text = label.text().strip()

        if text not in _KNOWN_ICON_LIGATURES:
            continue

        label.ensurePolished()
        totals["icon_labels"] += 1

        if label.font().family() != ICON_FONT_FAMILY:
            totals["failures"].append(
                f"{dialog_name}: QLabel({text!r}) font={label.font().family()!r}"
            )

    for btn in control.findChildren(QtWidgets.QAbstractButton):
        text = btn.text().strip()

        if text not in _KNOWN_ICON_LIGATURES and not btn.property(
            "_plugin_glyph_button"
        ):
            continue

        totals["glyph_buttons"] += 1
        tip = btn.toolTip().strip()
        a11y = btn.accessibleName().strip()

        if not tip or not a11y:
            totals["failures"].append(
                f"{dialog_name}: glyph button({text!r}) tip={tip!r} a11y={a11y!r}"
            )


def _self_check_locked_groups(dialog_name, ui, totals):
    """Verify a locked group's Enabled cell shows the crossed-out glyph, never
    a checkbox state."""
    control = getattr(ui, "control", None)

    if control is None:
        return

    display = QtCore.Qt.ItemDataRole.DisplayRole
    user = QtCore.Qt.ItemDataRole.UserRole
    checked = 0

    for table in control.findChildren(QtWidgets.QTableView):
        model = table.model()

        if model is None:
            continue

        horizontal = QtCore.Qt.Orientation.Horizontal
        enabled_column = next(
            (
                col
                for col in range(model.columnCount())
                if model.headerData(col, horizontal, display) == "Enabled"
            ),
            None,
        )

        if enabled_column is None:
            continue

        for row in range(model.rowCount()):
            group = model.data(model.index(row, 0), user)

            if not getattr(group, "locked", False):
                continue

            checked += 1
            text = model.data(model.index(row, enabled_column), display)

            if text != icon_consts.ICON_BLOCK:
                totals["failures"].append(
                    f"{dialog_name}: locked group {group.label!r} cell={text!r}"
                )

    if not checked:
        totals["failures"].append(f"{dialog_name}: no locked group row found")


def _run_auto_quit_tour(app, launcher, launcher_ui, seconds, self_check=False):
    """Open every dialog in turn, flip touch mode and theme live while dialogs
    are open, cycle Browse tabs, and exit within ``seconds``."""
    opened = []
    totals = {"dialogs": 0, "icon_labels": 0, "glyph_buttons": 0, "failures": []}
    step_ms = max(250, int((seconds * 1000) / 9))

    def close_opened():
        while opened:
            ui = opened.pop()

            if ui is not None:
                ui.dispose()

    def step_browse():
        print("[demo] opening Browse Plugins")
        ui = launcher.launch_browse(kind="live")
        opened.append(ui)
        model = ui.handler.model

        for tab in model.tabs:
            model.selected_tab = tab

        if self_check:
            _self_check_dialog("Browse", ui, totals)

    def step_touch_on():
        print("[demo] enabling touch mode live")
        launcher.touch_mode = True

    def step_dark_theme():
        print("[demo] switching to dark theme live")
        launcher.color_scheme = "dark"

    def step_add():
        close_opened()
        print("[demo] opening Add Channel")
        ui = launcher.launch_add_channel(kind="live")
        opened.append(ui)

        if self_check:
            _self_check_dialog("Add Channel", ui, totals)

    def step_manage():
        close_opened()
        print("[demo] opening Manage Plugins (Installed Packages)")
        ui = launcher.launch_manage(kind="live")
        opened.append(ui)

        if self_check:
            _self_check_dialog("Manage", ui, totals)
            _self_check_locked_groups("Manage", ui, totals)

    def step_updates():
        close_opened()
        print("[demo] opening Plugin Updates")
        ui = launcher.launch_updates(kind="live")
        opened.append(ui)

        if self_check:
            _self_check_dialog("Updates", ui, totals)

    def step_busy():
        print("[demo] starting fake busy job and restoring desktop light theme")
        launcher.runner.run_fake_job(
            "Installing heater-microdrop-plugin 2.1.0…", duration_s=1.0
        )
        launcher.touch_mode = False
        launcher.color_scheme = "light"

    def step_quit():
        close_opened()
        launcher.touch_mode = False
        launcher.jobs.shutdown()

        if launcher_ui is not None:
            launcher_ui.dispose()

        if self_check:
            summary = (
                f"[self-check] dialogs={totals['dialogs']} "
                f"icon_labels={totals['icon_labels']} "
                f"glyph_buttons={totals['glyph_buttons']} "
                f"failures={len(totals['failures'])}"
            )
            print(summary)

            for failure in totals["failures"]:
                print(f"[self-check] FAIL: {failure}")

        print("[demo] auto-quit complete")
        app.exit(1 if self_check and totals["failures"] else 0)

    for idx, fn in enumerate(
        (
            step_browse,
            step_touch_on,
            step_dark_theme,
            step_add,
            step_manage,
            step_updates,
            step_busy,
            step_quit,
        ),
        start=1,
    ):
        QtCore.QTimer.singleShot(idx * step_ms, fn)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Plugin channel visuals demo")
    parser.add_argument(
        "--auto-quit",
        type=float,
        default=None,
        metavar="SECONDS",
        help="Open every dialog in turn and exit after SECONDS.",
    )
    parser.add_argument(
        "--self-check",
        action="store_true",
        help="Assert icon-label fonts and glyph-button tooltips/a11y during tour.",
    )
    args = parser.parse_args(argv)

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    style_app(app)

    launcher = DemoLauncher()
    launcher_ui = launcher.edit_traits(view=_launcher_view(), kind="live")
    _launcher_filter = attach_dialog_touch_theme(getattr(launcher_ui, "control", None))

    if args.auto_quit is not None:
        _run_auto_quit_tour(
            app, launcher, launcher_ui, args.auto_quit, self_check=args.self_check
        )

    exit_code = app.exec()

    if _launcher_filter is not None:
        _launcher_filter.detach()

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
