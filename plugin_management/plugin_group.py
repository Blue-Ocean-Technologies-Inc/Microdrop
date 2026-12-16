# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!


"""One named, ordered set of Envisage plugins managed as a unit."""

# Enthought library imports.
from traits.api import Bool, HasTraits, List, Str


class PluginGroup(HasTraits):
    """One named, ordered set of plugins that load/unload together."""

    name = Str()
    #: User-visible label (shown in the Manage Plugins dialog).
    label = Str()
    #: Plugin classes as dotted "module:Class" specs, in load order (unloaded
    #: in reverse). Resolved to classes lazily at enable/adopt time.
    plugin_specs = List(Str)
    #: The subset of plugin_specs active in THIS process — set by adoption
    #: (startup composition) or the last enable. A frontend-only process
    #: adopts just the UI half, and re-enabling brings back only that half.
    active_specs = List(Str)
    #: Live plugin instances while loaded (empty otherwise).
    instances = List()
    #: Service-registry ids registered while the group loaded, captured by a
    #: before/after snapshot so disable() can unregister exactly them.
    #: Empty for adopted groups (their services registered at startup and are
    #: cleaned up by each plugin's own stop()).
    service_ids = List()
    loaded = Bool(False)
    #: Key persisting this group's enabled state across runs, stored in the
    #: application preferences file under GROUP_ENABLED_PREFERENCES_PATH
    #: (app_globals is NOT durable: its Redis dies with the app).
    enabled_key = Str()
    #: Whether the group loads at startup when the user has never toggled it
    #: (no flag persisted under enabled_key yet).
    default_enabled = Bool(True)
    #: Optional topic published (empty message) right after a successful
    #: enable — re-kicks the device's connection search, since the plugin's
    #: own application_initialized probe never fires on a hot enable.
    post_enable_publish_topic = Str()
    #: The owning manifest's name + label, and the distribution the manifest
    #: was shipped by. Empty for built-in groups; used to classify bundled vs.
    #: installed plugins (installed_plugins / uninstall).
    manifest_name = Str()
    manifest_label = Str()
    dist_name = Str()
    #: True if this group is independently toggleable; built-ins always are.
    optional = Bool(True)
    #: Short label for the toggle checkbox column (falls back to label).
    toggle_label = Str()
    #: Why the last enable failed ("<plugin>: <error>"); empty after a
    #: successful one. Read by callers that report it, e.g. hot_load.
    load_error = Str()
