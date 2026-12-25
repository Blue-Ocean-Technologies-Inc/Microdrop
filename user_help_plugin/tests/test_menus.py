# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Unit tests for the Help menu and its Tutorials extension point."""

# Standard library imports.
from pathlib import Path

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences import package_globals
from envisage.api import Application, Plugin
from traits.api import List

# Local imports.
from ..consts import (
    GETTING_STARTED_TUTORIAL_TITLE,
    HELP_LOGS_STORAGE_TUTORIAL_TITLE,
    HOW_MICRODROP_WORKS_TUTORIAL_TITLE,
    TUTORIAL_ORDER_DEVICE,
    TUTORIAL_ORDER_REFERENCE,
    TUTORIAL_ORDER_START,
    TUTORIALS,
    TutorialEntry,
)
from ..menus import (
    OpenWebViewDialogAction,
    TutorialCatalog,
    TutorialsMenuManager,
    menu_factory,
)
from ..plugin import UserHelpPlugin, tutorial_sort_key

PAGE = Path(__file__).resolve()

PLUGIN_MODULE = "user_help_plugin.plugin"

#: The Help plugin's own pages, as the Tutorials submenu orders them.
OWN_TUTORIAL_TITLES = [
    GETTING_STARTED_TUTORIAL_TITLE,
    HOW_MICRODROP_WORKS_TUTORIAL_TITLE,
    HELP_LOGS_STORAGE_TUTORIAL_TITLE,
]


class TutorialContributingPlugin(Plugin):
    id = "test.tutorial_contributor"

    tutorials = List(contributes_to=TUTORIALS)

    def _tutorials_default(self):
        return [
            TutorialEntry(title="Zebra Tutorial", path=PAGE),
            TutorialEntry(title="Heater & Magnet Tutorial", path=PAGE),
        ]


def _tutorial_titles(menu):
    return [title for section in _section_titles(menu) for title in section]


def _section_titles(menu):
    """Titles per non-empty group: what the menu shows between separators."""
    sections = [
        [
            item.action.window_title
            for item in group.items
            if isinstance(item.action, OpenWebViewDialogAction)
        ]
        for group in menu.groups
    ]

    return [section for section in sections if section]


def _entry(title, **traits):
    return TutorialEntry(title=title, path=PAGE, **traits)


class _Recorder:
    def __init__(self):
        self.payloads = []

    def publish(self, payload):
        self.payloads.append(payload)


@pytest.fixture
def availability(monkeypatch):
    """The plugin's announcements, recorded instead of sent, and no listener
    made: no Redis is needed."""
    recorder = _Recorder()
    monkeypatch.setattr(f"{PLUGIN_MODULE}.help_availability_publisher", recorder)
    monkeypatch.setattr(
        f"{PLUGIN_MODULE}.generate_class_method_dramatiq_listener_actor",
        lambda **kwargs: None,
    )

    return recorder.payloads


@pytest.fixture
def help_plugin(monkeypatch, availability):
    """A started Help plugin in an otherwise empty application."""
    # An envisage Application installs its preferences as the process-wide
    # default node; restore it so later PreferencesHelper tests don't share it.
    monkeypatch.setattr(package_globals, "_default_preferences", None)

    plugin = UserHelpPlugin()
    application = Application(plugins=[plugin])
    application.start()

    yield plugin

    application.stop()


def test_help_is_announced_at_start_and_withdrawn_at_stop(monkeypatch, availability):
    monkeypatch.setattr(package_globals, "_default_preferences", None)
    application = Application(plugins=[UserHelpPlugin()])

    application.start()

    assert availability == [{"available": True}]

    application.stop()

    assert availability == [{"available": True}, {"available": False}]


def test_help_group_holds_the_tutorials_submenu():
    catalog = TutorialCatalog(entries=[TutorialEntry(title="A", path=PAGE)])
    submenus = [
        item
        for item in menu_factory(tutorial_catalog=catalog).items
        if isinstance(item, TutorialsMenuManager)
    ]

    assert len(submenus) == 1
    assert submenus[0].name == "&Tutorials"
    assert _tutorial_titles(submenus[0]) == ["A"]


def test_submenu_follows_the_catalog():
    catalog = TutorialCatalog()
    menu = TutorialsMenuManager(catalog=catalog)

    assert _tutorial_titles(menu) == []
    assert not menu.enabled

    catalog.entries = [TutorialEntry(title="Heater & Magnet Tutorial", path=PAGE)]
    action = menu.groups[0].items[0].action

    assert menu.enabled
    assert action.name == "Heater && Magnet Tutorial..."
    assert action.source == PAGE


def test_a_plugin_loaded_at_runtime_adds_its_tutorials(help_plugin):
    contributor = TutorialContributingPlugin()
    menu = TutorialsMenuManager(catalog=help_plugin.tutorial_catalog)

    # The Help plugin contributes its own pages.
    assert _tutorial_titles(menu) == OWN_TUTORIAL_TITLES

    help_plugin.application.add_plugin(contributor)

    # Contributions that set no order follow every built-in section.
    assert _tutorial_titles(menu) == [
        GETTING_STARTED_TUTORIAL_TITLE,
        HOW_MICRODROP_WORKS_TUTORIAL_TITLE,
        HELP_LOGS_STORAGE_TUTORIAL_TITLE,
        "Heater & Magnet Tutorial",
        "Zebra Tutorial",
    ]

    help_plugin.application.remove_plugin(contributor)

    assert _tutorial_titles(menu) == OWN_TUTORIAL_TITLES


def test_tutorials_sort_by_order_then_title_with_unordered_ones_last():
    entries = [
        _entry("zebra"),
        _entry("Apple"),
        _entry("Reference", order=TUTORIAL_ORDER_REFERENCE),
        _entry("beta", order=TUTORIAL_ORDER_DEVICE),
        _entry("Alpha", order=TUTORIAL_ORDER_DEVICE),
        _entry("Zones", order=TUTORIAL_ORDER_DEVICE - 1),
        _entry("Start", order=TUTORIAL_ORDER_START),
    ]

    assert [entry.title for entry in sorted(entries, key=tutorial_sort_key)] == [
        "Start",
        "Zones",
        "Alpha",
        "beta",
        "Reference",
        "Apple",
        "zebra",
    ]


def test_each_section_gets_its_own_group():
    catalog = TutorialCatalog()
    menu = TutorialsMenuManager(catalog=catalog)
    catalog.entries = [
        _entry("Start", order=TUTORIAL_ORDER_START),
        _entry("Device", order=TUTORIAL_ORDER_DEVICE),
        _entry("Zones", order=TUTORIAL_ORDER_DEVICE + 20),
        _entry("Heater"),
    ]

    assert _section_titles(menu) == [["Start"], ["Device", "Zones"], ["Heater"]]

    # Fewer sections leave the spare groups empty, which the menu skips.
    catalog.entries = [_entry("Device", order=TUTORIAL_ORDER_DEVICE)]

    assert _section_titles(menu) == [["Device"]]
