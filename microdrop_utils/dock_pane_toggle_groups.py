# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""View-menu dock pane toggles, with plugin panes listed as blocks.

Envisage's TasksPlugin lists every dock pane in one flat, alphabetical
``DockPaneToggleGroup``. A pane opts into a named block through a
``view_menu_group`` attribute. ``BlockedDockPaneToggleGroup`` lists the
panes that name none as before, then each block as its own nested group,
which the menu sets off with a separator. Nothing here knows any plugin,
and a block exists only while one of its panes does.
"""

# Standard library imports.
from collections import defaultdict

# Enthought library imports.
from pyface.action.api import ActionItem, Group
from pyface.tasks.action.api import DockPaneToggleGroup
from pyface.tasks.action.dock_pane_toggle_group import DockPaneToggleAction
from traits.api import observe


class BlockedDockPaneToggleGroup(DockPaneToggleGroup):
    """Dock pane toggles: the ungrouped panes by name, then one block per
    ``view_menu_group`` (blocks by name, each pane in the order its plugin
    contributed it, so a plugin chooses its own block's order)."""

    @observe("dock_panes.items")
    def _dock_panes_updated(self, event):
        """Rebuild the toggles when dock panes have been added/removed."""
        # Remove the previous group items.
        self.destroy()

        blocks = defaultdict(list)

        for dock_pane in self.dock_panes:
            blocks[getattr(dock_pane, "view_menu_group", "")].append(dock_pane)

        ungrouped = sorted(blocks.pop("", []), key=lambda dock_pane: dock_pane.name)

        # The ungrouped panes are a nested group too: pyface's menu draws a
        # separator only between nested groups, and none before the first
        # nested group when the group itself leads the menu.
        self.items = [
            Group(*self._toggle_items(ungrouped), id=f"{self.id}.ungrouped"),
            *(
                Group(*self._toggle_items(blocks[name]), id=f"{self.id}.{name}")
                for name in sorted(blocks)
            ),
        ]

        # Inform the parent menu manager.
        manager = self.get_manager()
        manager.changed = True

    @staticmethod
    def _toggle_items(dock_panes):
        """One checkable menu item per pane."""
        return [
            ActionItem(action=DockPaneToggleAction(dock_pane=dock_pane))
            for dock_pane in dock_panes
        ]
