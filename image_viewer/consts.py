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
import re
from pathlib import Path

# Third-party imports.
from pydantic import BaseModel, ConfigDict, Field

# Microdrop package imports.
from device_viewer.consts import PROTOCOL_RUNNING
from notifications.consts import NotificationCategorySpec

# Microdrop utils imports.
from microdrop_utils.dramatiq_pub_sub_helpers import ValidatedTopicPublisher

# This module's package.
PKG = ".".join(__name__.split(".")[:-1])
PKG_name = PKG.title().replace("_", " ")

#: Request: show the image file at ``path`` in the Image Viewer, its pane
#: raised where it is, or popped out when closed (ShowImageRequest). The
#: camera's photo cards send it from their Show button.
SHOW_IMAGE = "ui/image_viewer/show_image"


class ShowImageRequest(BaseModel):
    """The SHOW_IMAGE payload."""

    #: Built on first use, not at launch.
    model_config = ConfigDict(defer_build=True)

    #: The image file to show.
    path: str = Field(min_length=1)

    #: The asking process's SESSION_LISTENER_QUEUE
    #: (``microdrop_utils.listener_queue``), whose file ``path`` is: any
    #: other process, such as one at the other end of a remote join, ignores
    #: the request. Empty, every process acts on it.
    origin: str = ""


show_image_publisher = ValidatedTopicPublisher(
    topic=SHOW_IMAGE, validator_class=ShowImageRequest
)

#: The viewer reads capture files straight off disk; its topics are
#: whether a protocol is running, while which it runs lighter, and
#: requests to show an image.
LISTENER_NAME = f"{PKG}_listener"
ACTOR_TOPIC_DICT = {LISTENER_NAME: [PROTOCOL_RUNNING, SHOW_IMAGE]}

#: The Image Viewer and ROI Intensities dock panes. The run configuration
#: declares them too, so their placeholders exist before this plugin loads.
DOCK_PANE_ID = f"{PKG}.dock_pane"
DOCK_PANE_NAME = "Image Viewer"
ROI_PLOT_DOCK_PANE_ID = f"{PKG}.roi_plot_dock_pane"
ROI_PLOT_DOCK_PANE_NAME = "ROI Intensities"

# ---------------------------------------------------------------------------
# Extension point: filename-derived filters for the image list (e.g. the
# fluorescence plugin's LED-wavelength filter). Contributions are objects
# with:
#   name: str                 # dropdown label and the ROI CSV column name
#   tooltip: str              # dropdown tooltip
#   classify(path) -> str     # the path's value, '' when it has none
# The first contribution drives the filter dropdown; with none contributed
# the dropdown is hidden. Resolved on every rescan, so a hot-loaded plugin's
# filter appears without reopening the pane.
# ---------------------------------------------------------------------------
IMAGE_FILTERS = f"{PKG}.image_filters"

#: Bundled plain-language guide to the ROI analysis terms, opened from the
#: Help menu. Self-contained HTML (no network), so it works offline.
ANALYSIS_HELP_HTML_PATH = Path(__file__).parent / "resources" / "analysis_help.html"

#: Help > Tutorials page on browsing and displaying captures, built from
#: resources/image_viewer.src.html.
IMAGE_VIEWER_TUTORIAL_HTML_PATH = (
    Path(__file__).parent / "resources" / "image_viewer.html"
)

#: Preferences node for the viewer's own settings.
PREFERENCES_PATH = "microdrop.image_viewer"

#: ImageViewerPreferences traits that tune image analysis: the ones another
#: plugin may read or change by name (the MCP plugin's preference tools).
ANALYSIS_PREFERENCE_NAMES = (
    "ai_significance",
    "ai_min_size",
    "ai_max_size",
    "ai_drift_interval",
    "rim_width_px",
    "rim_search_px",
    "ring_gap_px",
    "ring_thickness_px",
    "rolling_ball_radius_px",
    "ai_normalize_low_percentile",
    "ai_normalize_high_percentile",
    "ai_detect_grid_target_points",
    "ai_detect_min_mask_area_px",
    "ai_detect_max_mask_area_fraction",
    "rim_gap_seconds",
    "rim_gap_search_px",
    "rim_smooth_frames",
    "clip_saturated_fraction",
    "clip_neighborhood_half_px",
    "ai_encode_work_width_px",
    "ai_cache_size",
    "ai_decode_max_workers",
    "roi_batch_protocol_workers",
)

#: Settings the viewer inherited from the fluorescence plugin, which kept
#: them on the shared Peripheral Settings node: ImageViewerPreferences trait
#: -> legacy key. Copied over once so saved fit presets and calibrations
#: survive the move.
LEGACY_PREFERENCE_KEYS = {
    "last_scale_metres_per_px": (
        "microdrop.peripheral_settings.fluorescence_last_scale_metres_per_px"
    ),
    "last_scale_unit": "microdrop.peripheral_settings.fluorescence_last_scale_unit",
    "fit_presets": "microdrop.peripheral_settings.fluorescence_fit_presets",
    "ai_use_gpu": "microdrop.peripheral_settings.fluorescence_ai_use_gpu",
    "ai_model": "microdrop.peripheral_settings.fluorescence_ai_model",
    "auto_contrast": (
        "microdrop.peripheral_settings.fluorescence_viewer_auto_contrast"
    ),
    "window_min": "microdrop.peripheral_settings.fluorescence_viewer_window_min",
    "window_max": "microdrop.peripheral_settings.fluorescence_viewer_window_max",
}

# Viewer settings persisted across sessions (the display window, the
# notes' Autosave, the file types the File type filter hides and the
# Folder depth filter): model trait -> ImageViewerPreferences trait.
# window_max restores BEFORE window_min: window_min's upper bound rides
# window_max, so the reverse order could reject a stored min above the
# not-yet-restored max.
PERSISTED_VIEWER_TRAITS = {
    "auto_contrast": "auto_contrast",
    "window_max": "window_max",
    "window_min": "window_min",
    "autosave_notes": "autosave_notes",
    "hidden_file_types": "hidden_file_types",
    "folder_depth": "folder_depth",
}

#: The Folder depth filter's choices: how many folder levels below the
#: browsed folder discovery walks — "Any" (every level, the default), or
#: 0 (only the browsed folder's own images) up to FOLDER_DEPTH_MAX.
FOLDER_DEPTH_ANY = "Any"
FOLDER_DEPTH_MAX = 10
FOLDER_DEPTH_CHOICES = (FOLDER_DEPTH_ANY, *map(str, range(FOLDER_DEPTH_MAX + 1)))

#: The Folder depth dropdown's label of each choice.
FOLDER_DEPTH_LABELS = {
    FOLDER_DEPTH_ANY: "Any",
    "0": "This folder only",
    "1": "1 level",
    **{str(depth): f"{depth} levels" for depth in range(2, FOLDER_DEPTH_MAX + 1)},
}

#: Filename patterns counted as viewable images when browsing a folder.
IMAGE_PATTERNS = (
    "*.png",
    "*.tif",
    "*.tiff",
    "*.jpg",
    "*.jpeg",
    "*.jp2",
    "*.j2k",
    "*.bmp",
)

#: The image file types the Experiments section's File type filter offers,
#: in its order: a PNG's by the bit depth its header declares, every other
#: one's by its extension.
FILE_TYPE_PNG_16_BIT = "PNG 16-bit"
FILE_TYPE_PNG_8_BIT = "PNG 8-bit"
FILE_TYPE_JPEG = "JPEG"
FILE_TYPE_JPEG_2000 = "JPEG 2000"
FILE_TYPE_TIFF = "TIFF"
FILE_TYPE_BMP = "BMP"
IMAGE_FILE_TYPES = (
    FILE_TYPE_PNG_16_BIT,
    FILE_TYPE_PNG_8_BIT,
    FILE_TYPE_JPEG,
    FILE_TYPE_JPEG_2000,
    FILE_TYPE_TIFF,
    FILE_TYPE_BMP,
)

#: Lower-case extensions: PNG's, which its bit depth splits in two;
#: JPEG 2000's, which Qt has no reader for (OpenCV decodes them); and
#: every other type's.
PNG_SUFFIX = ".png"
JPEG_2000_SUFFIXES = (".jp2", ".j2k")
FILE_TYPE_OF_SUFFIX = {
    ".jpg": FILE_TYPE_JPEG,
    ".jpeg": FILE_TYPE_JPEG,
    ".jp2": FILE_TYPE_JPEG_2000,
    ".j2k": FILE_TYPE_JPEG_2000,
    ".tif": FILE_TYPE_TIFF,
    ".tiff": FILE_TYPE_TIFF,
    ".bmp": FILE_TYPE_BMP,
}

#: Most bits per channel a PNG may hold and still count as 8-bit.
PNG_8_BIT_MAX_BITS = 8

#: Qt has no JPEG 2000 reader, so a JPEG 2000 file's dimensions and pixel
#: format come from its codestream's SIZ marker segment instead: the SOC
#: and SIZ markers that open the codestream, how far into the file they
#: are looked for (a JP2 file's header boxes come first), and the segment's
#: fields (Lsiz, Rsiz, the image and tile geometry, the component count
#: and the first component's Ssiz).
JPEG_2000_SIZ_START = b"\xff\x4f\xff\x51"
JPEG_2000_HEADER_SCAN_BYTES = 64 * 1024
JPEG_2000_SIZ_FORMAT = ">HH8IHB"

#: The colour model a JPEG 2000 file's component count stands for.
JPEG_2000_COLOUR_MODELS = {1: "grayscale", 3: "RGB", 4: "RGBA"}

#: Rescan cadence for newly landed captures / experiment switches (ms).
DISCOVERY_POLL_INTERVAL_MS = 2_000
#: Longest discovery goes without walking the captures tree even though
#: no folder's mtime moved: some filesystems (FAT, some network shares)
#: never update a folder's mtime when files land in it (s).
DISCOVERY_FULL_WALK_INTERVAL_S = 30.0
#: The folder the logger plugin writes into every experiment, the only
#: content a pruned experiment may hold (discovery.prunable_experiments).
EXPERIMENT_LOGS_DIR_NAME = "logs"
#: What File › Prune Experiments does: its tooltip and status-bar text.
PRUNE_EXPERIMENTS_DESCRIPTION = (
    "Move every experiment folder that holds only a logs directory and no "
    "captures or other data to the Recycle Bin / Trash"
)
#: The feature and package named when an out-of-date environment lacks
#: send2trash (microdrop_utils.environment_update_dialog).
TRASH_FEATURE = "Sending experimental folders to the Trash"
TRASH_PACKAGE = "send2trash"
#: The kind of notification Prune Experiments posts, finished or stopped.
PRUNE_EXPERIMENTS_CATEGORY_ID = f"{PKG}.prune_experiments"
IMAGE_VIEWER_CATEGORIES = [
    NotificationCategorySpec(
        id=PRUNE_EXPERIMENTS_CATEGORY_ID,
        group=PKG_name,
        label="Prune Experiments",
        description="File › Prune Experiments finished or stopped.",
    ),
]
#: Auto-advance cadence while the slideshow is playing (ms).
SLIDESHOW_INTERVAL_MS = 1_500
#: The notes sidecar inside each experiment folder (experiment_notes) —
#: or, image notes only, a browsed folder outside every experiment —
#: and the suffix a save appends to an unreadable one it sets aside.
EXPERIMENT_NOTES_FILENAME = "experiment_notes.json"
UNREADABLE_SUFFIX = ".unreadable"
#: The sidecar's keys: the favourite mark (a bool), the experiment's
#: notes (text), and the image notes (image path relative to the
#: sidecar's folder, with forward slashes -> text).
FAVOURITE_KEY = "favourite"
NOTES_KEY = "notes"
IMAGE_NOTES_KEY = "image_notes"
#: Prefix of a favourite's label in the Experiment dropdown.
FAVOURITE_LABEL_PREFIX = "★ "
#: The sidecar's tags: a list of {name, colour} objects under TAGS_KEY,
#: each colour a "#rrggbb" hex string, kept with the experiment so its
#: folder is self-contained.
TAGS_KEY = "tags"
TAG_NAME_KEY = "name"
TAG_COLOR_KEY = "color"
#: Between an experiment's name and its tags in the Experiment dropdown.
TAG_LABEL_SEPARATOR = " · "
#: Colours a new tag is offered, in turn (GitHub's label defaults), and
#: the one a tag with an unreadable colour is shown in.
TAG_COLOR_PALETTE = (
    "#d73a4a",
    "#0075ca",
    "#a2eeef",
    "#7057ff",
    "#008672",
    "#e4e669",
    "#d876e3",
    "#fbca04",
    "#0e8a16",
    "#b60205",
)
TAG_FALLBACK_COLOR = "#cfd3d7"
#: The reusable tag catalogue's own file in the application home, a JSON
#: ``{name: colour}`` object. Only the image viewer writes it, the moment
#: the catalogue changes: every frontend and backend process saves its
#: start-time copy of preferences.ini when it stops, which would undo a
#: catalogue kept there.
TAG_CATALOGUE_FILENAME = "image_viewer_tag_catalogue.json"
#: A tag colour as stored: "#" and six hex digits.
TAG_COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")
#: Relative luminance above which black text reads better than white on a
#: colour (where the two contrast ratios cross, per WCAG).
DARK_TEXT_LUMINANCE = 0.179
#: An experiment search's terms: a ``/pattern/`` (spaces and all) or a run
#: of non-space characters.
SEARCH_TERM_PATTERN = re.compile(r"(?<!\S)/.+?/(?!\S)|\S+")
#: A metadata query's terms: ``key:value`` (with a quoted, ``/regex/``, or
#: bare value), a quoted phrase, a ``/pattern/``, or a run of non-space
#: characters (which also captures bare ``key>=value`` numeric comparisons
#: and plain words). Keys start with a letter or underscore so bare
#: timestamps (``14:03:27``) stay plain-text terms.
METADATA_TERM_PATTERN = re.compile(
    r"""
    (?<!\S)(?:
        [A-Za-z_][A-Za-z0-9_.\-*?]*:(?:"[^"]*"|'[^']*'|/.+?/(?!\S)|\S*)
        | "[^"]*"
        | '[^']*'
        | /.+?/(?!\S)
        | \S+
    )
    """,
    re.VERBOSE,
)
#: Characters that make a search term a glob over the whole name.
GLOB_WILDCARDS = frozenset("*?[")
#: Titles of the dialogs reporting a sidecar that could not be saved.
EXPERIMENT_NOTES_TITLE = "Experiment notes"
IMAGE_NOTES_TITLE = "Image notes"
EXPERIMENT_TAGS_TITLE = "Experiment tags"
#: Quiet after the last keystroke before notes are autosaved (s);
#: showing other notes or closing the viewer saves at once, autosave on
#: or off.
NOTES_SAVE_DEBOUNCE_S = 0.5
#: Text lines a notes box shows at least (the Experiment Notes box's);
#: its grip drags it taller.
NOTES_MIN_LINES = 9
#: What a notes box's Bullets button puts before a line.
NOTES_BULLET = "• "
#: Text lines the Metadata section's image notes box shows at least.
IMAGE_NOTES_MIN_LINES = 4
#: A notes box's saved / unsaved hint.
NOTES_SAVED_TEXT = "Saved"
NOTES_UNSAVED_TEXT = "Unsaved changes"

#: strftime format of the UTC stamp embedded in capture filenames
#: (discovery.utc_stamp writes it; discovery.capture_timestamp parses it
#: back).
CAPTURE_TIMESTAMP_FORMAT = "%Y_%m_%d-%H_%M_%S"

#: PNG text-chunk key of the JSON capture details the fluorescence
#: plugin embeds in every capture, and the field in it naming the
#: protocol step the capture was taken in (e.g. "1.2"; null in free
#: mode). Mirrors CAPTURE_METADATA_KEY in the fluorescence plugin's
#: fluorescence_controls_ui/consts.py, which the viewer cannot import.
CAPTURE_METADATA_KEY = "CaptureDetails"
CAPTURE_STEP_ID_FIELD = "step_dotted_id"

#: Capture files whose protocol step is remembered at once, keyed by
#: (path, mtime) — comfortably more than one experiment's captures.
CAPTURE_STEP_CACHE_SIZE = 8192

#: Decoded frames kept in the viewer's navigation cache. Full 16-bit
#: frames run ~20 MB decoded, so this bounds the cache near 160 MB while
#: making back-and-forth seeking over recent frames instant.
IMAGE_CACHE_FRAMES = 8

#: One wheel notch's zoom on the image canvas: default factor going in
#: (going out is its reciprocal) and the range the Advanced setting
#: allows. 1.05 is barely perceptible per notch; 2.0 doubles per notch.
IMAGE_ZOOM_STEP_DEFAULT = 1.25
IMAGE_ZOOM_STEP_BOUNDS = (1.05, 2.0)

#: The perspective window's device-outline alignment reference: default
#: colour, and opacity bounds and default as percentages.
DEVICE_OUTLINE_COLOR = "#00e5ff"
DEVICE_OUTLINE_ALPHA_BOUNDS_PCT = (0, 100)
DEVICE_OUTLINE_ALPHA_PCT = 80

#: The device-outline dropdown's entry for drawing no outline.
NO_DEVICE_OUTLINE_LABEL = "None"

#: Device-outline settings persisted across sessions: DeviceOutlineReference
#: trait -> ImageViewerPreferences trait.
PERSISTED_DEVICE_OUTLINE_TRAITS = {
    "svg_path": "device_outline_svg",
    "alpha": "device_outline_alpha",
    "color": "device_outline_color",
}

# ---------------------------------------------------------------------------
# Keyboard shortcuts: the one table the image view's key dispatch, the
# toolbar tooltips and the cheat sheet all read. They act while the image
# view has keyboard focus.
# ---------------------------------------------------------------------------

#: Cheat sheet sections, in display order, and its window title.
KEYBOARD_SHORTCUT_GROUPS = ("Draw", "Modes", "Images", "Actions", "View", "Help")
KEYBOARD_SHORTCUTS_TITLE = "Image Viewer Keyboard Shortcuts"

#: (key sequence, action, description, group) rows; sequences are unique,
#: so a second key for one action gets an "_alt" / "_equal" action of its
#: own. Esc is the canvas layer's (it puts an armed draw tool away) and is
#: listed for the cheat sheet only.
KEYBOARD_SHORTCUTS = (
    ("O", "draw_ellipse", "Draw ellipse tool (O for oval)", "Draw"),
    ("B", "draw_box", "Draw box tool", "Draw"),
    ("C", "draw_capsule", "Draw capsule tool", "Draw"),
    ("P", "draw_polygon", "Draw polygon (contour) tool", "Draw"),
    ("M", "toggle_negative_mode", "Toggle negative-mask mode", "Draw"),
    ("E", "toggle_edit_mode", "Toggle Edit mode", "Modes"),
    ("V", "toggle_show_rois", "Show / hide the ROI overlay", "Modes"),
    ("Esc", "escape", "Put the draw tool away", "Modes"),
    ("Right", "next_image", "Next image", "Images"),
    ("Left", "previous_image", "Previous image", "Images"),
    ("Shift+Right", "next_experiment", "Next experiment", "Images"),
    ("Shift+Left", "previous_experiment", "Previous experiment", "Images"),
    (
        "X",
        "toggle_exclude_image",
        "Toggle excluding the shown image from analysis",
        "Images",
    ),
    ("Ctrl+C", "copy_roi", "Copy the selected ROI", "Actions"),
    ("Ctrl+V", "paste_roi", "Paste the copied ROI", "Actions"),
    ("Del", "delete_roi", "Delete the selected ROI from the shown image", "Actions"),
    ("Ctrl+Z", "undo", "Undo", "Actions"),
    ("Ctrl+Y", "redo", "Redo", "Actions"),
    ("Ctrl+Shift+Z", "redo_alt", "Redo", "Actions"),
    ("Ctrl+Return", "calculate", "Calculate (run the batch)", "Actions"),
    ("Ctrl++", "zoom_in", "Zoom in", "View"),
    ("Ctrl+=", "zoom_in_equal", "Zoom in", "View"),
    ("Ctrl+-", "zoom_out", "Zoom out", "View"),
    ("Ctrl+0", "fit_view", "Fit the image to the pane", "View"),
    ("F1", "show_shortcuts", "Show keyboard shortcuts", "Help"),
    ("Ctrl+/", "show_shortcuts_alt", "Show keyboard shortcuts", "Help"),
)

#: The draw and mode keys, which do nothing while a contour is being
#: traced: switching tool or mode there would abandon or recolour it.
SHORTCUTS_INERT_WHILE_TRACING = frozenset(
    {
        "draw_ellipse",
        "draw_box",
        "draw_capsule",
        "draw_polygon",
        "toggle_negative_mode",
        "toggle_edit_mode",
        "toggle_show_rois",
    }
)
