# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Tests for the tutorial kit: build, scaffold and glyph tracing."""

# Standard library imports.
import importlib
import os
import subprocess
import sys
from types import SimpleNamespace

# Qt reads the platform when the first QApplication is made, which importing
# the plugins below can do; set it first so no test ever opens a window.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Third-party imports.
import pytest

# Enthought library imports.
from apptools.preferences import package_globals
from envisage.api import Application

# Microdrop package imports.
from device_viewer.consts import (
    CAMERA_ALIGNMENT_TUTORIAL_HTML_PATH,
    DEVICE_VIEWER_BASICS_TUTORIAL_HTML_PATH,
    RECORDING_VIEWER_TUTORIAL_HTML_PATH,
    ZONES_TUTORIAL_HTML_PATH,
)
from device_viewer.plugin import DeviceViewerPlugin
from dropbot_status_and_controls.consts import DROPBOT_STATUS_TUTORIAL_HTML_PATH
from dropbot_status_and_controls.plugin import DropbotStatusAndControlsPlugin
from examples.tutorials.build_tutorial import (
    MEDIA_CLIP_BUDGET_BYTES,
    MEDIA_FOLDER_BUDGET_BYTES,
    SIZE_BUDGET_BYTES,
    TutorialBuildError,
    find_network_references,
    is_up_to_date,
    main,
    render_tutorial,
)
from examples.tutorials.new_tutorial import (
    SECTIONS,
    SRC_ROOT,
    _add_imports,
    scaffold_tutorial,
)
from image_viewer.consts import ANALYSIS_HELP_HTML_PATH, IMAGE_VIEWER_TUTORIAL_HTML_PATH
from image_viewer.plugin import ImageViewerPlugin
from microdrop_application.consts import (
    PREFERENCES_TUTORIAL_HTML_PATH,
    SHORTCUTS_TUTORIAL_HTML_PATH,
)
from microdrop_application.plugin import MicrodropPlugin
from mock_dropbot_status.consts import PRACTISE_WITHOUT_DROPBOT_TUTORIAL_HTML_PATH
from mock_dropbot_status.plugin import MockDropbotStatusPlugin
from opendrop_status_and_controls.consts import OPENDROP_TUTORIAL_HTML_PATH
from opendrop_status_and_controls.plugin import OpendropStatusAndControlsPlugin
from pluggable_protocol_tree.consts import (
    PROTOCOL_FILES_TUTORIAL_HTML_PATH,
    PROTOCOL_TREE_TUTORIAL_HTML_PATH,
)
from pluggable_protocol_tree.plugin import PluggableProtocolTreePlugin
from plugin_management.consts import PLUGIN_MANAGEMENT_TUTORIAL_HTML_PATH
from plugin_management.plugin import PluginManagementPlugin
from ssh_controls_ui.consts import SSH_REMOTE_BACKEND_TUTORIAL_HTML_PATH
from ssh_controls_ui.plugin import SSHUIPlugin
from user_help_plugin.consts import (
    GETTING_STARTED_TUTORIAL_HTML_PATH,
    HELP_LOGS_STORAGE_TUTORIAL_HTML_PATH,
    HOW_MICRODROP_WORKS_TUTORIAL_HTML_PATH,
    TUTORIAL_ORDER_HARDWARE,
)
from user_help_plugin.plugin import UserHelpPlugin

# Microdrop style imports.
from microdrop_style.tutorial.glyphs import read_symbols, symbol_markup, trace_glyphs

CAMERA_ALIGNMENT_SOURCE = CAMERA_ALIGNMENT_TUTORIAL_HTML_PATH.with_name(
    "camera_alignment.src.html"
)
DROPBOT_SOURCE = DROPBOT_STATUS_TUTORIAL_HTML_PATH.with_name("dropbot_status.src.html")
DEVICE_VIEWER_SOURCE = DEVICE_VIEWER_BASICS_TUTORIAL_HTML_PATH.with_name(
    "device_viewer_basics.src.html"
)
GETTING_STARTED_SOURCE = GETTING_STARTED_TUTORIAL_HTML_PATH.with_name(
    "getting_started.src.html"
)
IMAGE_ANALYSIS_SOURCE = ANALYSIS_HELP_HTML_PATH.with_name("analysis_help.src.html")
HELP_LOGS_STORAGE_SOURCE = HELP_LOGS_STORAGE_TUTORIAL_HTML_PATH.with_name(
    "help_logs_storage.src.html"
)
HOW_MICRODROP_WORKS_SOURCE = HOW_MICRODROP_WORKS_TUTORIAL_HTML_PATH.with_name(
    "how_microdrop_works.src.html"
)
IMAGE_VIEWER_SOURCE = IMAGE_VIEWER_TUTORIAL_HTML_PATH.with_name("image_viewer.src.html")
PROTOCOL_FILES_SOURCE = PROTOCOL_FILES_TUTORIAL_HTML_PATH.with_name(
    "protocol_files.src.html"
)
PROTOCOL_TREE_SOURCE = PROTOCOL_TREE_TUTORIAL_HTML_PATH.with_name(
    "protocol_tree.src.html"
)
SHORTCUTS_SOURCE = SHORTCUTS_TUTORIAL_HTML_PATH.with_name("shortcuts.src.html")
PREFERENCES_SOURCE = PREFERENCES_TUTORIAL_HTML_PATH.with_name("preferences.src.html")
PLUGIN_MANAGEMENT_SOURCE = PLUGIN_MANAGEMENT_TUTORIAL_HTML_PATH.with_name(
    "plugin_management.src.html"
)
SSH_REMOTE_BACKEND_SOURCE = SSH_REMOTE_BACKEND_TUTORIAL_HTML_PATH.with_name(
    "ssh_remote_backend.src.html"
)
OPENDROP_SOURCE = OPENDROP_TUTORIAL_HTML_PATH.with_name("opendrop.src.html")
PRACTISE_SOURCE = PRACTISE_WITHOUT_DROPBOT_TUTORIAL_HTML_PATH.with_name(
    "practise_without_dropbot.src.html"
)
ZONES_SOURCE = ZONES_TUTORIAL_HTML_PATH.with_name("zones.src.html")
RECORDING_VIEWER_SOURCE = RECORDING_VIEWER_TUTORIAL_HTML_PATH.with_name(
    "recording_viewer.src.html"
)
FIXTURE_PLUGIN = "tutorial_kit_fixture_plugin"

#: A plugin.py with no tutorials yet, as new_tutorial.py first meets it.
PLUGIN_FIXTURE = """# Enthought library imports.
from envisage.api import Plugin

# Local imports.
from .consts import PKG


class FixturePlugin(Plugin):
    id = PKG + ".plugin"
"""

#: The consts.py and plugin.py of a plugin already contributing a tutorial,
#: shaped like the bundled ones: no comma after the list's last entry.
CONSTS_WITH_TUTORIAL_FIXTURE = f"""from pathlib import Path

PKG = '{FIXTURE_PLUGIN}'
EXISTING_TUTORIAL_HTML_PATH = Path(__file__).parent / "existing.html"
"""
PLUGIN_WITH_TUTORIAL_FIXTURE = """# Enthought library imports.
from envisage.api import Plugin
from traits.api import List

# Microdrop package imports.
from user_help_plugin.consts import TUTORIALS, TutorialEntry

# Local imports.
from .consts import EXISTING_TUTORIAL_HTML_PATH, PKG


class FixturePlugin(Plugin):
    id = PKG + ".plugin"

    #: Help > Tutorials entries for this plugin's panes.
    tutorials = List(contributes_to=TUTORIALS)

    def _tutorials_default(self):
        return [
            TutorialEntry(
                title="Existing Tutorial",
                path=EXISTING_TUTORIAL_HTML_PATH,
            )
        ]
"""

#: Import layouts a line-based scan misreads: an import-like docstring line
#: and a parenthesised import closed with a trailing comment.
IMPORTS_FIXTURE = '''"""A module.

from the docstring, not an import
"""

from envisage.api import (
    Plugin,
)  # the base class


def helper():
    import os
'''


@pytest.fixture
def scaffold_root(tmp_path, monkeypatch):
    """An importable source root holding one plugin without tutorials."""
    package = tmp_path / FIXTURE_PLUGIN
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "consts.py").write_text(f"import os\n\nPKG = '{FIXTURE_PLUGIN}'\n")
    (package / "plugin.py").write_text(PLUGIN_FIXTURE)
    monkeypatch.syspath_prepend(str(tmp_path))

    yield tmp_path

    for module in [name for name in sys.modules if name.startswith(FIXTURE_PLUGIN)]:
        del sys.modules[module]


def _fixture_plugin_tutorials():
    plugin_module = importlib.import_module(f"{FIXTURE_PLUGIN}.plugin")

    return [
        (entry.title, entry.path) for entry in plugin_module.FixturePlugin().tutorials
    ]


def test_scaffold_builds_an_offline_page_and_contributes_it(scaffold_root):
    source = scaffold_tutorial(FIXTURE_PLUGIN, "demo", "Demo Tutorial", scaffold_root)
    page_path = source.with_name("demo.html")
    page = page_path.read_text(encoding="utf-8")

    assert find_network_references(page) == []
    assert "<title>Demo Tutorial</title>" in page
    assert 'id="ic-info"' in page
    assert _fixture_plugin_tutorials() == [("Demo Tutorial", page_path)]


def test_scaffold_adds_a_second_tutorial_to_the_same_plugin(scaffold_root):
    scaffold_tutorial(FIXTURE_PLUGIN, "demo", "Demo Tutorial", scaffold_root)
    source = scaffold_tutorial(
        FIXTURE_PLUGIN, "more", "More & Less Tutorial", scaffold_root
    )

    assert "<title>More &amp; Less Tutorial</title>" in source.read_text()
    assert [title for title, _path in _fixture_plugin_tutorials()] == [
        "Demo Tutorial",
        "More & Less Tutorial",
    ]


def test_scaffold_places_tutorials_in_a_section(scaffold_root):
    for slug in ("demo", "more"):
        scaffold_tutorial(
            FIXTURE_PLUGIN, slug, slug.title(), scaffold_root, False, "hardware"
        )

    plugin_module = importlib.import_module(f"{FIXTURE_PLUGIN}.plugin")
    orders = [entry.order for entry in plugin_module.FixturePlugin().tutorials]

    assert SECTIONS == [
        "start",
        "device",
        "protocols",
        "hardware",
        "analysis",
        "management",
        "reference",
    ]
    assert orders == [TUTORIAL_ORDER_HARDWARE, TUTORIAL_ORDER_HARDWARE]


def test_scaffold_adds_to_a_list_without_a_trailing_comma(scaffold_root):
    package = scaffold_root / FIXTURE_PLUGIN
    (package / "consts.py").write_text(CONSTS_WITH_TUTORIAL_FIXTURE)
    (package / "plugin.py").write_text(PLUGIN_WITH_TUTORIAL_FIXTURE)

    scaffold_tutorial(FIXTURE_PLUGIN, "more", "More Tutorial", scaffold_root, False)
    plugin_text = (package / "plugin.py").read_text()

    compile(plugin_text, "plugin.py", "exec")
    assert [title for title, _path in _fixture_plugin_tutorials()] == [
        "Existing Tutorial",
        "More Tutorial",
    ]


def test_scaffold_recognises_a_positional_entry(scaffold_root):
    package = scaffold_root / FIXTURE_PLUGIN
    positional = PLUGIN_WITH_TUTORIAL_FIXTURE.replace(
        'title="Existing Tutorial",\n                path=', '"Existing Tutorial", '
    )
    (package / "consts.py").write_text(CONSTS_WITH_TUTORIAL_FIXTURE)
    (package / "plugin.py").write_text(positional)

    scaffold_tutorial(FIXTURE_PLUGIN, "existing", "Existing", scaffold_root, False)

    assert (package / "plugin.py").read_text() == positional


def test_scaffold_refuses_an_unfamiliar_tutorials_declaration(scaffold_root):
    package = scaffold_root / FIXTURE_PLUGIN
    unfamiliar = PLUGIN_WITH_TUTORIAL_FIXTURE.replace(
        "List(contributes_to=TUTORIALS)", "List([], contributes_to=TUTORIALS)"
    ).replace("_tutorials_default", "_other_tutorials")
    (package / "consts.py").write_text(CONSTS_WITH_TUTORIAL_FIXTURE)
    (package / "plugin.py").write_text(unfamiliar)

    with pytest.raises(ValueError, match="by hand"):
        scaffold_tutorial(FIXTURE_PLUGIN, "more", "More", scaffold_root, False)

    assert (package / "plugin.py").read_text() == unfamiliar


def test_imports_go_after_the_last_top_level_import():
    lines = _add_imports(IMPORTS_FIXTURE, ["import json"], "m.py").split("\n")

    assert lines[lines.index(")  # the base class") + 1] == "import json"
    assert lines.count("import json") == 1


def test_imports_need_an_existing_import_to_follow():
    with pytest.raises(ValueError, match="by hand"):
        _add_imports('"""No imports."""\n\nX = 1\n', ["import json"], "m.py")


def test_scaffold_is_idempotent(scaffold_root):
    scaffold_tutorial(FIXTURE_PLUGIN, "demo", "Demo Tutorial", scaffold_root)
    files = sorted(scaffold_root.rglob("*.*"))
    before = {path: path.read_bytes() for path in files}

    scaffold_tutorial(FIXTURE_PLUGIN, "demo", "Demo Tutorial", scaffold_root)

    assert {path: path.read_bytes() for path in files} == before


def test_bundled_tutorials_reach_the_help_menu(monkeypatch):
    # An envisage Application installs its preferences as the process-wide
    # default node; restore it so later PreferencesHelper tests don't share it.
    monkeypatch.setattr(package_globals, "_default_preferences", None)

    # No listener made and no announcement sent: no Redis is needed.
    monkeypatch.setattr(
        "user_help_plugin.plugin.generate_class_method_dramatiq_listener_actor",
        lambda **kwargs: None,
    )
    monkeypatch.setattr(
        "user_help_plugin.plugin.help_availability_publisher",
        SimpleNamespace(publish=lambda payload: None),
    )

    help_plugin = UserHelpPlugin()
    application = Application(plugins=[help_plugin])
    application.start()
    contributors = [
        ImageViewerPlugin(),
        DropbotStatusAndControlsPlugin(),
        MockDropbotStatusPlugin(),
        OpendropStatusAndControlsPlugin(),
        PluggableProtocolTreePlugin(),
        DeviceViewerPlugin(),
        MicrodropPlugin(),
        PluginManagementPlugin(),
        SSHUIPlugin(),
    ]

    # Added, not started: contributions resolve without the plugins running.
    for plugin in contributors:
        application.add_plugin(plugin)

    entries = help_plugin.tutorial_catalog.entries

    for plugin in contributors:
        application.remove_plugin(plugin)

    application.stop()

    # The learning path: start here, device, protocols, hardware, analysis,
    # managing the app, reference.
    assert [entry.title for entry in entries] == [
        "Getting Started with MicroDrop",
        "How MicroDrop Works",
        "Practise without a DropBot",
        "Device Viewer Tutorial",
        "Device Files, Channels & Connections Tutorial",
        "Camera & Alignment Tutorial",
        "Recording Viewer Tutorial",
        "Zones Tutorial",
        "Protocol Tree Tutorial",
        "Protocol Files & Experiments Tutorial",
        "Dropbot Status & Controls Tutorial",
        "OpenDrop Tutorial",
        "Image Viewer Tutorial",
        "Image Analysis Tutorial",
        "Plugin Management Tutorial",
        "Preferences Tutorial",
        "SSH & Remote Backend Tutorial",
        "Shortcuts, Gamepad & Touch Assist Tutorial",
        "Help, Logs & Saved Files Tutorial",
    ]

    for entry in entries:
        page = entry.path.read_text(encoding="utf-8")

        assert find_network_references(page) == []
        assert len(page.encode("utf-8")) <= SIZE_BUDGET_BYTES


def test_ssh_remote_backend_tutorial_rebuilds_identically():
    assert is_up_to_date(SSH_REMOTE_BACKEND_SOURCE)


def test_camera_alignment_tutorial_rebuilds_identically():
    assert is_up_to_date(CAMERA_ALIGNMENT_SOURCE)


def test_dropbot_tutorial_rebuilds_identically():
    assert is_up_to_date(DROPBOT_SOURCE)


def test_opendrop_tutorial_rebuilds_identically():
    assert is_up_to_date(OPENDROP_SOURCE)


def test_practise_tutorial_rebuilds_identically():
    assert is_up_to_date(PRACTISE_SOURCE)


def test_getting_started_tutorial_rebuilds_identically():
    assert is_up_to_date(GETTING_STARTED_SOURCE)


def test_image_analysis_tutorial_rebuilds_identically():
    assert is_up_to_date(IMAGE_ANALYSIS_SOURCE)


def test_help_logs_storage_tutorial_rebuilds_identically():
    assert is_up_to_date(HELP_LOGS_STORAGE_SOURCE)


def test_how_microdrop_works_tutorial_rebuilds_identically():
    assert is_up_to_date(HOW_MICRODROP_WORKS_SOURCE)


def test_image_viewer_tutorial_rebuilds_identically():
    assert is_up_to_date(IMAGE_VIEWER_SOURCE)


def test_protocol_files_tutorial_rebuilds_identically():
    assert is_up_to_date(PROTOCOL_FILES_SOURCE)


def test_protocol_tree_tutorial_rebuilds_identically():
    assert is_up_to_date(PROTOCOL_TREE_SOURCE)


def test_shortcuts_tutorial_rebuilds_identically():
    assert is_up_to_date(SHORTCUTS_SOURCE)


def test_plugin_management_tutorial_rebuilds_identically():
    assert is_up_to_date(PLUGIN_MANAGEMENT_SOURCE)


def test_preferences_tutorial_rebuilds_identically():
    assert is_up_to_date(PREFERENCES_SOURCE)


def test_device_viewer_tutorial_rebuilds_identically():
    assert is_up_to_date(DEVICE_VIEWER_SOURCE)


def test_zones_tutorial_rebuilds_identically():
    assert is_up_to_date(ZONES_SOURCE)


def test_recording_viewer_tutorial_rebuilds_identically():
    assert is_up_to_date(RECORDING_VIEWER_SOURCE)


def _clip_page(clip="t_media/a.webm", poster=""):
    poster = f' poster="{poster}"' if poster else ""

    return f'<title>T</title><video data-clip{poster}><source src="{clip}"></video>'


def test_a_clip_in_the_media_folder_stays_a_sidecar(tmp_path):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "t_media" / "a.webm").write_bytes(b"clip")
    (tmp_path / "p.webp").write_bytes(b"still")
    page, _cache = render_tutorial(
        _clip_page(poster="p.webp"), tmp_path, {}, "t.src.html"
    )

    assert '<source src="t_media/a.webm">' in page
    assert 'poster="data:image/webp;base64,' in page


def test_a_media_clip_keeps_its_poster_as_a_sidecar(tmp_path):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "t_media" / "a.webm").write_bytes(b"clip")
    (tmp_path / "t_media" / "a.webp").write_bytes(b"still")
    source = (
        '<title>T</title><video data-clip data-media poster="t_media/a.webp">'
        '<source src="t_media/a.webm"></video>'
    )
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html")

    assert '<video data-clip data-media poster="t_media/a.webp">' in page
    assert "data:image/webp" not in page


@pytest.mark.parametrize("poster", ["p.webp", "t_media/missing.webp"])
def test_a_media_clip_poster_must_be_in_the_media_folder(tmp_path, poster):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "t_media" / "a.webm").write_bytes(b"clip")
    (tmp_path / "p.webp").write_bytes(b"still")
    source = (
        f'<title>T</title><video data-clip data-media poster="{poster}">'
        '<source src="t_media/a.webm"></video>'
    )

    with pytest.raises(TutorialBuildError, match="t_media|not found"):
        render_tutorial(source, tmp_path, {}, "t.src.html")


@pytest.mark.parametrize(
    "clip",
    ["a.webm", "other_media/a.webm", "t_media/../a.webm", "file:///t_media/a.webm"],
)
def test_a_clip_outside_the_media_folder_fails_the_build(tmp_path, clip):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "a.webm").write_bytes(b"clip")

    with pytest.raises(TutorialBuildError, match="t_media"):
        render_tutorial(_clip_page(clip), tmp_path, {}, "t.src.html")


def test_a_missing_clip_fails_the_build(tmp_path):
    (tmp_path / "t_media").mkdir()

    with pytest.raises(TutorialBuildError, match="not found"):
        render_tutorial(_clip_page(), tmp_path, {}, "t.src.html")


def test_a_network_clip_fails_the_build(tmp_path):
    source = _clip_page("https://example.com/a.webm")

    with pytest.raises(TutorialBuildError, match="Network"):
        render_tutorial(source, tmp_path, {}, "t.src.html")


def _sized_file(path, size):
    """Create ``path`` holding ``size`` bytes without writing them all."""
    with path.open("wb") as file:
        file.truncate(size)


def test_a_clip_over_budget_fails_the_build(tmp_path):
    (tmp_path / "t_media").mkdir()
    _sized_file(tmp_path / "t_media" / "a.webm", MEDIA_CLIP_BUDGET_BYTES + 1)

    with pytest.raises(TutorialBuildError, match="budget"):
        render_tutorial(_clip_page(), tmp_path, {}, "t.src.html")


def test_a_media_folder_over_budget_fails_the_build(tmp_path):
    folder = tmp_path / "t_media"
    folder.mkdir()
    (folder / "a.webm").write_bytes(b"clip")

    # Unreferenced files count too, so one large one tips the folder over.
    _sized_file(folder / "b.webm", MEDIA_FOLDER_BUDGET_BYTES)

    with pytest.raises(TutorialBuildError, match="t_media/ holds"):
        render_tutorial(_clip_page(), tmp_path, {}, "t.src.html")


def _still_page(still="t_media/a.webp"):
    return f'<title>T</title><img data-media src="{still}" alt="A chip" width="4">'


def test_a_media_still_stays_a_sidecar(tmp_path):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "t_media" / "a.webp").write_bytes(b"still")
    page, _cache = render_tutorial(_still_page(), tmp_path, {}, "t.src.html")

    assert '<img data-media src="t_media/a.webp" alt="A chip" width="4">' in page
    assert "data:image/webp" not in page


@pytest.mark.parametrize(
    "still",
    ["a.webp", "other_media/a.webp", "t_media/../a.webp", "file:///t_media/a.webp"],
)
def test_a_media_still_outside_the_media_folder_fails_the_build(tmp_path, still):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "a.webp").write_bytes(b"still")

    with pytest.raises(TutorialBuildError, match="t_media"):
        render_tutorial(_still_page(still), tmp_path, {}, "t.src.html")


def test_a_missing_media_still_fails_the_build(tmp_path):
    (tmp_path / "t_media").mkdir()

    with pytest.raises(TutorialBuildError, match="not found"):
        render_tutorial(_still_page(), tmp_path, {}, "t.src.html")


def test_a_media_still_over_budget_fails_the_build(tmp_path):
    (tmp_path / "t_media").mkdir()
    _sized_file(tmp_path / "t_media" / "a.webp", MEDIA_CLIP_BUDGET_BYTES + 1)

    with pytest.raises(TutorialBuildError, match="budget"):
        render_tutorial(_still_page(), tmp_path, {}, "t.src.html")


def test_a_plain_image_is_still_inlined(tmp_path):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "t_media" / "a.webp").write_bytes(b"still")
    source = '<title>T</title><img src="t_media/a.webp" alt="A chip">'
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html")

    assert '<img src="data:image/webp;base64,' in page
    assert 'src="t_media/a.webp"' not in page


def _linked_page(document="t_media/r.html"):
    return f'<title>T</title><p><a data-media href="{document}">Open the report</a></p>'


def test_a_linked_document_stays_a_sidecar(tmp_path):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "t_media" / "r.html").write_text(
        '<script src="https://cdn.example/x.js">'
    )
    page, _cache = render_tutorial(_linked_page(), tmp_path, {}, "t.src.html")

    # The link is checked, not the document it opens: its own network loads
    # are not the page's.
    assert '<a data-media href="t_media/r.html">Open the report</a>' in page


@pytest.mark.parametrize(
    "document",
    ["r.html", "other_media/r.html", "t_media/../r.html", "file:///t_media/r.html"],
)
def test_a_linked_document_outside_the_media_folder_fails_the_build(tmp_path, document):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "r.html").write_text("report")

    with pytest.raises(TutorialBuildError, match="t_media"):
        render_tutorial(_linked_page(document), tmp_path, {}, "t.src.html")


def test_a_missing_linked_document_fails_the_build(tmp_path):
    (tmp_path / "t_media").mkdir()

    with pytest.raises(TutorialBuildError, match="not found"):
        render_tutorial(_linked_page(), tmp_path, {}, "t.src.html")


def test_a_linked_document_counts_in_the_folder_budget(tmp_path):
    (tmp_path / "t_media").mkdir()
    _sized_file(tmp_path / "t_media" / "r.html", MEDIA_FOLDER_BUDGET_BYTES + 1)

    with pytest.raises(TutorialBuildError, match="budget"):
        render_tutorial(_linked_page(), tmp_path, {}, "t.src.html")


def test_a_plain_link_is_not_checked(tmp_path):
    source = '<title>T</title><a href="t_media/nowhere.html">gone</a>'
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html")

    assert 'href="t_media/nowhere.html"' in page


def test_the_standalone_copy_inlines_every_sidecar_file(tmp_path):
    folder = tmp_path / "t_media"
    folder.mkdir()
    (folder / "a.webm").write_bytes(b"clip")
    (folder / "a.webp").write_bytes(b"still")
    (folder / "r.html").write_text("report")
    source = (
        '<title>T</title><video data-clip data-media poster="t_media/a.webp">'
        '<source src="t_media/a.webm"></video>'
        '<img data-media src="t_media/a.webp" alt="A chip">'
        '<a data-media href="t_media/r.html">Open</a>'
        f"<p>{'x' * SIZE_BUDGET_BYTES}</p>"
    )
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html", standalone=True)

    # Over the page budget, yet built: the single-file copy is exempt.
    assert "t_media/" not in page
    assert '<source src="data:video/webm;base64,' in page
    assert 'src="data:image/webp;base64,' in page
    assert 'poster="data:image/webp;base64,' in page
    assert 'href="data:text/html;base64,' in page


def test_build_standalone_writes_a_second_file(tmp_path):
    (tmp_path / "t_media").mkdir()
    (tmp_path / "t_media" / "a.webp").write_bytes(b"still")
    source = tmp_path / "t.src.html"
    source.write_text('<title>T</title><img data-media src="t_media/a.webp" alt="A">')
    out = tmp_path / "shared" / "t.html"
    out.parent.mkdir()

    assert main([str(source), "--standalone", str(out)]) == 0
    assert 'src="t_media/a.webp"' in (tmp_path / "t.html").read_text(encoding="utf-8")
    assert 'src="data:image/webp;base64,' in out.read_text(encoding="utf-8")


def test_a_page_over_budget_fails_the_build(tmp_path):
    source = f"<title>T</title><p>{'x' * SIZE_BUDGET_BYTES}</p>"

    with pytest.raises(TutorialBuildError, match="budget"):
        render_tutorial(source, tmp_path, {}, "t.src.html")


def test_a_page_never_built_is_not_up_to_date(tmp_path):
    source = tmp_path / "t.src.html"
    source.write_text("<title>T</title>")

    assert not is_up_to_date(source)


def test_unknown_icon_constant_fails_the_build(tmp_path):
    source = '<title>T</title><i data-glyph="ICON_NO_SUCH_THING"></i>'

    with pytest.raises(TutorialBuildError, match="ICON_NO_SUCH_THING"):
        render_tutorial(source, tmp_path, {}, "t.src.html")


def test_build_tool_imports_without_qt():
    probe = (
        "import sys, examples.tutorials.build_tutorial; "
        "sys.exit(any(name.startswith(('PySide6', 'pyface.qt')) "
        "for name in sys.modules))"
    )

    assert subprocess.run([sys.executable, "-c", probe], cwd=SRC_ROOT).returncode == 0


def test_network_reference_fails_the_build(tmp_path):
    source = '<title>T</title><img src="https://example.com/a.png">'

    with pytest.raises(TutorialBuildError):
        render_tutorial(source, tmp_path, {}, "t.src.html")


@pytest.mark.parametrize(
    "markup",
    [
        '<IMG SRC="HTTPS://example.com/a.png">',
        '<img srcset="a.png 1x, //example.com/a.png 2x">',
        '<img src="&#104;ttps://example.com/a.png">',
        '<img src="ht&#9;tps://example.com/a.png">',
        '<video poster="https://example.com/p.png"></video>',
        '<object data="https://example.com/a.svg"></object>',
        '<form action="https://example.com/submit"></form>',
        '<link rel="stylesheet" href="//example.com/a.css">',
        '<div style="background: URL(https://example.com/a.png)"></div>',
        '<style>@import "theme.css";</style>',
    ],
)
def test_network_references_are_found(markup):
    assert find_network_references(markup) != []


@pytest.mark.parametrize(
    "markup",
    [
        '<a href="https://example.com/docs">docs</a>',
        "<p>Write url(https://example.com) or @import in a stylesheet.</p>",
        '<img src="data:image/png;base64,AAAA" alt="">',
        '<svg><use href="#ic-info"/></svg>',
    ],
)
def test_links_and_prose_are_not_network_references(markup):
    assert find_network_references(markup) == []


def test_inline_svg_merges_its_class_and_needs_no_alt(tmp_path):
    svg = '<?xml version="1.0"?>\n<svg class="own" viewBox="0 0 1 1"></svg>'
    (tmp_path / "f.svg").write_text(svg)
    source = '<title>T</title><img data-inline src="f.svg" class="a&amp;b">'
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html")

    assert '<svg class="a&amp;b own" viewBox="0 0 1 1"></svg>' in page


def test_script_sources_fail_the_build(tmp_path):
    source = '<title>T</title><script src="local.js"></script>'

    with pytest.raises(TutorialBuildError, match="script src"):
        render_tutorial(source, tmp_path, {}, "t.src.html")


def test_style_attributes_are_kept(tmp_path):
    source = '<title>T</title><style media="print">p { color: red; }</style>'
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html")

    assert '<style media="print">\np { color: red; }\n</style>\n</head>' in page


def test_term_facts_become_a_definition_list(tmp_path):
    source = (
        "<title>T</title><section data-term id='a' data-where='here'>"
        "<h3>A</h3><div data-what>x</div><div data-typical>y</div></section>"
    )
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html")

    assert '<article class="term" id="a">' in page
    assert '<h3>A <span class="where">here</span></h3>' in page
    assert '<dl class="facts"><dt>What it is</dt><dd>x</dd>' in page
    assert "<dt>Typical value</dt><dd>y</dd></dl></article>" in page


def test_an_svg_title_stays_in_its_svg(tmp_path):
    source = "<title>T</title><svg><title>Drawing</title></svg>"
    page, _cache = render_tutorial(source, tmp_path, {}, "t.src.html")

    assert "<title>T</title>" in page
    assert "<svg><title>Drawing</title></svg>" in page


def test_glyph_tracer_outlines_an_icon_constant():
    glyph = trace_glyphs(["ICON_DROP_EC"])["drop_ec"]

    assert glyph["d"].startswith("M")
    assert read_symbols(symbol_markup("drop_ec", glyph)) == {"drop_ec": glyph}
