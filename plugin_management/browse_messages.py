# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Confirmation dialog HTML builders for the Browse Plugins controller."""

# Microdrop package imports.
from microdrop_application.dialogs.pyface_wrapper import escape_html_multiline

# Local imports.
from . import package_installer
from .channels import channel_host, normalize_channel_url
from .consts import PLUGIN_CHANNEL_URL
from .errors import InstallError
from .plugin_dependencies import normalize_package_name

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Maximum installed plugin names listed in the sign-out warning before
#: collapsing the remainder into "and N more".
MAX_SIGN_OUT_PLUGINS_LISTED = 5


def consent_html(pkg):
    """Install-consent confirmation HTML for ``pkg`` (using the selected version)."""
    name = escape_html_multiline(pkg.name)
    record = pkg.selected_record() if hasattr(pkg, "selected_record") else pkg.raw
    deps = (
        ", ".join(escape_html_multiline(d) for d in record.get("depends", [])) or "none"
    )

    return (
        f"<b>{name}</b> (v{escape_html_multiline(pkg.version)})<br><br>"
        f"Dependencies: {deps}<br><br>"
        f"<b>Warning:</b> installing runs third-party code that has not been "
        f"verified. Only install plugins you trust.<br><br>Install this plugin?"
    )


def installed_plugins_on_host(host):
    """Sorted names of installed non-public plugins whose source channel lives
    on ``host``."""
    if not host:
        return []

    plugin_names = {
        normalize_package_name(name): name
        for name in package_installer.installed_plugin_dists()
    }

    if not plugin_names:
        return []

    try:
        pkg_channels = package_installer.installed_package_channels()
    except InstallError as e:
        logger.warning(f"could not read installed package channels: {e}")

        return []

    public = normalize_channel_url(PLUGIN_CHANNEL_URL)
    affected = []

    for pkg_name, url in pkg_channels.items():
        norm = normalize_package_name(pkg_name)

        if norm not in plugin_names:
            continue

        if normalize_channel_url(url) == public:
            continue

        if channel_host(url) == host:
            affected.append(plugin_names[norm])

    return sorted(set(affected))


def sign_out_message(host, affected_plugins):
    """Confirmation HTML for signing out of ``host``."""
    escaped_host = escape_html_multiline(host)
    base = (
        f"Sign this computer out of <b>{escaped_host}</b>? This signs out of "
        f"every channel on {escaped_host}, not only this one."
    )

    if not affected_plugins:
        return base

    shown = affected_plugins[:MAX_SIGN_OUT_PLUGINS_LISTED]
    extra = len(affected_plugins) - len(shown)
    listed = ", ".join(escape_html_multiline(name) for name in shown)

    if extra > 0:
        listed = f"{listed}, and {extra} more"

    return (
        f"{base}<br><br>"
        f"Installed plugins from {escaped_host}: <b>{listed}</b>. "
        f"They cannot be updated or removed, and other plugin changes may "
        f"fail, until you sign in to {escaped_host} again."
    )


def remove_channel_message(tab, in_use):
    """Confirmation HTML for removing ``tab`` from Browse Plugins."""
    title = escape_html_multiline(tab.title)
    message = (
        f"Remove the channel <b>{title}</b> from Browse Plugins? Plugins "
        f"already installed from it stay installed."
    )

    if in_use:
        message = (
            f"{message} Because a plugin from it is still installed, this "
            f"tab will reappear next time you open Browse Plugins so you can "
            f"still sign in to it."
        )

    return message
