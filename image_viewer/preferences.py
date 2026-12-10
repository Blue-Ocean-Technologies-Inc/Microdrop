# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Image viewer preferences: the display window, the last scale
calibration, saved fit equations, the hidden image file types, the folder
depth searched, and the AI ROI detection options."""

# Enthought library imports.
from apptools.preferences.api import PreferencesHelper
from envisage.ui.tasks.api import PreferencesCategory, PreferencesPane
from traits.api import Bool, Float, Int, List, Str
from traitsui.api import EnumEditor, Item, VGroup, View

# Microdrop style imports.
from microdrop_style.text_styles import preferences_group_style_sheet

# Microdrop utils imports.
from microdrop_utils.preferences_UI_helpers import create_item_label_group

# Local imports.
from .analysis.sam_detect import AI_MODEL_OPTIONS, DEFAULT_AI_MODEL
from .consts import (
    DEVICE_OUTLINE_ALPHA_PCT,
    DEVICE_OUTLINE_COLOR,
    FOLDER_DEPTH_ANY,
    LEGACY_PREFERENCE_KEYS,
    PREFERENCES_PATH,
)
from .scale_bar import DEFAULT_UNIT

# Logger import.
from logger.logger_service import get_logger

logger = get_logger(__name__)


class ImageViewerPreferences(PreferencesHelper):
    """The image viewer's own preferences node."""

    preferences_path = Str(PREFERENCES_PATH)

    # Last scale calibration, used to seed an experiment that has none
    # (the seeded value is written into that experiment on first use).
    last_scale_metres_per_px = Float(
        0.0, desc="Metres per image pixel from the last calibration"
    )
    last_scale_unit = Str(DEFAULT_UNIT, desc="Unit the last calibration was entered in")

    # The user's saved fit equations, as JSON [{name, expression}, ...].
    # App-wide: an equation re-typed per experiment is not a preset.
    fit_presets = Str("", desc="Saved custom fit equations (JSON)")

    # The experiments the ROI Intensities pane plots, in order, as JSON
    # [{directory, label, align_to_run_start}, ...] — the viewer's own
    # among them. The pane's, not any experiment's: switching the viewer's
    # experiment never drops the others. Kept untouched while
    # always_show_current_experiment plots the viewer's alone, and plotted
    # again once that is off.
    plotted_experiments = Str("", desc="Experiments plotted in ROI Intensities (JSON)")

    # The ROI Intensities pane's "Always current" checkbox, edited there.
    always_show_current_experiment = Bool(
        True,
        desc="Plot only the experiment the image viewer shows, keeping the "
        "compared experiments for when this is off",
    )

    # SAM model for AI ROI detection. Weights are downloaded on demand
    # (cancellable dialog); cancel reverts this. The DirectML (GPU)
    # onnxruntime build encodes ~3x faster; Help > Install AI ROI Support
    # adds it on Windows. Without it the encoder stays on CPU.
    ai_use_gpu = Bool(
        True, desc="Run the SAM encoder on the GPU (DirectML) when available"
    )
    ai_model = Str(DEFAULT_AI_MODEL, desc="SAM model for AI ROI detection")

    # Where the reusable experiment tags were kept, as JSON {name: colour},
    # before they had their own file (TAG_CATALOGUE_FILENAME): read only to
    # move them there, once, then cleared. Once that file exists this is
    # never read, so a stale copy another process saves back cannot return.
    tag_catalogue = Str(
        "", desc="Reusable experiment tags and colours, before their own file"
    )

    # The Experiments section's delete button. Its warning dialog's "don't
    # ask again" checkbox clears this; the preferences tab turns it back on.
    confirm_experiment_delete = Bool(
        True, desc="Ask before deleting an experiment folder"
    )

    # Display window. Edited from the viewer pane's own toolbar —
    # deliberately NOT on the preferences tab.
    auto_contrast = Bool(True, desc="Auto-contrast the image viewer display window")
    window_min = Float(
        0, desc="Manual display-window minimum (used when auto-contrast is off)"
    )
    window_max = Float(
        10000, desc="Manual display-window maximum (used when auto-contrast is off)"
    )

    # The file types the Experiments section's File type filter hides
    # (unticked there): a type not listed shows, so one an experiment adds
    # later shows by default.
    hidden_file_types = List(
        Str, desc="Image file types hidden from the image lists (unticked)"
    )

    # The Experiments section's Folder depth filter: a FOLDER_DEPTH_CHOICES
    # value, how many folder levels below the browsed folder are searched
    # for images.
    folder_depth = Str(
        FOLDER_DEPTH_ANY,
        desc="Folder levels below the browsed folder searched for images",
    )

    # The Experiment Notes section's Autosave checkbox, edited there.
    autosave_notes = Bool(
        True,
        desc="Save experiment and image notes once typing pauses, not only on "
        "Save (showing other notes or closing saves them either way)",
    )

    # The perspective window's device-outline alignment reference. Edited
    # from that window's own controls, not the preferences tab.
    device_outline_svg = Str(
        "", desc="Device SVG drawn over the perspective window ('' for none)"
    )
    device_outline_alpha = Int(
        DEVICE_OUTLINE_ALPHA_PCT, desc="Device outline opacity (percent)"
    )
    device_outline_color = Str(DEVICE_OUTLINE_COLOR, desc="Device outline colour")


def migrate_legacy_preferences(preferences):
    """Copy the settings the fluorescence plugin used to own into this
    node, once: only keys the new node has never stored are filled, so
    later edits are never overwritten."""
    migrated = []

    for trait_name, legacy_key in LEGACY_PREFERENCE_KEYS.items():
        key = f"{PREFERENCES_PATH}.{trait_name}"
        legacy_value = preferences.get(legacy_key)

        if legacy_value is not None and preferences.get(key) is None:
            preferences.set(key, legacy_value)
            migrated.append(trait_name)

    if migrated:
        preferences.flush()
        logger.info(f"Migrated image viewer preferences: {', '.join(migrated)}")


image_viewer_tab = PreferencesCategory(
    id=f"{PREFERENCES_PATH}.preferences",
    name="Image Viewer",
)


class ImageViewerPreferencesPane(PreferencesPane):
    """The Image Viewer preferences tab."""

    model_factory = ImageViewerPreferences

    category = image_viewer_tab.id

    # EnumEditor's dict `values` sorts by the displayed string, so the
    # display label is prefixed with its AI_MODEL_OPTIONS index (shown
    # after the colon by the editor) to keep speed/accuracy pairs in
    # their declared order rather than alphabetical.
    ai_group = VGroup(
        create_item_label_group(
            "ai_model",
            label_text="AI ROI detection model",
            editor=EnumEditor(
                values={
                    name: f"{index}:{label}"
                    for index, (name, label) in enumerate(AI_MODEL_OPTIONS)
                }
            ),
        ),
        create_item_label_group(
            "ai_use_gpu",
            label_text="Run the SAM encoder on the GPU (DirectML)",
        ),
        label="AI ROI Detection",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    experiments_group = VGroup(
        create_item_label_group(
            "confirm_experiment_delete",
            label_text="Ask for confirmation before deleting an experiment folder",
        ),
        label="Experiments",
        show_border=True,
        style_sheet=preferences_group_style_sheet,
    )

    view = View(
        experiments_group,
        ai_group,
        Item("_"),  # Separator to space this out from further contributions.
        resizable=True,
    )
