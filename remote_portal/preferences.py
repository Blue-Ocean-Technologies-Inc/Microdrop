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
import os
from pathlib import Path

# Enthought library imports.
from apptools.preferences.api import Preferences, PreferencesHelper
from traits.api import Bool, Range, TraitError
from traits.etsconfig.api import ETSConfig

# Microdrop package imports.
from remote_join_status.consts import (
    UNLOCK_HOLD_MAX_S,
    UNLOCK_HOLD_MIN_S,
    UNLOCK_HOLD_S,
)

# Microdrop utils imports.
from microdrop_utils.application_home import (
    configure_application_home,
    read_bool_preference,
)

# Local imports.
from .consts import (
    ENV_FALSE_VALUES,
    ENV_TRUE_VALUES,
    PORTAL_ENV_VAR,
    PREFERENCES_FILENAME,
    PREFERENCES_PATH,
    SHOW_AT_STARTUP_PREFERENCE_PATH,
)

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class RemotePortalPreferences(PreferencesHelper):
    """Portal and remote-join settings, on whichever preferences node they
    are given."""

    preferences_path = PREFERENCES_PATH

    #: Show the portal before the GUI starts. Off: startup is unchanged.
    show_at_startup = Bool(False)

    #: How long (s) the portable's Unlock button must be held while a
    #: joined computer locked its inputs.
    unlock_hold_s = Range(UNLOCK_HOLD_MIN_S, UNLOCK_HOLD_MAX_S, UNLOCK_HOLD_S)


def remote_portal_preferences_file_path():
    """Return the path of the portal's own preferences file."""
    configure_application_home()

    return Path(ETSConfig.application_home) / PREFERENCES_FILENAME


def remote_portal_preferences(filename=None):
    """Return the portal settings as saved now, on their own file rather than
    the application's preferences, which every process saves at exit. A
    missing file means the defaults; flushing the returned helper's
    ``preferences`` saves."""

    if filename is None:
        filename = remote_portal_preferences_file_path()

    return RemotePortalPreferences(preferences=Preferences(filename=str(filename)))


def portal_enabled_at_startup():
    """Return True when the portal should open before the GUI.

    ``PORTAL_ENV_VAR`` set to a true or false word wins over the saved
    preference. Cheap: reads one value, without a preferences helper.
    """

    override = os.environ.get(PORTAL_ENV_VAR, "").strip().lower()

    if override in ENV_TRUE_VALUES:
        return True

    if override in ENV_FALSE_VALUES:
        return False

    return read_bool_preference(
        SHOW_AT_STARTUP_PREFERENCE_PATH,
        False,
        filename=remote_portal_preferences_file_path(),
    )


def saved_unlock_hold_s():
    """Return the saved Unlock hold time (s); the default when the saved
    value is out of range."""

    try:
        return remote_portal_preferences().unlock_hold_s

    except TraitError as e:
        logger.warning(f"Saved unlock hold time unusable, using {UNLOCK_HOLD_S} s: {e}")

        return UNLOCK_HOLD_S
