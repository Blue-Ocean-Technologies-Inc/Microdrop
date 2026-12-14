# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free row model and pure helpers for Browse Plugins channel tabs:
``AvailablePackage``, installed/update-available row construction, and
per-channel access-state derivation."""

# Enthought library imports.
from traits.api import Bool, Dict, HasTraits, List, Str

# Local imports.
from .browse_details import version_key
from .channels import normalize_channel_url
from .consts import (
    CHANNEL_ACCESS_BROWSER_PENDING,
    CHANNEL_ACCESS_CREDENTIALS_REJECTED,
    CHANNEL_ACCESS_FETCHING,
    CHANNEL_ACCESS_NOT_FOUND,
    CHANNEL_ACCESS_OFFLINE,
    CHANNEL_ACCESS_PUBLIC,
    CHANNEL_ACCESS_SIGN_IN_REQUIRED,
    CHANNEL_ACCESS_SIGNED_IN,
    PLUGIN_CHANNEL_URL,
)
from .plugin_dependencies import normalize_package_name


class AvailablePackage(HasTraits):
    """One package available in a channel: name, selectable version, metadata,
    and installed / update-available markers."""

    name = Str()
    version = Str()
    available_versions = List(Str)
    raw = Dict()

    #: True when this package is already installed in the environment.
    installed = Bool(False)

    #: Currently installed version when ``installed`` is True.
    installed_version = Str()

    #: True when installed from THIS channel and a newer version is available.
    update_available = Bool(False)

    #: Target latest version when ``update_available`` is True.
    update_target_version = Str()

    #: Short human-readable marker shown in the table and details pane.
    status_text = Str()


def build_package_rows(data, channel_url, installed_dists, installed_channels):
    """Build one :class:`AvailablePackage` per package name in ``data``.

    Already-installed packages are kept with an ``Installed`` marker (and
    ``Update available (<ver>)`` when the package's own source channel is
    ``channel_url`` and offers a newer version). Upgrades are never offered
    from a different channel.
    """
    installed_by_norm = {
        normalize_package_name(name): str(ver) for name, ver in installed_dists.items()
    }
    public_url = normalize_channel_url(PLUGIN_CHANNEL_URL)
    this_channel = normalize_channel_url(channel_url)
    source_by_norm = {
        normalize_package_name(name): normalize_channel_url(url)
        for name, url in (installed_channels or {}).items()
    }

    by_name = {}

    for pkg in data:
        name = pkg.get("name")

        if not name:
            continue

        by_name.setdefault(name, []).append(pkg)

    rows = []

    for name in sorted(by_name):
        pkgs = sorted(
            by_name[name],
            key=lambda p: version_key(p.get("version", "")),
            reverse=True,
        )
        latest = pkgs[0]
        latest_ver = str(latest.get("version", ""))
        norm = normalize_package_name(name)
        is_installed = norm in installed_by_norm
        installed_ver = installed_by_norm.get(norm, "")
        source_url = source_by_norm.get(norm, public_url) if is_installed else ""
        has_update = (
            is_installed
            and source_url == this_channel
            and bool(latest_ver)
            and bool(installed_ver)
            and version_key(latest_ver) > version_key(installed_ver)
        )

        if has_update:
            status = f"Update available ({latest_ver})"
        elif is_installed:
            status = "Installed"
        else:
            status = ""

        rows.append(
            AvailablePackage(
                name=name,
                version=latest_ver,
                available_versions=[str(p.get("version", "")) for p in pkgs],
                raw=latest,
                installed=is_installed,
                installed_version=installed_ver,
                update_available=has_update,
                update_target_version=latest_ver if has_update else "",
                status_text=status,
            )
        )

    return rows


def derive_access_state(tab):
    """Return ``(access_state, status_line, tone)`` for ``tab``."""
    if tab.browser_sign_in_pending:
        state = CHANNEL_ACCESS_BROWSER_PENDING
    elif tab.loading:
        state = CHANNEL_ACCESS_FETCHING
    elif tab.not_found:
        state = CHANNEL_ACCESS_NOT_FOUND
    elif tab.credentials_rejected:
        state = CHANNEL_ACCESS_CREDENTIALS_REJECTED
    elif tab.needs_sign_in:
        state = CHANNEL_ACCESS_SIGN_IN_REQUIRED
    elif tab.stale:
        state = CHANNEL_ACCESS_OFFLINE
    elif tab.is_public:
        state = CHANNEL_ACCESS_PUBLIC
    elif tab.loaded:
        state = CHANNEL_ACCESS_SIGNED_IN
    else:
        state = CHANNEL_ACCESS_PUBLIC

    status_map = {
        CHANNEL_ACCESS_PUBLIC: ("Public channel", "muted"),
        CHANNEL_ACCESS_SIGNED_IN: ("✓ Signed in", "success"),
        CHANNEL_ACCESS_SIGN_IN_REQUIRED: ("Sign-in required", "warning"),
        CHANNEL_ACCESS_CREDENTIALS_REJECTED: ("Credentials rejected", "error"),
        CHANNEL_ACCESS_NOT_FOUND: ("Channel not found", "error"),
        CHANNEL_ACCESS_OFFLINE: ("Showing cached packages", "warning"),
        CHANNEL_ACCESS_FETCHING: (tab.loading_message or "Refreshing…", "info"),
        CHANNEL_ACCESS_BROWSER_PENDING: (
            "Finish signing in in your browser",
            "info",
        ),
    }
    line, tone = status_map[state]

    return state, line, tone


def format_package_count(total, shown, query):
    """Human-readable package count label for the search bar."""
    if total == 0:
        return "0 packages"

    if query.strip():
        return f"{shown} of {total} packages"

    return "1 package" if total == 1 else f"{total} packages"
