# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Qt-free HasTraits model for the image viewer pane: the browsed folder,
its discovered images, the loaded pixel data, the display window, and the
slideshow state. Mutated only on the GUI thread (button events, timers,
the controller's loader), so no Qt bridging is needed.
"""

# Standard library imports.
from pathlib import Path

# Enthought library imports.
from traits.api import (
    Any,
    Bool,
    Button,
    Dict,
    Directory,
    Enum,
    Event,
    HasTraits,
    Instance,
    Int,
    List,
    Property,
    Range,
    Set,
    Str,
    cached_property,
    observe,
)
from traits.observation.api import parse

# Microdrop style imports.
from microdrop_style.icons.icons import ICON_CHEVRON_LEFT, ICON_CHEVRON_RIGHT

# Microdrop utils imports.
from microdrop_utils.traitsui_qt_helpers import RangeWithViewHints

# Local imports.
from .analysis.roi_model import RoiAnalysisModel, roi_analysis_model
from .consts import (
    FOLDER_DEPTH_ANY,
    FOLDER_DEPTH_CHOICES,
    IMAGE_FILE_TYPES,
    IMAGE_ZOOM_STEP_BOUNDS,
    IMAGE_ZOOM_STEP_DEFAULT,
    PERSISTED_VIEWER_TRAITS,
)
from .discovery import NO_IMAGE_GROUP, UNGROUPED_BURST, merge_image_groups
from .experiment_notes import experiment_label
from .file_types import count_file_types, filter_image_groups
from .image_filters import (
    filter_image_groups_by_queries,
    matches_name_filter,
    matches_search_term,
)
from .metadata import NO_METADATA_TEXT
from .notes_model import NotesModel
from .preferences import ImageViewerPreferences
from .tags_model import ExperimentTagsModel

#: The image filter's no-filter choice.
IMAGE_FILTER_ALL = "All"

#: The Subdirectory selector's every-group choice (the default).
IMAGE_GROUP_ALL = "All"

#: The capture-session dropdown's no-filter choice (spans every session).
BURST_FILTER_ALL = "All"


#: Ceiling of a 16-bit capture, the deepest frame the cameras
#: produce; the contrast window slides inside it.
UINT16_MAX = 65535.0

#: Default white point: raw fluorescence sits far below the 16-bit
#: ceiling, so opening at full range would show a black frame.
DEFAULT_WINDOW_MAX = 10000.0


#: Alias kept for experiment-search callers; image name filtering shares the
#: exact same rule.
matches_experiment_filter = matches_name_filter

__all__ = [
    "BURST_FILTER_ALL",
    "DEFAULT_WINDOW_MAX",
    "IMAGE_FILTER_ALL",
    "IMAGE_GROUP_ALL",
    "ImageViewerModel",
    "UINT16_MAX",
    "matches_experiment_filter",
    "matches_search_term",
    "persisted_viewer_value",
]


def persisted_viewer_value(model_trait, stored):
    """The value to restore ``model_trait`` to from its stored preference.

    The folder depth preference is a free string (an edited ini or a later
    build can leave a depth no longer offered), so one outside
    FOLDER_DEPTH_CHOICES falls back to FOLDER_DEPTH_ANY.
    """
    if model_trait == "folder_depth" and stored not in FOLDER_DEPTH_CHOICES:
        return FOLDER_DEPTH_ANY

    return stored


class ImageViewerModel(HasTraits):
    """State for the captured-image viewer (16-bit aware)."""

    #: Folder being browsed. '' follows the current experiment's raw-captures
    #: folder; the folder button points it elsewhere.
    directory = Directory()

    #: The RESOLVED folder the last rescan looked at (the experiment's
    #: captures dir when ``directory`` is ''); display-only — drives the
    #: dock pane's "Name - folder" title.
    browsed_directory = Str()

    #: Section collapse toggles (controls-pane parity; not persisted).
    #: Experiments, Analysis Exclusion, Contrast, Metadata and Experiment
    #: Notes start collapsed — the occasional affordances, not the everyday
    #: view (and the portable's 800 px panel can't spare the sidebar height).
    show_experiments = Bool(False)
    show_bursts = Bool(True)
    show_images = Bool(True)
    show_exclusion = Bool(False)
    show_contrast = Bool(False)
    show_metadata = Bool(False)
    show_experiment_notes = Bool(False)
    show_experiment_filters = Bool(False)

    #: The Metadata section's Image Notes box collapses on its own
    #: chevron; it starts open.
    show_image_notes = Bool(True)

    #: The advanced-settings rows under the image (background ring,
    #: rolling ball, and the AI detection options) collapse under one
    #: "Advanced" chevron to reclaim vertical space.
    show_advanced_settings = Bool(True)

    #: The Advanced block's two sub-sections each collapse on their own
    #: chevron too; both start open, like the block itself.
    show_measurement_settings = Bool(True)
    show_ai_settings = Bool(True)

    #: One wheel notch's zoom factor on the image canvas (zooming out
    #: uses the reciprocal) — the Advanced group's sensitivity setting.
    zoom_step = Range(*IMAGE_ZOOM_STEP_BOUNDS, IMAGE_ZOOM_STEP_DEFAULT)

    #: Master toggle: the whole selector sidebar collapses to the left
    #: edge (device-viewer chevron parity).
    show_sidebar = Bool(True)

    #: The full-height chevron button that flips ``show_sidebar``.
    toggle_sidebar_button = Button()

    #: The chevron glyph, pointing the way the sidebar will move.
    sidebar_glyph = Property(Str, observe="show_sidebar")

    #: Experiment folders that hold captures: ``[(name, captures_path), ...]``
    #: oldest first (discovery.discover_experiments). Selecting one repoints
    #: the viewer at that experiment's captures (``directory``).
    experiments = List()
    experiment_names = Property(List(Str), observe="experiments.items")
    selected_experiment = Str()
    experiment_index = Int(0)
    experiment_number = Property(Int, observe="experiment_index")
    max_experiment_number = Property(Int, observe="experiments.items")

    #: Text typed into the Experiment search box; empty shows every
    #: experiment.
    experiment_filter = Str()

    #: The experiment on screen: the one whose folder holds the browsed
    #: folder (the ongoing experiment's captures at startup and after
    #: Home), '' for a folder outside every experiment. Its favourite mark
    #: and notes are the ones shown and edited.
    displayed_experiment = Property(Str, observe="browsed_directory, experiments.items")

    #: Names of the experiments marked favourite (their notes sidecars).
    favourite_experiments = Set(Str)

    #: Whether the displayed experiment is a favourite — the star.
    experiment_favourite = Property(
        Bool, observe="displayed_experiment, favourite_experiments.items"
    )

    #: Star or unstar the displayed experiment.
    favourite_button = Button()

    #: Narrows the Experiment dropdown to the favourites, on top of the
    #: search.
    favourites_only = Bool(False)

    #: The collapsible "Filter by" group's header: counts the active filters
    #: (favourites only, each ticked tag, each unticked file type, a folder
    #: depth limit) so a collapsed group still shows them.
    experiment_filters_title = Property(
        Str,
        observe="favourites_only, tags.tag_filter.items, shown_file_types, "
        "folder_depth",
    )

    #: The experiments' coloured tags, their catalogue and the tag filter.
    tags = Instance(ExperimentTagsModel, ())

    #: The displayed experiment's tags, ``[(name, colour), ...]`` — the chip
    #: row. Setting them asks the tags controller to save them.
    displayed_tags = Property(
        List, observe="displayed_experiment, tags.experiment_tags.items"
    )

    #: The user's own notes on the displayed experiment, and on the
    #: displayed image (edited in the Metadata section).
    experiment_notes = Instance(NotesModel, ())
    image_notes = Instance(NotesModel, ())

    #: Whether notes edits save once typing pauses; off, only Save (or
    #: showing other notes, or closing) saves them. Persisted in
    #: preferences.
    autosave_notes = Bool(True)

    #: The Experiment dropdown's choices: the names matching
    #: ``experiment_filter`` (and favourites only, and carrying the
    #: filtered tags, when asked), oldest first. The selected experiment
    #: stays listed even when it does not match — the combo would otherwise
    #: show some other row while holding it — so typing never moves the
    #: selection.
    filtered_experiment_names = Property(
        List(Str),
        observe=[
            "experiments.items",
            "experiment_filter",
            "selected_experiment",
            "favourites_only",
            "favourite_experiments.items",
            "tags.experiment_tags.items",
            "tags.tag_filter.items",
        ],
    )

    #: ``filtered_experiment_names`` as the dropdown's {name: label},
    #: favourites starred, tags named after the experiment.
    experiment_choices = Property(
        Dict(Str, Str),
        observe=[
            "filtered_experiment_names",
            "favourite_experiments.items",
            "tags.experiment_tags.items",
        ],
    )

    #: Discovered captures by Image Group (the type subfolder an image sits
    #: in): ``{image_group: [(session, [paths...]), ...]}``
    #: (discovery.discover_image_groups).
    image_groups = Dict()

    #: Each discovered image's modified time from discovery,
    #: ``{path: st_mtime}``, reused when merging Image Groups for "All".
    image_mtimes = Dict()

    #: Each discovered image's file type, ``{path: type}``
    #: (file_types.ImageFileTypeIndex).
    file_types = Dict()

    #: Each discovered image's searchable embedded metadata,
    #: ``{path: ((keys, value, numeric_value), ...)}``
    #: (image_metadata_index.ImageMetadataIndex).
    image_metadata = Dict()

    #: Text typed into the Image name filter box; empty shows every image.
    image_name_filter = Str()

    #: Text typed into the Metadata filter box; empty shows every image.
    image_metadata_filter = Str()

    #: The collapsible "Image Groups" group's header: counts the active
    #: image name and metadata filters so a collapsed group still shows them.
    image_groups_title = Property(
        Str, observe="image_name_filter, image_metadata_filter"
    )

    #: The file types the File type filter hides (its unticked boxes).
    #: Persisted, so a type an experiment adds later shows by default.
    hidden_file_types = List(Str)

    #: How many folder levels below the browsed folder discovery searches
    #: for images (FOLDER_DEPTH_CHOICES; "Any" searches every level) —
    #: experiments' Capture Sessions included. Persisted.
    folder_depth = Enum(*FOLDER_DEPTH_CHOICES)

    #: How many discovered images there are of each type, ``{type:
    #: count}`` — the types the filter offers.
    file_type_counts = Property(Dict, observe="file_types.items")

    #: The filter's checkboxes, ``[(type, "type (count)"), ...]``, and the
    #: types ticked among them.
    file_type_choices = Property(List, observe="file_type_counts")
    shown_file_types = Property(
        List(Str), observe="file_type_counts, hidden_file_types.items"
    )

    #: ``image_groups`` narrowed to the shown file types, image name filter
    #: and metadata filter, with groups and sessions left empty dropped:
    #: what the lists below browse.
    visible_image_groups = Property(
        Dict,
        observe=(
            "image_groups.items, file_types.items, hidden_file_types.items, "
            "image_name_filter, image_metadata_filter, image_metadata.items"
        ),
    )

    #: Subdirectory choices ("All", then "None", then the type
    #: subfolders).
    subdirectory_names = Property(List(Str), observe="visible_image_groups")

    #: The current Subdirectory selection.
    selected_subdirectory = Str()

    #: The selected subdirectory's Capture Sessions ("bursts"):
    #: ``[(burst_name, [paths...]), ...]``, oldest first. The VISIBLE image
    #: list below is the selected burst's paths through the image filter.
    bursts = List()

    #: Whether the browsed folder is a MicroDrop experiment's captures
    #: (discovery.capture_sessions_root). Any other folder of pictures has
    #: no Capture Sessions — its images all sit in ``UNGROUPED_BURST`` —
    #: so the session dropdown and seek hide.
    has_capture_sessions = Bool(True)

    #: Capture Session dropdown choices (mirrors ``bursts``) and its selection.
    burst_names = Property(List(Str), observe="bursts.items")
    selected_burst = Str()

    #: Burst seek-slider position within ``bursts``.
    burst_index = Int(0)
    max_burst_index = Property(Int, observe="bursts.items")

    #: The contributed filename filter (consts.IMAGE_FILTERS contract), or
    #: None when no plugin contributes one — the filter row then hides.
    image_filter = Any()

    #: The filter's dropdown label (its ``name``).
    filter_label = Property(Str, observe="image_filter")

    #: Filter choices: "All" plus every value the filter finds across the
    #: discovered files.
    filter_names = List(Str, value=[IMAGE_FILTER_ALL])
    selected_filter = Str(IMAGE_FILTER_ALL)

    #: Images shown for the current burst + filter (Path objects), oldest
    #: first. The dropdown / seek slider / position readout follow this.
    paths = List()

    #: Path of the displayed image ('' when no image is selected). Setting it
    #: is the ONE way an image gets shown — the controller loads it into
    #: ``array``.
    current_path = Str()

    #: Loaded pixel data (numpy uint16/uint8, gray or RGB), or None.
    array = Any()

    #: ``array`` perspective-warped and rolling-ball corrected while those
    #: corrections are on (``array`` itself otherwise), at its true values
    #: — what the canvas shows and the hover readout reads. Rendered off
    #: the GUI thread by the controller and set just before ``array``.
    corrected_array = Any()

    #: ``corrected_array`` windowed to 8-bit — the frame the canvas
    #: draws. Re-rendered off the GUI thread on every display-window or
    #: correction change.
    display_frame = Any()

    #: "name — WxH 16-bit gray" summary of the loaded image (shown in
    #: the dock pane's title).
    info_text = Str()

    #: The displayed image's PNG text chunks (e.g. a capture's settings),
    #: as rich text for the Metadata section and its pop-out window.
    metadata_text = Str(NO_METADATA_TEXT)

    #: "(x, y) = value" readout under the cursor (true stored values).
    pixel_text = Str()

    #: Scale readout for the status row ('' until a session loads).
    scale_text = Str()

    #: Basename choices for the image dropdown (mirrors ``paths``).
    image_names = Property(List(Str), observe="paths.items")

    #: Basename of the displayed image — the dropdown selection ('' when
    #: showing an image from outside the browsed folder).
    selected_image = Str()

    #: Seek-slider position within ``paths``.
    image_index = Int(0)
    max_image_index = Property(Int, observe="paths.items")

    #: 1-based twins of the seek indices — what the sliders BIND to, so
    #: the view counts 1..N while every internal index stays 0-based.
    image_number = Property(Int, observe="image_index")
    max_image_number = Property(Int, observe="paths.items")
    burst_number = Property(Int, observe="burst_index")
    max_burst_number = Property(Int, observe="bursts.items")

    # Display window: percentile auto-contrast, or the manual min/max pair.
    auto_contrast = Bool(
        True, desc="Window the displayed intensities to the 0.1–99.9 percentile range"
    )

    #:  Min/Max sliders — calibrates their scale (e.g. 4095 for 12-bit data).
    #: upper bound of the Min/Max sliders. Max - 1
    _max_window_min = Property(observe="window_max")

    window_min = RangeWithViewHints(
        0.0, "_max_window_min", 0.0, desc="intensity displayed as black"
    )
    window_max = RangeWithViewHints(
        1.0, UINT16_MAX, DEFAULT_WINDOW_MAX, desc="intensity displayed as white"
    )

    #: Slideshow auto-advance (the play/pause toggle).
    playing = Bool(False)

    #: One-shot request to refit the image to the pane.
    fit_request = Event()

    #: One-shot zoom request from the toolbar buttons: +1 zooms one step
    #: in, -1 one step out (the step is ``zoom_step``).
    zoom_request = Event()

    # Toolbar buttons (view events; the controller reacts).
    directory_button = Button()
    #: Back to the current experiment's raw-captures folder (newest image).
    home_button = Button()
    #: Show the displayed images' folder in the system file browser.
    open_folder_button = Button()
    fit_button = Button()
    zoom_in_button = Button()
    zoom_out_button = Button()
    previous_button = Button()
    next_button = Button()
    #: Copy the shown image, with its annotations, to the clipboard.
    copy_image_button = Button()
    #: Step the experiment seek one experiment back / forward.
    previous_experiment_button = Button()
    next_experiment_button = Button()
    #: Move the selected experiment's folder to the Recycle Bin (Trash).
    delete_experiment_button = Button()
    #: Open the metadata in its own window (it follows the shown image).
    metadata_popout_button = Button()

    #: Persistence backing for PERSISTED_VIEWER_TRAITS (two-way: edits push to
    #: preferences, external preference changes pull back) — the same
    #: pattern as the device status panes' persisted control values.
    preferences = Instance(ImageViewerPreferences, ImageViewerPreferences())

    #: ROI intensity-analysis state (shared with the plot pane).
    roi_analysis = Instance(RoiAnalysisModel)

    #: How many ROIs were deleted from the displayed image alone —
    #: mirrored here by RoiAnalysisController, as the sidebar's
    #: visible_when does not see changes nested in roi_analysis.
    absent_roi_count = Int(0)

    #: Whether any of them was deleted as part of a range of images —
    #: restoring it then clears the range, bringing it back on those
    #: images too.
    absent_roi_ranged = Bool(False)

    #: The sidebar's line about them.
    absent_roi_text = Property(Str, observe="absent_roi_count, absent_roi_ranged")

    def _get_absent_roi_text(self):
        noun = "ROI" if self.absent_roi_count == 1 else "ROIs"
        text = f"{self.absent_roi_count} {noun} removed on this image"

        if self.absent_roi_ranged:
            text += " (Restore also clears their ranges of images)"

        return text

    #: Guards the two-way preferences sync against echoing its own writes
    #: (declared trait, so the pull observer can read it in any ordering).
    _self_preference_change = Bool(False)

    #: "n/N" position across ALL the Image Group's images ("–/N" when
    #: showing an image from elsewhere, '' when nothing is discovered) — the
    #: arrows traverse the whole group, so the counter spans every session.
    position_text = Property(
        Str,
        observe=(
            "bursts.items, burst_index, selected_burst, "
            "selected_filter, paths.items, current_path"
        ),
    )

    def _roi_analysis_default(self):
        return roi_analysis_model

    def traits_init(self):
        self._self_preference_change = True
        self.trait_set(
            **{
                model_trait: persisted_viewer_value(
                    model_trait, getattr(self.preferences, preference_trait)
                )
                for model_trait, preference_trait in PERSISTED_VIEWER_TRAITS.items()
            }
        )
        self._self_preference_change = False

    @observe(f"[{','.join(PERSISTED_VIEWER_TRAITS)}]", post_init=True)
    def _push_preferences(self, event):
        self._self_preference_change = True
        setattr(self.preferences, PERSISTED_VIEWER_TRAITS[event.name], event.new)
        self._self_preference_change = False

    @observe(
        parse("preferences").match(
            lambda name, trait: name in set(PERSISTED_VIEWER_TRAITS.values())
        )
    )
    def _pull_preferences(self, event):
        if self._self_preference_change:
            return
        for model_trait, preference_trait in PERSISTED_VIEWER_TRAITS.items():
            if preference_trait == event.name:
                self.trait_set(
                    **{model_trait: persisted_viewer_value(model_trait, event.new)}
                )

    def _get_image_names(self):
        return [path.name for path in self.paths]

    def _get_max_image_index(self):
        return max(len(self.paths) - 1, 0)

    def _get_burst_names(self):
        names = [name for name, _paths in self.bursts]
        return [BURST_FILTER_ALL] + names if names else []

    def _get_max_burst_index(self):
        return max(len(self.burst_names) - 1, 0)

    def _get_experiment_names(self):
        return [name for name, _captures in self.experiments]

    def _get_filtered_experiment_names(self):
        return [
            name
            for name in self.experiment_names
            if name == self.selected_experiment
            or (
                matches_experiment_filter(name, self.experiment_filter)
                and (not self.favourites_only or name in self.favourite_experiments)
                and self.tags.matches_tag_filter(name)
            )
        ]

    @cached_property
    def _get_displayed_experiment(self):
        if not self.browsed_directory:
            return ""

        browsed = Path(self.browsed_directory)

        return next(
            (
                name
                for name, captures in self.experiments
                if browsed.is_relative_to(Path(captures).parent)
            ),
            "",
        )

    def _get_experiment_filters_title(self):
        hidden_file_types = len(self.file_type_counts) - len(self.shown_file_types)
        active = int(self.favourites_only) + len(self.tags.tag_filter)
        active += hidden_file_types + int(self.folder_depth != FOLDER_DEPTH_ANY)

        return f"Filter by ({active} active)" if active else "Filter by"

    def _get_image_groups_title(self):
        active = int(bool(self.image_name_filter.strip()))
        active += int(bool(self.image_metadata_filter.strip()))

        if not active:
            return "Image Groups"

        noun = "filter" if active == 1 else "filters"

        return f"Image Groups ({active} {noun} active)"

    @cached_property
    def _get_file_type_counts(self):
        return count_file_types(self.file_types)

    def _get_file_type_choices(self):
        return [
            (file_type, f"{file_type} ({count})")
            for file_type, count in self.file_type_counts.items()
        ]

    def _get_shown_file_types(self):
        return [
            file_type
            for file_type in self.file_type_counts
            if file_type not in self.hidden_file_types
        ]

    def _set_shown_file_types(self, shown):
        # Only the offered types' boxes are on screen: a type this
        # experiment lacks keeps whatever it was set to.
        offered = self.file_type_counts

        self.hidden_file_types = [
            file_type
            for file_type in IMAGE_FILE_TYPES
            if (file_type in offered and file_type not in shown)
            or (file_type not in offered and file_type in self.hidden_file_types)
        ]

    @cached_property
    def _get_visible_image_groups(self):
        narrowed = filter_image_groups(
            self.image_groups, self.file_types, self.hidden_file_types
        )

        return filter_image_groups_by_queries(
            narrowed,
            self.image_name_filter,
            self.image_metadata_filter,
            self.image_metadata,
        )

    def _get_experiment_favourite(self):
        return self.displayed_experiment in self.favourite_experiments

    def _get_experiment_choices(self):
        return {
            name: experiment_label(
                name, name in self.favourite_experiments, self.tags.tag_names_of(name)
            )
            for name in self.filtered_experiment_names
        }

    def _get_displayed_tags(self):
        return self.tags.tags_of(self.displayed_experiment)

    def _set_displayed_tags(self, tags):
        self.tags.displayed_tags_edited = tags

    def _get_experiment_number(self):
        return self.experiment_index + 1

    def _set_experiment_number(self, value):
        self.experiment_index = value - 1

    def _get_max_experiment_number(self):
        return max(len(self.experiments), 1)

    def experiment_captures(self, name):
        """The named experiment's captures dir, or None for an unknown name."""
        for exp_name, captures in self.experiments:
            if exp_name == name:
                return captures
        return None

    def _get_image_number(self):
        return self.image_index + 1

    def _set_image_number(self, value):
        self.image_index = value - 1

    def _get_max_image_number(self):
        return max(len(self.paths), 1)

    def _get_burst_number(self):
        return self.burst_index + 1

    def _set_burst_number(self, value):
        self.burst_index = value - 1

    def _get_max_burst_number(self):
        return max(len(self.burst_names), 1)

    def _get_subdirectory_names(self):
        names = sorted(
            self.visible_image_groups, key=lambda name: (name != NO_IMAGE_GROUP, name)
        )

        return [IMAGE_GROUP_ALL] + names if names else []

    def image_group_bursts(self, image_group):
        """The named Image Group's Capture Sessions through the File type
        filter — every group's images merged per session for "All"; [] for
        an unknown (or wholly filtered out) name."""
        if image_group == IMAGE_GROUP_ALL:
            return merge_image_groups(
                self.visible_image_groups, saved_at=self.image_mtimes
            )

        return list(self.visible_image_groups.get(image_group, []))

    def session_of(self, path):
        """The Capture Session ``path`` belongs to in the selected Image
        Group (``UNGROUPED_BURST`` when it is not in one — every image of
        a folder without Capture Sessions)."""
        for name, paths in self.bursts:
            if Path(path) in paths:
                return name

        return UNGROUPED_BURST

    def burst_paths(self, burst_name):
        """The named burst's images — every group's, flattened in group
        order, for the "All" choice; [] for an unknown name."""
        if burst_name == BURST_FILTER_ALL:
            return [path for _name, paths in self.bursts for path in paths]
        for name, paths in self.bursts:
            if name == burst_name:
                return list(paths)
        return []

    def _get_sidebar_glyph(self):
        return ICON_CHEVRON_LEFT if self.show_sidebar else ICON_CHEVRON_RIGHT

    def _get_filter_label(self):
        return self.image_filter.name if self.image_filter is not None else ""

    def filter_value(self, path):
        """The filter's value for ``path`` ('' with no filter or no match)."""
        if self.image_filter is None:
            return ""

        return self.image_filter.classify(path)

    def visible_of(self, paths):
        """``paths`` reduced by the active image filter (all when the
        filter is "All"). The single source of the filter rule — the
        controller's visible-list build and the group-wide position
        counter both go through it."""
        if self.selected_filter == IMAGE_FILTER_ALL:
            return list(paths)

        return [
            path for path in paths if self.filter_value(path) == self.selected_filter
        ]

    def _get_position_text(self):
        """Position across every capture session in the Image Group (the
        arrows traverse them all), through the active image filter — the
        images actually reachable. ``self.paths`` is already the filtered
        list; a specific group adds its predecessors' filtered counts,
        the "All" choice starts at zero."""
        total = sum(len(self.visible_of(paths)) for _name, paths in self.bursts)
        if total == 0:
            return ""
        before = 0
        if self.selected_burst != BURST_FILTER_ALL:
            for name, paths in self.bursts:
                if name == self.selected_burst:
                    break
                before += len(self.visible_of(paths))
        index = self.path_index()
        if index is not None:
            return f"{before + index + 1}/{total}"
        return f"–/{total}"

    def _get__max_window_min(self):
        return self.window_max - 1

    def path_index(self):
        """Index of the displayed image within ``paths``, or None when it
        came from elsewhere (or nothing is loaded)."""
        strings = [str(path) for path in self.paths]
        if self.current_path in strings:
            return strings.index(self.current_path)
        return None
