# Building a protocol column

Every column of the protocol tree is contributed by a plugin. A column stores one
value per step, shows and edits it in the tree, and does something with it when
the step runs. This guide builds one, using the voltage column
(`dropbot_protocol_controls/protocol_columns/voltage_column.py`) as the example.

The brief this design started from is in
[DESIGN_HISTORY.md](DESIGN_HISTORY.md#the-pluggable-protocol-tree-original-design-brief).

## The three parts

| Part | Base class | Its job |
|---|---|---|
| Model | `BaseColumnModel` | The value: its id, header, default and type |
| View | `BaseColumnView` or a ready-made one | How the cell looks and is edited |
| Handler | `BaseColumnHandler` | What happens when the value is edited and when the step runs |

`Column(model=…, view=…, handler=…)` joins them and gives each a reference to the
others. Leave `handler` out for a column that only stores a value. The model and
handler bases are in `pluggable_protocol_tree/models/column.py`, the views in
`pluggable_protocol_tree/views/columns/`, and the interfaces they implement in
`pluggable_protocol_tree/interfaces/i_column.py`.

## 1. The model

Override `trait_for_row` to give the cell a type. The tree adds that trait to
every step, so a value of the wrong type is refused.

```python
class VoltageColumnModel(BaseColumnModel):
    def trait_for_row(self):
        return Int(int(self.default_value or 0), desc="Voltage for this step (V)")
```

(The real voltage model extends `DeviceRangeIntColumnModel`, which also keeps the
default within the connected device's range.)

- `col_id` names the value everywhere: the attribute on the step
  (`row.voltage`), the saved protocol, and other plugins' messages. Do not change
  it once protocols have been saved with it. If two columns share an id, the
  second is dropped with a warning; built-in columns come first.
- `serialize` / `deserialize` convert the value for the protocol file. Override
  them only for a type JSON cannot hold.
- `cell_has_value` says whether a cell counts as set. `None`, `False` and empty
  text or lists do not; `0` does. When no step in a run has a value, the
  column's run-level hooks are skipped for that run.

## 2. The view

Pick one from `pluggable_protocol_tree/views/columns/`:

| View | Cell | Options |
|---|---|---|
| `IntSpinBoxColumnView` | Whole number | `low`, `high` |
| `DoubleSpinBoxColumnView` | Decimal number | `low`, `high`, `decimals`, `single_step` |
| `CheckboxColumnView` | Checkbox | |
| `ComboBoxColumnView` | Choice from a list | `options` |
| `StringEditColumnView` | Text | |
| `ReadOnlyLabelColumnView` | Text that cannot be edited | |

Every view takes `hidden_by_default` (the user can still show the column) and
`renders_on_group` (whether group rows show it). For anything else, subclass
`BaseColumnView` and override what differs: `format_display`, `get_flags`,
`create_editor`, `set_editor_data`, `get_editor_data`.

## 3. The handler

```python
class VoltageHandler(BaseColumnHandler):
    priority = 20
    wait_for_topics = [VOLTAGE_APPLIED]
    default_ack_time_s = 5.0

    def on_step(self, row, ctx):
        if ctx.protocol.preview_mode:
            return

        publish_message(topic=PROTOCOL_SET_VOLTAGE, message=str(int(row.voltage)))

        if self.ack_time_s > 0:
            ctx.wait_for(VOLTAGE_APPLIED, timeout=self.ack_time_s)
```

### Hooks

Each does nothing unless you override it.

| Hook | Called | `ctx` |
|---|---|---|
| `on_pre_protocol_start(ctx)` | Once per run, before the first repetition | `ProtocolContext` |
| `on_protocol_start(ctx)` | At the start of each repetition of the protocol | `ProtocolContext` |
| `on_pre_step(row, ctx)` | Before each step | `StepContext` |
| `on_step(row, ctx)` | The step itself | `StepContext` |
| `on_post_step(row, ctx)` | After each step | `StepContext` |
| `on_protocol_end(ctx)` | At the end of each repetition | `ProtocolContext` |
| `on_post_protocol_end(ctx)` | Once per run, after the last repetition | `ProtocolContext` |

From a `StepContext`, reach the run with `ctx.protocol`. Both contexts have a
`scratch` dict: the step's is cleared for each step, the run's for each run.

### Order

For every hook, handlers run by `priority`, lowest first. Handlers with the same
priority run in parallel, and the next priority starts only when all of them have
finished. Voltage and frequency use 20, the routes column 30 (so voltage is set
before electrodes switch), and the duration column 90. The default is 50.

### Waiting for a reply

- List every topic you wait for in `wait_for_topics`. The protocol tree
  subscribes to them for you. Waiting for an undeclared topic raises `KeyError`.
- Two columns with the same priority cannot wait for the same topic; the run
  stops with an error.
- `ctx.wait_for(topic, timeout, predicate=None)` returns the message. Replies are
  collected from before the step's hooks start, so publishing first and then
  waiting does not lose a fast one. `predicate` skips messages that are not
  yours.
- No reply in time raises `TimeoutError`, which stops the run with an error. A
  Stop press raises `AbortError`; let it pass.
- A `default_ack_time_s` above 0 gives the column a row under Column Ack Wait
  Times in the protocol settings. Read the user's value from `self.ack_time_s`;
  0 means do not wait.

### Other things to get right

- **Preview runs drive no hardware.** Return early when `preview_mode` is on.
- **Hooks run on worker threads.** Never touch a widget from one. To ask the user
  something, use `ctx.protocol.prompt_gui(function)`: it pauses the run, runs
  `function` on the GUI thread and returns its answer.
- **Never block Stop.** Use `ctx.protocol.sleep(seconds)`, not `time.sleep`, for a
  settling time. In a loop, check `ctx.protocol.stop_event`.
- **`on_interact(row, model, value)`** runs on an edit. If you override it, return
  what `super()` returns, or the tree does not notice the change.
- **`on_live_edit(row, ctx)`** runs when the running step's cell is edited in
  Advanced Mode. Here `ctx` is the `ProtocolContext`. It runs on the GUI thread,
  so publish and do not wait.

### Pre-flight checks

`preflight_checks(context)` returns rows for the check shown before a run. It runs
on the GUI thread, also after protocol edits, so keep it quick. Return a result
even when there is nothing to report, so the user sees the check was made.

```python
def preflight_checks(self, context):
    if context.preview_mode:
        result = Result(status="skip", detail="Preview")

    elif not pump_is_connected():
        result = Result(
            status="warn",
            detail="Pump",
            problem="Not connected",
            tooltip="Connect the pump, then run again.",
        )

    else:
        result = Result(status="pass")

    return [ColumnCheck(id="pump:connection", label="Pump", result=result)]
```

`ColumnCheck` and `Result` are in `pluggable_protocol_tree/preflight/checks.py`.
A status is `pass`, `warn`, `fail` or `skip`; a category is `Hardware`,
`Protocol`, `Peripherals` (the default) or `Data`. For real checks, see
`dropbot_protocol_controls/services/preflight_checks.py`.

## 4. Put it together and contribute it

A factory builds the column:

```python
def make_voltage_column():
    return Column(
        model=VoltageColumnModel(
            col_id="voltage", col_name="Voltage (V)", default_value=100
        ),
        view=IntSpinBoxColumnView(low=0, high=140),
        handler=VoltageHandler(),
    )
```

The plugin contributes it to the `PROTOCOL_COLUMNS` extension point:

```python
# Enthought library imports.
from envisage.api import Plugin
from traits.api import Instance, List

# Microdrop package imports.
from pluggable_protocol_tree.consts import PROTOCOL_COLUMNS
from pluggable_protocol_tree.interfaces.i_column import IColumn

# Local imports.
from .consts import PKG, PKG_name


class MyProtocolControlsPlugin(Plugin):
    id = PKG + ".plugin"
    name = f"{PKG_name} Plugin"

    contributed_protocol_columns = List(
        Instance(IColumn), contributes_to=PROTOCOL_COLUMNS
    )

    def _contributed_protocol_columns_default(self):
        from .column import make_my_column

        return [make_my_column()]
```

The column appears when the plugin loads and goes when it unloads, without a
restart. To package the plugin so others can install it, see
[PLUGIN_DEVELOPMENT.md](PLUGIN_DEVELOPMENT.md). A plugin inside this repo is added
to a list in `examples/plugin_consts.py` instead, but not to the deferred ones.

## Going further

- **Several cells that act as one** (a checkbox that enables a number, say): use a
  compound column, `pluggable_protocol_tree/models/compound_column.py`. A small
  example is `pluggable_protocol_tree/demos/enabled_count_compound.py`.
- **A pane that edits your column:** listen to `PROTOCOL_TREE_ROW_SELECTED` and
  write back with `PROTOCOL_TREE_SET_CELL`; see
  [MESSAGES.md](../MESSAGES.md).
- **Values in the run report:** see
  [PROTOCOL_REPORT.md](PROTOCOL_REPORT.md#5-contributing-from-a-plugin).

## Examples to read

| File | Shows |
|---|---|
| `pluggable_protocol_tree/builtins/duration_column.py` | The shortest column that does something |
| `pluggable_protocol_tree/demos/ack_roundtrip_column.py` | Publishing and waiting for a reply |
| `dropbot_protocol_controls/protocol_columns/voltage_column.py` | A hardware setpoint, with live edits and pre-flight checks |
| `pluggable_protocol_tree/builtins/message_prompt_column.py` | Asking the user during a run |
| `volume_threshold_protocol_controls/protocol_columns/volume_threshold_column.py` | Following measurements while a step runs |
