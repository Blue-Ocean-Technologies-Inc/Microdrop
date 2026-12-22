# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""Constants for the ROI intensity-analysis subpackage."""

#: Background annulus: how far outside the ROI edge it starts, and how
#: thick it is, in pixels. The gap exists because fluorescence bleeds a
#: pixel or two past the boundary and that halo is not background.
RING_GAP_PX = 2
RING_THICKNESS_PX = 4

#: Default rolling-ball radius (px): the scale of unevenness removed
#: from the whole frame before any ROI is measured. Comfortably larger
#: than a droplet, or the ball rolls over the signal too.
ROLLING_BALL_RADIUS_PX = 50

#: Default share of each ROI that is measured, as a percentage of its
#: equivalent radius: 100 measures the whole shape. Lower values leave
#: a band along the boundary out, where a droplet's bright rim
#: (meniscus lensing, not fluorescence) would otherwise lift the mean.
MEASURE_INSIDE_PERCENT_DEFAULT = 100

# --------------------------------------------------------------------
# (min, max) bounds of every user-editable number. Each is read by the
# model trait AND by the spinner that edits it — and, for the ball, by
# the canvas drag that sets it — so one definition keeps the copies
# from drifting apart.
# --------------------------------------------------------------------
#: Ring gap / thickness (px). Gap may be 0 (ring hugs the shape); the
#: ring itself needs at least one pixel of width to exist. 500 leaves
#: room to clear the halo of a droplet hundreds of pixels across.
RING_GAP_BOUNDS_PX = (0, 500)
RING_THICKNESS_BOUNDS_PX = (1, 500)
#: Measured share of each ROI (%). Below half the radius the region
#: left is too small to stand for the droplet.
MEASURE_INSIDE_BOUNDS_PERCENT = (50, 100)
#: Rolling-ball radius (px): below 5 the ball is smaller than the
#: features it must clear; 500 exceeds any unevenness a frame carries.
ROLLING_BALL_RADIUS_BOUNDS_PX = (5, 500)
#: The line styles and markers a plotted line can take (RoiStyle,
#: the temperature view's styles); the first is each one's default.
LINE_STYLE_NAMES = ("solid", "dashed", "dotted", "dashdot")
MARKER_NAMES = ("none", ".", "o", "s", "^", "x")
#: Per-ROI plot opacity, as a percentage.
ROI_ALPHA_BOUNDS_PCT = (0, 100)
#: An ROI's line width (pt): matplotlib's default, which ROI curves
#: and fits were drawn in before it could be set, and the span its
#: spinner offers.
ROI_LINE_WIDTH_PT = 1.5
ROI_LINE_WIDTH_BOUNDS_PT = (0.25, 8.0)
#: The plot controls' 0-1 sliders (opacities, x magnify): notches fine
#: enough to tune by, and their readout.
SLIDER_STEP = 0.05
SLIDER_FORMAT = "%.2f"
#: Hampel outlier test: how far from the local median counts (in
#: scaled MADs, so 3 reads like "3 sigma"), and the window it is
#: judged in (odd sizes centre; 3 is the fewest with any neighbours).
OUTLIER_THRESHOLD_BOUNDS_MAD = (1.0, 20.0)
OUTLIER_THRESHOLD_MAD = 3.0
OUTLIER_WINDOW_BOUNDS_PTS = (3, 51)
OUTLIER_WINDOW_PTS = 5
#: Savitzky-Golay smoothing: points per polynomial fit and its order
#: (the filter itself needs order < window; 6 is past any curvature a
#: capture series shows).
SAVGOL_WINDOW_BOUNDS_PTS = (3, 101)
SAVGOL_WINDOW_PTS = 7
SAVGOL_ORDER_BOUNDS = (1, 6)
SAVGOL_ORDER = 2
#: Butterworth smoothing: filter order (8 is already a sharp cliff)
#: and cutoff as a fraction of the Nyquist frequency (1.0 would pass
#: everything; 0.99 keeps the filter well-posed).
BUTTER_ORDER_BOUNDS = (1, 8)
BUTTER_ORDER = 2
BUTTER_CUTOFF_BOUNDS = (0.01, 0.99)
BUTTER_CUTOFF = 0.2
#: The plot's font size (pt), for the axis titles and tick labels —
#: 10 is matplotlib's own default, so a new figure looks as it did
#: before the setting existed.
FIGURE_FONT_SIZE_BOUNDS_PT = (6, 24)
FIGURE_FONT_SIZE_PT = 10
#: The empty share of each ROI's slot between neighbouring bars in the
#: bar views; a bar fills the rest. 0.2 is matplotlib's default width
#: of 0.8; at 0.9 a bar is a sliver, at 0 the bars touch.
BAR_GAP_BOUNDS = (0.0, 0.9)
BAR_GAP = 0.2
#: The legend's and the small notes' sizes as fractions of the plot's
#: font size — matplotlib's "small" and "x-small", which resolve
#: against the global rcParams rather than the figure, so the pane
#: scales them itself.
LEGEND_FONT_SCALE = 0.833
ANNOTATION_FONT_SCALE = 0.694
#: What the Histogram view bins of each ROI: its luma, the one value
#: the stats table measures, or a colour frame's red, green and blue
#: channels as a series each, named and coloured per channel. The
#: colours mirror the device viewer's live histogram.
HISTOGRAM_CHANNEL_MODES = ("luma", "rgb")
HISTOGRAM_CHANNEL_NAMES = ("R", "G", "B")
HISTOGRAM_CHANNEL_COLORS = ("#ff3b3b", "#3bd83b", "#3b7bff")
#: Bins of the Histogram view, spread evenly over the shared range of
#: every ROI it shows, so the ROIs compare bin for bin. Below 8 the
#: outline is a few blocks; past 1024 most bins of a typical ROI are
#: empty and the outline turns to noise.
HISTOGRAM_BINS_BOUNDS = (8, 1024)
HISTOGRAM_BINS = 128
#: Percent of the pooled pixels trimmed off each tail of the shared
#: range before binning, so a few hot or dead pixels do not stretch the
#: range and squash every outline into a handful of bins. 10 already
#: cuts a fifth of the pixels away.
HISTOGRAM_CLIP_BOUNDS_PERCENT = (0.0, 10.0)
HISTOGRAM_CLIP_PERCENT = 0.0
#: The distributions the Histogram view can fit to each ROI's pixels,
#: in dropdown order, with their dropdown labels.
HISTOGRAM_FITS = ("none", "normal", "lognormal")
HISTOGRAM_FIT_LABELS = {
    "none": "No fit",
    "normal": "Normal",
    "lognormal": "Log-normal",
}
#: Fewest pixels a distribution is fitted to: below it the estimate of
#: the spread is noise.
HISTOGRAM_FIT_MIN_PIXELS = 10
#: On a log count axis the fitted curve stops where a bin expects fewer
#: pixels than this: past it a bin is expected empty, and the curve's
#: tails would fall through decades no pixel occupies.
HISTOGRAM_FIT_FLOOR_PIXELS = 0.5
#: The Histogram view's opacity settings, each a 0-1 fraction. The
#: bars (outline and fill) and the median and mean lines are faded by
#: their ROI's own plot opacity on top; the fitted curve and the shading
#: under it are not, so the fit can stand out over faint bars or fade
#: behind solid ones. The shading starts off: 0 draws none.
HISTOGRAM_ALPHA_BOUNDS = (0.0, 1.0)
HISTOGRAM_BAR_ALPHA = 1.0
HISTOGRAM_FIT_ALPHA = 1.0
HISTOGRAM_FIT_FILL_ALPHA = 0.0
HISTOGRAM_MARKER_ALPHA = 1.0
#: The Histogram view's x magnifier: the exponent applied to each
#: intensity's distance from the pivot. 1 leaves the axis linear;
#: smaller spreads the bins near the pivot apart and squeezes the
#: tails. Below 0.1 the tails collapse to a few pixels at the edges.
HISTOGRAM_X_MAGNIFY_BOUNDS = (0.1, 1.0)
HISTOGRAM_X_MAGNIFY = 1.0
#: Opacity of the Histogram view's bins the pixel-count range leaves
#: out of the distribution fit, as a fraction of their ROI's: faded,
#: not hidden, so what the fit ignored stays in view.
HISTOGRAM_FILTERED_BIN_ALPHA = 0.3

#: A mask is 8-bit: this is "inside", and 0 is "outside". Every mask
#: the analysis draws, tests and combines uses it, so it is one name
#: rather than a 255 sprinkled through the files.
MASK_ON = 255

#: The droplet-shape quantities, in Plot-dropdown, table and CSV order.
#: None scales with the calibration: all are unitless but the
#: orientation, an angle in degrees. "shape_change" is the one series
#: quantity: each image's distance from the ROI's first analysed image
#: with a droplet.
SHAPE_STATS = (
    "circularity",
    "shape_change",
    "axis_ratio",
    "eccentricity",
    "solidity",
    "extent",
    "orientation_deg",
)

#: The area-normalised means, each with the integrated stat it divides
#: by the ROI's reference area (its pixel count on the first analysed
#: image with stats) — a series quantity like "shape_change".
AREA_NORMALIZED_STATS = {
    "area_normalized": "integrated",
    "bg_area_normalized": "bg_integrated",
}

#: The stats the "Area fit" correction applies to: the area-normalised
#: means read their area off each ROI's fitted curve of pixel count
#: against capture time, and the area itself is drawn with that fit
#: over its points.
AREA_FIT_STATS = ("area", *AREA_NORMALIZED_STATS)

#: Prefix on the outline-ring stat columns (outline_mean, outline_std, ...).
OUTLINE_STATS_PREFIX = "outline_"

#: Per-experiment folder holding analysis outputs (CSV exports and the
#: persisted ROI definitions).
ANALYSIS_DIR_NAME = "analysis"

#: Persisted ROI definitions (bases + overrides) inside ANALYSIS_DIR_NAME.
ROI_CONFIG_FILENAME = "roi_config.json"

#: Cadence (ms) of the GUI-thread timer draining finished batch results
#: into the model. Fine-grained on purpose: the drain itself is cheap
#: (the expensive redraw is coalesced separately), and a coarser tick
#: is what made the count jump in chunks rather than climb.
ANALYSIS_RESULT_DRAIN_INTERVAL_MS = 50

#: Coalescing delay (ms) between an analysis-state notification and the
#: plot redraw — a drain burst paints once.
ROI_PLOT_COALESCE_MS = 100

#: Most plotted experiments read from disk swapped into the set per
#: paced GUI turn: each swap unhooks and hooks the plot's and the ROI
#: table's observers, a few milliseconds per experiment.
PLOTTED_EXPERIMENTS_PER_TURN = 16

#: Seconds the plotted-experiments reader rests after reading each one,
#: leaving the GIL to the GUI thread: a few times what reading an
#: unanalysed experiment takes.
PLOTTED_EXPERIMENTS_READER_REST_S = 0.005

#: The same delay while a batch is running. A redraw refits every ROI
#: over the whole series, which measurably crowds the GUI thread: at
#: the idle cadence the redraws queue back to back and the progress
#: readout the user is watching never gets painted.
ROI_PLOT_BATCH_COALESCE_MS = 1000

#: Images an ROI batch computes at once while a protocol runs, however
#: wide the shared pool: the run's captures and device I/O need the
#: rest of the CPU.
ROI_BATCH_PROTOCOL_WORKERS = 2
ROI_BATCH_PROTOCOL_WORKERS_BOUNDS = (1, 8)

#: Canvas modes during which a running protocol's new captures do not
#: take over the view (no auto-follow, no refit) — a shape half drawn
#: or being edited would otherwise land on a different frame.
VIEW_HOLDING_MODES = (
    "draw_ellipse",
    "draw_box",
    "draw_capsule",
    "draw_polygon",
    "draw_scale",
    "edit",
)

#: Asked before heavy analysis work (Calculate, Export, AI Detect/Track)
#: starts while a protocol runs.
PROTOCOL_RUNNING_CONFIRM_MESSAGE = (
    "A protocol is running; this can stall the app and delay captures. Continue?"
)

#: Wheel-zoom step on the plot canvas: one notch multiplies the span
#: by this going in, and by its reciprocal going out. Matches the
#: image canvas's 1.25/0.8 so the two feel the same.
PLOT_ZOOM_STEP = 0.8

#: Below this the plot canvas stops shrinking and the plot pane's
#: scroll area takes over with scrollbars instead.
ROI_PLOT_CANVAS_MIN_WIDTH = 300
ROI_PLOT_CANVAS_MIN_HEIGHT = 200

#: Height the plot pane's controls open at. They share a splitter with
#: the chart and the table, so this is a starting point the user drags
#: from, not a cap — the controls scroll inside whatever height they
#: end up with.
ROI_PLOT_CONTROLS_MAX_HEIGHT = 180

#: Shortest a splitter section may be dragged. Small enough to tuck a
#: section away, large enough to grab its handle again.
ROI_PLOT_SECTION_MIN_PX = 40

#: The plot toolbar's copy renders the figure at this many times its
#: dpi, so the pasted chart stays crisp on a slide or page larger than
#: it was drawn on screen.
PLOT_CLIPBOARD_DPI_SCALE = 2

#: The scopes that take an ROI off some images and keep it on the rest;
#: Roi.absent_by names a deletion the same way.
ROI_ABSENCE_SCOPES = ("image", "left", "right")

#: The ROI toolbar's delete buttons, by trait name, and the absence scope
#: each deletes with: Left Del, Del (also the Del key), Right Del. The
#: two side buttons stop short of the shown image.
ROI_DELETE_BUTTON_SCOPES = {
    "delete_roi_left_button": "left",
    "delete_roi_button": "image",
    "delete_roi_right_button": "right",
}

#: Smallest ROI dimension (radius / box side, px) a canvas drag may create.
MIN_ROI_SIZE_PX = 3.0

#: Rotation-grip snap (degrees) while Shift is held.
ROTATE_SNAP_DEGREES = 15.0

#: How far (image px, down and right) a pasted ROI lands from the one
#: it was copied from, so it cannot hide underneath it.
PASTE_OFFSET_PX = 12.0

#: Fewest vertices a contour ROI can close on.
MIN_POLYGON_POINTS = 3

#: How near (image px) a click must land on a contour's first node to
#: close it while drawing.
POLYGON_CLOSE_DISTANCE_PX = 8.0

#: Default per-ROI plot colors, cycled at creation (matplotlib tab10).
DEFAULT_ROI_COLORS = (
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#7f7f7f",
    "#bcbd22",
    "#17becf",
)

#: Outline colour of every negative mask — a vivid pink-red that none
#: of DEFAULT_ROI_COLORS nor AI_CANDIDATE_COLOR uses, so a cut-out never
#: reads as an ROI or a pending candidate. Masks do not take a slot in
#: the ROI colour cycle.
NEGATIVE_MASK_COLOR = "#ff2d55"

#: Name prefix of negative masks ("Mask 1", "Mask 2", ...), numbered
#: apart from the "ROI N" sequence.
NEGATIVE_MASK_NAME_PREFIX = "Mask"

#: Plot pane view modes: the plotted stat over time (the key predates
#: the area stat and is persisted, so it stays "intensity"), its value
#: per ROI on the displayed image, its distribution per ROI across the
#: series, the pixel intensities each ROI measures on the displayed
#: image, the fits' first- or second-derivative curves, the per-ROI
#: time-of-fastest-change bars, that time against the one the user
#: expects, or the heater log's temperature over the captures' time.
VIEW_MODES = (
    "intensity",
    "per_image",
    "distribution",
    "histogram",
    "first_derivative",
    "second_derivative",
    "fastest_change",
    "actual_vs_expected",
    "temperature",
)
VIEW_MODE_LABELS = {
    "intensity": "Over time",
    "per_image": "Per image",
    "distribution": "Distribution",
    "histogram": "Histogram",
    "first_derivative": "1st derivative",
    "second_derivative": "2nd derivative",
    "fastest_change": "Fastest change",
    "actual_vs_expected": "Actual vs expected",
    "temperature": "Temperature over time",
}

#: The fitted-curve landmarks the Expected tab can compare against the
#: user's expected values: where the second derivative crosses zero
#: (the fastest change, always compared), peaks, and troughs. Their
#: table labels, and the Actual vs expected view's scatter markers.
EXPECTED_METRICS = ("zero", "max", "min")
EXPECTED_METRIC_LABELS = {"zero": "d² zero", "max": "d² max", "min": "d² min"}
EXPECTED_METRIC_MARKERS = {"zero": "o", "max": "^", "min": "v"}

#: How the Expected tab's custom (user-typed) points are drawn in the
#: Actual vs expected view — black squares, apart from every ROI's
#: coloured landmarks — and their legend label.
CUSTOM_POINT_MARKER = "s"
CUSTOM_POINT_COLOR = "black"
CUSTOM_POINT_ALPHA = 0.8
CUSTOM_POINT_LABEL = "Custom"

#: Why the Expected tab's Copy (the trend as actual = f(expected)) is
#: off, in the order they are checked, and its tooltip when it is on.
COPY_TREND_NO_TREND = (
    "No trend fitted yet: pick a fit method so the Actual vs expected view has points"
)
COPY_TREND_NOT_TEMPERATURE = (
    "Plot against temperature: a time-axis trend is no temperature compensation"
)
COPY_TREND_FLIPPED = (
    "Unflip the axes: flipped, the trend reads expected = f(actual), "
    "the wrong direction"
)
COPY_TREND_CALIBRATED = "Clear the axis calibration to copy a fresh one"
COPY_TREND_TOOLTIP = (
    "Copy the trend as actual = f(expected) at full precision, for the "
    "heater's compensation and this plot's temperature calibration (the "
    "corner equation is rounded to 3 significant figures)"
)

#: The View labels per x axis: only the curves view names its axis.
VIEW_MODE_LABELS_BY_X_AXIS = {
    "time": VIEW_MODE_LABELS,
    "temperature": {**VIEW_MODE_LABELS, "intensity": "Over temperature"},
    "step": {**VIEW_MODE_LABELS, "intensity": "Over steps"},
    "frame": {**VIEW_MODE_LABELS, "intensity": "Over frames"},
}

#: What the curves are plotted against: elapsed capture time, the
#: heater log's temperature at each capture (joined on wall-clock
#: time), the protocol step each capture was taken in, or the image's
#: position in the filtered series. The time label carries no unit:
#: the unit picker beside it says which.
X_AXIS_MODES = ("time", "temperature", "step", "frame")
X_AXIS_LABELS = {
    "time": "Time",
    "temperature": "Temperature (°C)",
    "step": "Protocol step",
    "frame": "Frame",
}

#: Units the time axis offers (the first is the default), and each
#: one's count per second of elapsed capture time.
TIME_UNITS = ("s", "min", "ms")
TIME_UNIT_PER_SECOND = {"s": 1.0, "min": 1.0 / 60.0, "ms": 1000.0}

#: How near (display px) a click on the curves view must land to a
#: drawn point to toggle its image's exclusion.
PLOT_PICK_RADIUS_PX = 8

#: How far (display px) the pointer may drift between press and
#: release and still count as a click rather than a pan — a hand
#: rarely holds a mouse dead still.
PLOT_CLICK_SLOP_PX = 3

#: Excluded images' points on the curves view: hollow markers in each
#: ROI's colour, this opaque, so they stay visible and clickable
#: without reading as part of the analysis.
EXCLUDED_POINT_ALPHA = 0.35
EXCLUDED_POINT_MARKER = "o"

#: Images left out of the area fit only, on the Area view: a hollow
#: marker this much larger than the ROI's own, ringing the point the
#: fitted line ignores.
AREA_FIT_EXCLUDED_POINT_MARKER = "s"
AREA_FIT_EXCLUDED_POINT_SCALE = 1.8

#: The Temperature over time view: how far past the filtered captures'
#: span the log is drawn each side, as a fraction of that span with a
#: floor (s) for a run of one capture. How it is drawn is the
#: experiment's TemperaturePlotStyle.
TEMPERATURE_VIEW_MARGIN_FRACTION = 0.05
TEMPERATURE_VIEW_MARGIN_MIN_S = 10.0

#: Experiment subfolder the heater plugin writes its JSONL logs into.
HEATER_LOGS_DIR_NAME = "heater_logs"

#: Seconds of heater samples kept beyond each end of the capture
#: range, so interpolation has bracketing points at the edges.
HEATER_SAMPLE_MARGIN_S = 60.0

#: How many of the most recent sibling experiments are searched for a
#: heater log when the experiment's own folder covers none of its
#: captures (the heater plugin has filed a run's log under the
#: previous experiment).
HEATER_SIBLING_SEARCH_LIMIT = 10

#: The sensor choice averaging every thermistor on a log line.
HEATER_SENSOR_MEAN = "mean"

#: Averaging window (ms) for the heater join: a capture's temperature
#: is the mean of every sample within ±window/2 of it — how generous
#: the match in time is allowed to be when the two clocks don't line
#: up sample-for-sample. Milliseconds, for fine-grained control at
#: burst cadences. 0 means exact: linear interpolation at the capture
#: instant. The ceiling (5 min) comfortably spans any logger dropout.
HEATER_WINDOW_BOUNDS_MS = (0, 300_000)
HEATER_WINDOW_MS = 0

#: Persisted computed-stats store inside ANALYSIS_DIR_NAME.
ROI_STATS_FILENAME = "roi_stats.json"

#: Fitted parameters, written beside each CSV export: equation ->
#: ROI -> {parameter: fitted value}.
FIT_EQUATIONS_FILENAME = "fit_equations.json"

#: Seconds of quiet since the last change before a debounced write of
#: the stats store.
STATS_SAVE_DEBOUNCE_S = 2.0

# --------------------------------------------------------------------------- #
# AI (SAM) ROI detection                                                       #
# --------------------------------------------------------------------------- #
#: Percentile stretch bounds fed to the SAM encoder (PROTO imaging.py:
#: the high bound must sit below saturated glare or droplet rings vanish).
AI_NORMALIZE_LOW_PERCENTILE = 1.0
AI_NORMALIZE_LOW_BOUNDS = (0.0, 10.0)
AI_NORMALIZE_HIGH_PERCENTILE = 99.5
AI_NORMALIZE_HIGH_BOUNDS = (90.0, 100.0)
#: Width the frame is downscaled to before encoding (models resize to
#: ~1024 internally, so nothing is lost).
AI_ENCODE_WORK_WIDTH_PX = 1920
AI_ENCODE_WORK_WIDTH_BOUNDS_PX = (512, 4096)
#: Target prompt count for the detect-all grid sweep.
AI_DETECT_GRID_TARGET_POINTS = 144
AI_DETECT_GRID_POINTS_BOUNDS = (16, 400)
#: Detect-all mask sanity bounds: reject specks and background grabs.
AI_DETECT_MIN_MASK_AREA_PX = 500
AI_DETECT_MIN_MASK_AREA_BOUNDS_PX = (50, 50000)
AI_DETECT_MAX_MASK_AREA_FRACTION = 0.35
AI_DETECT_MAX_MASK_AREA_FRACTION_BOUNDS = (0.05, 0.90)
#: Default candidate filters and drift-check interval (options row).
AI_SIGNIFICANCE_DEFAULT = 2
AI_SIGNIFICANCE_BOUNDS = (1, 20)
AI_MIN_SIZE_DEFAULT_PX = 0
AI_MAX_SIZE_DEFAULT_PX = 500
AI_DRIFT_CHECK_INTERVAL_DEFAULT = 3
AI_DRIFT_CHECK_INTERVAL_BOUNDS = (1, 50)

#: Half-width (px) of the square neighborhood inspected around each prior
#: seed (48x48 px at interior points) for uniform sensor saturation.
CLIP_NEIGHBORHOOD_HALF_PX = 24
CLIP_NEIGHBORHOOD_HALF_BOUNDS_PX = (8, 128)

#: Minimum fraction of pixels in the seed neighborhood that must sit at
#: the exact sensor saturation code to treat the seed as clipped. High on
#: purpose so real droplet edges and small specular highlights stay active.
CLIP_SATURATED_FRACTION = 0.98
CLIP_SATURATED_FRACTION_BOUNDS = (0.80, 1.0)

#: Bounded background execution for SAM and rim tracking: caps concurrent
#: ONNX decoder threads, cached frame embeddings, queued result frames,
#: and how many tracked frames (and wall time) one GUI drain tick absorbs.
#: Tracker lookahead keeps 4 frames live at once (1 decoding + 2 queued in
#: ``ready`` + 1 prepared by the prefetcher before blocking on ``ready.put``),
#: so 4 is the smallest cache size that never evicts an active frame.
AI_DECODE_MAX_WORKERS = 2
AI_DECODE_MAX_WORKERS_BOUNDS = (1, 8)
AI_CACHE_SIZE = 4
AI_CACHE_SIZE_BOUNDS = (4, 16)
AI_RESULTS_QUEUE_MAXSIZE = 16
AI_DRAIN_MAX_FRAMES_PER_TICK = 4
AI_DRAIN_TIME_BUDGET_S = 0.015

#: Maximum wall time (s) one ROI batch drain tick spends absorbing queued
#: results after the first message, so bursts yield back to the GUI loop.
ROI_DRAIN_TIME_BUDGET_S = 0.015

#: Candidate preview outline on the canvas: a colour distinct from the
#: ROI cyan / selected-amber / ball-violet family, the dashed pen's
#: width, and how dim a discarded candidate reads (dimmed, not
#: removed — a discard is a toggle the user might flip back).
AI_CANDIDATE_COLOR = "#ff00e5"
AI_CANDIDATE_PEN_WIDTH_PX = 1.5
AI_CANDIDATE_DISCARDED_OPACITY = 0.3
#: Hard ceiling of the candidate size filters (mean ellipse diameter,
#: px).
AI_SIZE_FILTER_CEILING_PX = 50000

# --------------------------------------------------------------------------- #
# Rim tracer (rim_tracer.py)                                                   #
# --------------------------------------------------------------------------- #
#: Rays cast from each droplet's centre: one per degree, so the contour
#: has a radius every degree and the angular smoothing reads in degrees.
RIM_RAYS = 360
#: Width of a droplet's bright rim (px) the rim filter is tuned to. The
#: difference of Gaussians across the rim scales with it; the bounds
#: span a hairline edge to a broad meniscus glow.
RIM_WIDTH_PX_DEFAULT = 5
RIM_WIDTH_BOUNDS_PX = (2, 30)
#: How far (px) the rim may move along each ray between consecutive
#: frames. Small on purpose: a tight window is what keeps the trace off
#: the specks, speckle clouds and reflection rings next to the rim.
RIM_SEARCH_PX_DEFAULT = 3
RIM_SEARCH_BOUNDS_PX = (1, 60)
#: A capture gap longer than this (s) may hide a reshape (a round
#: droplet spreading square at a step change), so the next frame is
#: searched RIM_GAP_SEARCH_PX either side instead — as is the first
#: frame after a drawn shape, which only roughly follows the rim.
RIM_GAP_SECONDS = 30
RIM_GAP_SECONDS_BOUNDS = (1, 600)
RIM_GAP_SEARCH_PX = 30
RIM_GAP_SEARCH_BOUNDS_PX = (5, 150)
#: Frames in the per-angle temporal median over each traced rim
#: (centred, so a frame is final once half this many more are traced).
#: It removes one- or two-frame hops onto a neighbouring ridge.
RIM_SMOOTH_FRAMES = 7
RIM_SMOOTH_FRAMES_BOUNDS = (1, 21)

# --------------------------------------------------------------------------- #
# Plotted experiments (imported_experiments_model.py)                          #
# --------------------------------------------------------------------------- #
#: Joins a plotted experiment's folder and one of its ROI ids into the
#: key of that ROI's curve while it is not live, which no live ROI id
#: can be.
IMPORTED_KEY_SEPARATOR = "::"

#: Between a plotted experiment's label and an ROI's name in the legend
#: and the copied data, while it is not live.
IMPORTED_NAME_SEPARATOR = " · "
