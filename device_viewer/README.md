# Device Viewer Plugin

This plugin acts as an editor/graphical display for operations on electrodes. It supports toggling electrode states, drawing/editing/erasing droplet routes, displaying states from other plugins (i.e. the protocol viewer while running a protocol) and undo/redo operations.

This page is for developers. To learn the pane as a user, open Help > Tutorials in the app, or the same pages here: [Device Viewer basics](resources/device_viewer_basics.html), [device files](resources/device_files.html), [zones](resources/zones.html), [camera alignment](resources/camera_alignment.html) and the [Recording Viewer](resources/recording_viewer.html).

## Views

The entire view (views/device_view_dock_pane.py) is a Qt layout with different implementations for each component (one per folder in views). The main ones:
- electrode_view (QTGraphicsView, uses Shiboken Python bindings for a low-level graphics API)
- mode_picker (QWidget, quite standard)
- route_selection_view (TraitsUI TableEditor)

These are combined and passed the relevant references/models in device_view_dock_pane.py's create_contents

## Zones

Named groups of electrodes, such as a heating or mixing area. `models/zones.py` holds `ZoneLayerManager` (the zone types and the regions drawn from them; a region's electrode ids are its source of truth and its outline is computed). `controllers/zones_controller.py` applies edits, and the views are `views/zone_view/` and `views/sidebar/zones.py`. Regions are saved in the device SVG's Zones layer, zone types in the preferences, and a snapshot of both goes to app_globals under `ZONES_KEY`.

## Camera

`models/camera.py` and `controllers/camera_controller.py` are Qt-free: source and format choice, captures and recordings, exposure and focus, and the replies to the camera topics. `views/camera_control_view/` is the Qt side, and `utils/recording/` writes the video files.

## Camera alignment

Lines the camera picture up with the device drawing. `views/camera_alignment_view/` is a modeless window: the outline pane shows the camera frame, the endpoint pane the device SVG. `controllers/camera_alignment_controller.py` applies the result, and `models/alignment_preset*.py` hold the saved presets. The last alignment used is remembered per camera and device.

## Recording Viewer pane

`views/video_viewer/` plays recordings back. Recordings are stored raw; the sidecar files beside each one (`.transform.json`, `.overlay.json`) let the pane show it aligned to the device and draw the device outline and actuated electrodes over it. `controllers/recording_viewer_message_handler.py` opens a recording on request (topic and payload in `recording_viewer_consts.py`).

## Connections editor

Edits which electrodes count as neighbours, and so where a route may go. `ConnectionsEditorModel` (`models/connections_editor.py`) changes `svg_model.neighbours` in place and has its own undo; saving writes the device SVG's Connections layer. The views are in `views/connections_editor_view/`.

## Live Histogram pane

An exposure aid: a realtime histogram of the live camera frame, like a camera's histogram display (View menu > Live Histogram; hidden by default). It lives in `views/live_histogram/` as an MVC trio plus the pane:

- `model.py`: `LiveHistogramModel`, Qt-free. `update_from_rgb(array)` bins an (H, W, 3) uint8 frame into luma (Rec. 601) and R/G/B counts and derives the readouts: clipped share at the dark and bright ends, mean, and the 1-99 % range.
- `controller.py`: `LiveHistogramController` polls the device view's video item (`videoSink().videoFrame()`), which holds the displayed frame for QtMultimedia cameras and provider feeds alike, downscales it to `LIVE_HISTOGRAM_SAMPLE_WIDTH_PX`, and feeds the model. Its timer runs only while the pane is visible and not paused, and slows to `LIVE_HISTOGRAM_IDLE_INTERVAL_MS` without a feed.
- `view.py` + `histogram_widget.py`: a TraitsUI `View` (Luma/RGB, Bars/Curve, log y, pause, rate, readouts) around a QPainter plot that follows the app palette and tints the end columns blue (dark) or red (bright) past `LIVE_HISTOGRAM_CLIP_WARN_PCT` clipped pixels. The Curve style traces each channel's density (counts over pixels, 3-bin moving average, end bins left raw) as one polyline instead of 256 filled bars, which is cheaper to draw. Standalone: `LiveHistogramModel().edit_traits(view=LiveHistogramView)`.
- `dock_pane.py`: `LiveHistogramDockPane` resolves the video item lazily from the device viewer pane, so it works whether or not a camera exists yet.
- `region.py`, `region_dialog.py`, `region_overlay.py`: the region of interest. The crop glyph (shown pressed while a region applies) captures one frame and opens a non-modal picker modelled on the camera alignment tool's outline pane: drag on the frame to draw the rectangle, drag its edges or corners to resize it, with fit, full-frame and recapture glyphs. With its Live glyph on, the histogram follows the region as it is drawn; otherwise OK applies it, and Cancel restores the region the pane had. The region is kept as frame fractions, so it survives resolution changes; the controller crops each frame to it before downscaling, and the readouts report it in camera pixels.

The pane publishes and subscribes to nothing.

## Models

I decided to keep the models seperate since I liked the seperation of concerns but they can totally be combined. The two central models are one for electrodes/channel states (`Electrodes`), and another for routes and paths (`RouteLayerManager`, which also includes values associated with rendering the editor). The pane's main model, `DeviceViewMainModel` (models/main_model.py), holds them as `electrodes` and `routes`, next to the zones, camera and other models.

The electrode models are quite simple. You only need to be aware that electrode channels are actually one-to-many with electrode ids (one channel can have many associate electrodes).

For the `RouteLayerManager`, "route" refers to the actual abstract path, while the "layer" is its view. These are seperate as classes (see models/route.py) and I tried to keep my naming consistant throughout the code but there may be a few inconsistencies. For example, the color or visibility of a route is part of its layer, while the actual list of nodes (electrodes) it visites is part of its route.

## Controller

The main controller is called services/electrode_interaction_service.py. Its not an Envisage service of anything of special nature (though that could have been the original intent). In there some human-readable actions are defined, and how change the model. These should be called by the views/electrode_view/electrode_scene.py's Qt event listeners, turning it into a translation layer from Qt's 'events' to those meaningful to the application. There are also model listeners that force partial/total redraws of the view. I would recommend reading [the relevant documentation](https://docs.enthought.com/traits/traits_user_manual/notification.html#traits-mini-language) for how these listener strings are formatted.

## Undo/Redo

I decided to implement undo/redo using Traits listeners since all meaningful change was done through the model. I do this by setting listeners in controllers/device_viewer_publish_controller.py and converting the ```event``` object traits gives its callbacks into a ```ICommand``` that the undo_manager expects. The relevant code for converting these events into Commands is in utils/commands.py. [This](https://docs.enthought.com/traits/traits_api_reference/traits.observation.html#module-traits.observation.events) page has been very useful in decoding how these event objects are structured and how one would undo the changes they describe.

If you aren't working with the undo/redo internals directly, the only thing to keep in mind is that when you are modifying a trait that's being listened to for undo/redo, each modification gets converted into an item on the stack. This means that
```
a.trait = True
a.trait = False
a.trait = True
```
is **not** the same as
```
a.trait = True
```
as the former would require 3 different undo calls to undo (which won't break anything, but is very annoying). Thus, when you can, try to have each logical action (like the actions defined in the controller) have around 1 modification to each of the traits it needs to modify. I decided to implement it this way since its really generalized, so adding another "undoable" value is as simple as adding an observer to `model_change_handler_with_timeout` (undo only) or `model_change_handler_with_message` (undo, and publish the new state).

Additionally, for model lists/dictionaries, do not reassign them to a new list like
```
model.list = []
```
Since this triggers a TraitChangeEvent, which might not trigger the correct callbacks (though I have tried my best to have the handlers listen to them). Use
```
model.list.clear()
```
which is muct more reliable (triggers a ListChangeEvent). ListChangeEvents have an optimisation that modifications to the same list (add, delete, modify) within a small timeframe (for exact time, see utils/commands.py) are merged into a single command (where that single command has its own 'mini-stack' that gets undone when undo is called). This *might* lead to weird but technically correct behaviour (too many/too little undo's for a certain action) so a mechanism for disabling this could probably be made using Trait arguments/properties.