# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Keep the protocols folder published in app globals while the protocol
tree plugin runs."""

# Enthought library imports.
from traits.api import HasTraits, Instance


class RepoDirPublishing(HasTraits):
    """Plugin mixin: publish the protocols folder at start and on every
    change of it, until stop. Needs the plugin's ``application``."""

    #: Keeps the protocols folder published in app globals; built at
    #: plugin start.
    protocol_repo_dir_publisher = Instance(
        "pluggable_protocol_tree.services.preferences.ProtocolRepoDirPublisher"
    )

    def _start_protocol_repo_dir_publisher(self):
        """Publish the protocols folder now and on every change of it."""
        # Lazy: the preferences module pulls in TraitsUI and the app helpers.
        from .preferences import ProtocolPreferences, ProtocolRepoDirPublisher

        self.protocol_repo_dir_publisher = ProtocolRepoDirPublisher(
            preferences=ProtocolPreferences(preferences=self.application.preferences)
        )
        self.protocol_repo_dir_publisher.publish()

    def _stop_protocol_repo_dir_publisher(self):
        """Stop following the protocols folder preference."""
        self.protocol_repo_dir_publisher = None
