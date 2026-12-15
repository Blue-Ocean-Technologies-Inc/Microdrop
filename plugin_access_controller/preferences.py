# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Preferences for ``plugin_access_controller`` (offline grace window)."""

# Enthought library imports.
from apptools.preferences.api import PreferencesHelper, get_default_preferences
from traits.api import Int

# Local imports.
from .consts import (
    DEFAULT_OFFLINE_GRACE_DAYS,
    OFFLINE_GRACE_DAYS_PREF_KEY,
    PREFERENCES_PATH,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)

#: Seconds in one day.
_SECONDS_PER_DAY = 24 * 60 * 60


class PluginAccessPreferences(PreferencesHelper):
    """User-configurable plugin access preferences."""

    preferences_path = PREFERENCES_PATH

    #: Offline grace window in days after the last successful validation.
    offline_grace_days = Int(DEFAULT_OFFLINE_GRACE_DAYS)


def read_offline_grace_seconds(preferences=None):
    """Return the configured offline grace window in seconds (default 7 days)."""
    prefs = preferences

    if prefs is None:
        try:
            prefs = get_default_preferences()

        except Exception as error:
            logger.debug(f"preferences unavailable for offline grace: {error}")

            return DEFAULT_OFFLINE_GRACE_DAYS * _SECONDS_PER_DAY

    if prefs is None:
        return DEFAULT_OFFLINE_GRACE_DAYS * _SECONDS_PER_DAY

    raw = prefs.get(OFFLINE_GRACE_DAYS_PREF_KEY, str(DEFAULT_OFFLINE_GRACE_DAYS))

    try:
        days = max(0, int(str(raw).strip()))

    except (TypeError, ValueError):
        days = DEFAULT_OFFLINE_GRACE_DAYS

    return days * _SECONDS_PER_DAY
