# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Pure-logic tests for channel identity vs availability classification and
per-version metadata resolution (details HTML + install consent)."""

# Microdrop package imports.
from plugin_management.browse_messages import consent_html
from plugin_management.browse_model import BrowsePluginsModel
from plugin_management.browse_rows import (
    build_package_rows,
    derive_access_state,
    derive_availability_state,
)
from plugin_management.consts import (
    CHANNEL_ACCESS_CREDENTIALS_REJECTED,
    CHANNEL_ACCESS_PUBLIC,
    CHANNEL_ACCESS_SIGN_IN_REQUIRED,
    CHANNEL_ACCESS_SIGNED_IN,
    CHANNEL_ACCESS_UNKNOWN,
    CHANNEL_AVAILABILITY_BROWSER_PENDING,
    CHANNEL_AVAILABILITY_ERROR,
    CHANNEL_AVAILABILITY_FETCHING,
    CHANNEL_AVAILABILITY_NOT_FOUND,
    CHANNEL_AVAILABILITY_OFFLINE,
    CHANNEL_AVAILABILITY_OK,
    PLUGIN_CHANNEL_URL,
)

LAB_URL = "https://prefix.dev/acme/lab"


def _record(version, *, size, md5, sha256, depends):
    return {
        "name": "heater-plugin",
        "version": version,
        "build": f"py_{version}",
        "subdir": "noarch",
        "noarch": "python",
        "size": size,
        "timestamp": 1764000000000,
        "fn": f"heater-plugin-{version}-py_0.conda",
        "url": f"{PLUGIN_CHANNEL_URL}/noarch/heater-plugin-{version}-py_0.conda",
        "md5": md5,
        "sha256": sha256,
        "depends": depends,
    }


def test_public_channel_identity_stays_public_when_offline():
    tab = BrowsePluginsModel(channel_url=PLUGIN_CHANNEL_URL)
    tab.set_packages([], stale=True)

    access, _, _ = derive_access_state(tab)
    avail, _, _ = derive_availability_state(tab)

    assert access == CHANNEL_ACCESS_PUBLIC
    assert avail == CHANNEL_AVAILABILITY_OFFLINE
    assert tab.access_state == CHANNEL_ACCESS_PUBLIC
    assert tab.availability_state == CHANNEL_AVAILABILITY_OFFLINE
    assert tab.show_offline_banner is True


def test_added_channel_loaded_without_sign_in_is_unknown_not_signed_in():
    tab = BrowsePluginsModel(channel_url=LAB_URL, removable=True)
    assert tab.access_state == CHANNEL_ACCESS_UNKNOWN

    tab.set_packages([], stale=False)

    assert tab.loaded is True
    assert tab.access_state == CHANNEL_ACCESS_UNKNOWN
    assert tab.availability_state == CHANNEL_AVAILABILITY_OK


def test_added_channel_signed_in_only_after_explicit_auth():
    tab = BrowsePluginsModel(channel_url=LAB_URL, removable=True)
    tab.authenticated = True
    tab.set_packages([], stale=False)

    assert tab.access_state == CHANNEL_ACCESS_SIGNED_IN

    # Going offline keeps the confirmed identity stable.
    tab.stale = True

    assert tab.access_state == CHANNEL_ACCESS_SIGNED_IN
    assert tab.availability_state == CHANNEL_AVAILABILITY_OFFLINE


def test_restricted_and_rejected_states_clear_authenticated():
    tab = BrowsePluginsModel(channel_url=LAB_URL, removable=True)
    tab.authenticated = True

    tab.show_access_error()
    assert tab.authenticated is False
    assert tab.access_state == CHANNEL_ACCESS_SIGN_IN_REQUIRED
    assert tab.show_auth_panel is True

    tab.show_access_error(after_sign_in=True)
    assert tab.access_state == CHANNEL_ACCESS_CREDENTIALS_REJECTED
    assert tab.show_auth_panel is True


def test_not_found_loading_and_browser_pending_are_transient_availability():
    tab = BrowsePluginsModel(channel_url=LAB_URL, removable=True)

    tab.loading = True
    assert tab.access_state == CHANNEL_ACCESS_UNKNOWN
    assert tab.availability_state == CHANNEL_AVAILABILITY_FETCHING

    tab.loading = False
    tab.browser_sign_in_pending = True
    assert tab.access_state == CHANNEL_ACCESS_UNKNOWN
    assert tab.availability_state == CHANNEL_AVAILABILITY_BROWSER_PENDING
    assert tab.show_browser_pending_banner is True

    tab.browser_sign_in_pending = False
    tab.show_not_found("HTTP 404")
    assert tab.access_state == CHANNEL_ACCESS_UNKNOWN
    assert tab.availability_state == CHANNEL_AVAILABILITY_NOT_FOUND
    assert tab.show_not_found_banner is True

    tab.mark_for_reload()
    tab.show_fetch_error("network down")
    assert tab.access_state == CHANNEL_ACCESS_UNKNOWN
    assert tab.availability_state == CHANNEL_AVAILABILITY_ERROR


def test_selected_version_drives_details_and_consent():
    v2 = _record(
        "2.0.0",
        size=204800,
        md5="md5_v2",
        sha256="sha256_v2",
        depends=["python >=3.12", "numpy >=2.0"],
    )
    v1 = _record(
        "1.0.0",
        size=102400,
        md5="md5_v1",
        sha256="sha256_v1",
        depends=["python >=3.11", "scipy >=1.10"],
    )

    rows = build_package_rows([v1, v2], PLUGIN_CHANNEL_URL, {}, {})
    assert len(rows) == 1
    pkg = rows[0]
    assert pkg.version == "2.0.0"
    assert pkg.available_versions == ["2.0.0", "1.0.0"]

    tab = BrowsePluginsModel(channel_url=PLUGIN_CHANNEL_URL)
    tab.packages = rows
    tab.selected = pkg

    assert "200.00 KiB" in tab.details_html
    assert "numpy &gt;=2.0" in tab.details_html
    assert "md5_v2" in tab.details_metadata_html
    assert "numpy &gt;=2.0" in consent_html(pkg)

    # Switch to 1.0.0 — details, metadata, and consent must follow 1.0.0.
    pkg.version = "1.0.0"

    assert pkg.selected_record() == v1
    assert "100.00 KiB" in tab.details_html
    assert "scipy &gt;=1.10" in tab.details_html
    assert "numpy &gt;=2.0" not in tab.details_html
    assert "md5_v1" in tab.details_metadata_html
    assert "sha256_v1" in tab.details_metadata_html
    assert "md5_v2" not in tab.details_metadata_html

    consent = consent_html(pkg)
    assert "(v1.0.0)" in consent
    assert "scipy &gt;=1.10" in consent
    assert "numpy &gt;=2.0" not in consent
