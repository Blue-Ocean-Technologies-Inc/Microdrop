# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

# Standard library imports.
from pathlib import Path

# Microdrop package imports.
from notifications.consts import TONE_COMPLETION, NotificationCategorySpec
from plugin_access_controller.consts import PLUGIN_ACCESS_STATUS
from user_help_plugin.consts import tutorial_id

# Microdrop style imports.
from microdrop_style.colors import ERROR_COLOR, GREY, INFO_COLOR, SUCCESS_COLOR
from microdrop_style.icons.icons import ICON_CHECK, ICON_CLOSE, ICON_EXTENSION

# Microdrop utils imports.
from microdrop_utils.plugin_load_status import (
    LOAD_FAILED,
    LOAD_LOADED,
    LOAD_LOADING,
    LOAD_PENDING,
)
from microdrop_utils.plugin_sources import DEFAULT_PUBLIC_CHANNEL_URL
from microdrop_utils.system_config import is_rpi

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

#: Envisage plugin id of PluginManagementPlugin.
PLUGIN_ID = f"{PKG}.plugin"

#: Dramatiq listener actor for frontend plugin-access status & protocol updates.
ACCESS_LISTENER_ACTOR_NAME = f"{PKG}_access_listener"

#: Base topic routing contributed by PluginManagementPlugin (PROTOCOL_RUNNING is
#: added lazily by PluginManagementPlugin._actor_topic_routing_default to avoid
#: an import cycle through device_viewer.consts -> microdrop_application.consts).
ACTOR_TOPIC_DICT = {
    ACCESS_LISTENER_ACTOR_NAME: [
        PLUGIN_ACCESS_STATUS,
    ]
}

# Installed plugin packages advertise this entry-point group and ship this
# TOML manifest (see PLUGIN_DEVELOPMENT.md).
ENTRY_POINT_GROUP = "microdrop.plugins"
MANIFEST_RESOURCE = "microdrop_plugin.toml"

# The hosted conda channel Browse Plugins installs from.
PLUGIN_CHANNEL_URL = DEFAULT_PUBLIC_CHANNEL_URL

#: The form of a (namespaced) prefix.dev channel's conda URL, shown where a
#: channel URL is asked for.
CHANNEL_URL_EXAMPLE = "https://prefix.dev/<owner>/<channel>"

#: Tooltip of the Add Channel dialog's URL field.
CHANNEL_URL_TOOLTIP = (
    f"For example {CHANNEL_URL_EXAMPLE}. A prefix.dev channel page such as "
    "https://prefix.dev/channels/@<owner>/<channel> works too."
)

#: Browse Plugins tab label of PLUGIN_CHANNEL_URL; added channels are
#: labelled by the last segment of their URL.
DEFAULT_CHANNEL_TAB_LABEL = "MicroDrop"

#: Tooltip on the built-in MicroDrop channel tab.
BUILTIN_CHANNEL_TOOLTIP = "Built-in channel"

#: Per-tab channel identity states driving the stable tab badge glyph.
CHANNEL_ACCESS_PUBLIC = "public"
CHANNEL_ACCESS_UNKNOWN = "unknown"
CHANNEL_ACCESS_SIGNED_IN = "signed_in"
CHANNEL_ACCESS_SIGN_IN_REQUIRED = "sign_in_required"
CHANNEL_ACCESS_CREDENTIALS_REJECTED = "credentials_rejected"

#: Per-tab transient availability states (separate from channel identity).
CHANNEL_AVAILABILITY_OK = "ok"
CHANNEL_AVAILABILITY_FETCHING = "fetching"
CHANNEL_AVAILABILITY_BROWSER_PENDING = "browser_pending"
CHANNEL_AVAILABILITY_OFFLINE = "offline"
CHANNEL_AVAILABILITY_NOT_FOUND = "not_found"
CHANNEL_AVAILABILITY_ERROR = "error"

# Legacy aliases retained for callers importing the older names.
CHANNEL_ACCESS_NOT_FOUND = CHANNEL_AVAILABILITY_NOT_FOUND
CHANNEL_ACCESS_OFFLINE = CHANNEL_AVAILABILITY_OFFLINE
CHANNEL_ACCESS_FETCHING = CHANNEL_AVAILABILITY_FETCHING
CHANNEL_ACCESS_BROWSER_PENDING = CHANNEL_AVAILABILITY_BROWSER_PENDING

#: Per-row check states in the Installed Packages table.
INSTALLED_STATE_CURRENT = "current"
INSTALLED_STATE_UPGRADE_AVAILABLE = "upgrade_available"
INSTALLED_STATE_SIGN_IN_REQUIRED = "sign_in_required"
INSTALLED_STATE_OFFLINE = "offline"
INSTALLED_STATE_UNKNOWN_SOURCE = "unknown_source"

#: Preferences node of the user's added channels, in their own file
#: (paths.plugin_channels_file), never the application's preferences.ini.
PLUGIN_CHANNELS_PREFERENCES_PATH = f"microdrop.{PKG}"

#: What an added channel's tab says when listing it failed with HTTP
#: 401/403, before and after a token was tried. pixi keeps one token per
#: host, so the sign-in prompt says a new one replaces the saved one.
CHANNEL_SIGN_IN_MESSAGE = (
    "This channel needs a token. If you were given an "
    "access token, paste it here and click Sign in. This computer keeps one "
    "token per channel host (e.g. prefix.dev): signing in replaces the one "
    "already saved for that host."
)
CHANNEL_TOKEN_REJECTED_MESSAGE = (
    "That token was not accepted for this channel. Check the token and the "
    "channel URL, then try again."
)

#: The host whose channels offer "Sign in with browser" (pixi's OAuth login).
PREFIX_DEV_HOST = "prefix.dev"

#: Seconds a browser sign-in may take before pixi is stopped.
BROWSER_SIGN_IN_TIMEOUT_S = 120

#: What a prefix.dev channel's tab says when listing it failed, before and
#: after a browser sign-in was tried.
CHANNEL_BROWSER_SIGN_IN_MESSAGE = (
    "This channel needs you to sign in. Click Sign in with "
    "browser to sign in with your prefix.dev account, or use an access token "
    "instead. This computer keeps one sign-in per channel host: signing in "
    "replaces the one already saved for prefix.dev."
)
CHANNEL_ACCOUNT_REJECTED_MESSAGE = (
    "You are signed in to prefix.dev, but this channel is still not available. "
    "Check the channel URL and that your account has access to it, or use an "
    "access token instead."
)

#: How to correct a channel address that answered HTTP 404; the tab then
#: offers removing the channel, not a sign-in.
CHANNEL_ADDRESS_HINT = (
    f"Check the address; for prefix.dev use {CHANNEL_URL_EXAMPLE}. "
    "Remove this channel and add it again with the right address."
)

# Built-in toggleable plugin groups: groups whose code ships inside the app
# itself. Every other group (heater, magnet/Z-Stage, ...) comes from an
# installed package's microdrop_plugin.toml manifest, discovered via the
# microdrop.plugins entry point. Each dict holds PluginGroup trait values; a
# built-in gets the same Manage Plugins checkbox, persisted flag and hot
# load/unload as a manifest group, but never lists as an installed package
# since it cannot be uninstalled. Its plugins must not also sit in a static
# startup list in examples/plugin_consts.py.
BUILTIN_PLUGIN_GROUPS = (
    # The battery icon reads the rpi-battery-monitor daemon's status file,
    # which only the portable rig's Pi runs: on by default there, off
    # elsewhere until ticked (e.g. to test with the
    # MICRODROP_RPI_BATTERY_STATUS_FILE override).
    {
        "name": "rpi_battery_ui",
        "label": "Battery status icon (portable rig)",
        "plugin_specs": ["rpi_battery_status.plugin:RpiBatteryStatusPlugin"],
        "enabled_key": "plugin_group_enabled.rpi_battery_ui",
        "default_enabled": is_rpi(),
    },
)

# Application-preferences node holding each group's persisted enabled flag
# (full path: f"{GROUP_ENABLED_PREFERENCES_PATH}.{enabled_key}"). The flags
# must live in the preferences FILE — the Redis-backed app_globals runs with
# persistence disabled (redis.conf: save "") and dies with the app.
GROUP_ENABLED_PREFERENCES_PATH = "microdrop.plugin_groups"

#: Help > Tutorials page, built from resources/plugin_management.src.html.
PLUGIN_MANAGEMENT_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "plugin_management.html"
)

#: The tutorial's id for OPEN_TUTORIAL, and its section on plugins that fail
#: to load: the help link of the notification each failure posts.
PLUGIN_MANAGEMENT_TUTORIAL_ID = tutorial_id(PLUGIN_MANAGEMENT_TUTORIAL_HTML_PATH)
LOAD_FAILURES_TUTORIAL_ANCHOR = "load-failures"

#: Glyph (icon font) and colour of each plugin load state, shared by the
#: status-bar indicator (aggregate state) and the load-status panel (per row).
PLUGIN_LOAD_STATE_GLYPHS = {
    LOAD_PENDING: ICON_EXTENSION,
    LOAD_LOADING: ICON_EXTENSION,
    LOAD_LOADED: ICON_CHECK,
    LOAD_FAILED: ICON_CLOSE,
}

PLUGIN_LOAD_STATE_COLORS = {
    LOAD_PENDING: GREY["dark"],
    LOAD_LOADING: INFO_COLOR,
    LOAD_LOADED: SUCCESS_COLOR,
    LOAD_FAILED: ERROR_COLOR,
}

#: Monospace text for the load-status panel's traceback area.
TRACEBACK_STYLE_SHEET = 'font-family: Consolas, "Courier New", monospace;'

#: The plugin load list as a section of the notifications pane: its id
#: (NOTIFICATIONS_SHOW_PANEL names it), header and place, first.
LOAD_STATUS_SECTION_ID = f"{PKG}.load_status"
LOAD_STATUS_SECTION_TITLE = "Plugins"
LOAD_STATUS_SECTION_ORDER = 0

#: The section header's glyph and accent ``(light theme, dark theme)``:
#: the status bar's plugin-loading blue, a shade deeper on light themes so
#: the glyph keeps its contrast on the drawer's pale backgrounds.
LOAD_STATUS_SECTION_GLYPH = "extension"
LOAD_STATUS_SECTION_ACCENT = ("#2266CC", INFO_COLOR)

#: The header's glyph while any plugin has failed (in the failed colour).
LOAD_STATUS_SECTION_FAILED_GLYPH = "extension_off"

#: Muted text colour of a deferred pane's placeholder while its plugin loads,
#: by whether the colour scheme is dark.
PLACEHOLDER_LOADING_COLORS = {False: GREY["dark"], True: GREY["lighter"]}

#: Text style of a deferred pane's placeholder, before the colour.
PLACEHOLDER_TEXT_STYLE = "font-size: 13pt; padding: 12px;"

#: Button labels for the uninstall dialog when dependency plugins would also be
#: removed; the first option is the default (least destructive).
UNINSTALL_KEEP_DEPS_CHOICE = "Uninstall Only This"
UNINSTALL_REMOVE_ALL_CHOICE = "Uninstall All"

#: Declared notification category for background plugin install/upgrade/remove
#: jobs, contributed to ``notifications.consts.NOTIFICATION_CATEGORIES``.
PLUGIN_JOBS_CATEGORY_ID = f"{PKG}.jobs"
PLUGIN_MANAGEMENT_CATEGORIES = [
    NotificationCategorySpec(
        id=PLUGIN_JOBS_CATEGORY_ID,
        group="Plugins",
        label="Plugin installs and updates",
        description="Progress and results of background plugin changes.",
        popup=True,
        tone=TONE_COMPLETION,
    ),
]
