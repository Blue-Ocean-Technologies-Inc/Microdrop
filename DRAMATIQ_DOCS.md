# **Dramatiq in MicroDrop**

The first part explains how MicroDrop uses Dramatiq. The rest is a short
reference to the library itself.

## **How MicroDrop uses Dramatiq**

MicroDrop's plugins never call each other. They publish messages on topics, and
Dramatiq carries them through Redis to every plugin that listens.

```
publish_message(message, topic)
        │  one message, on the "default" queue
        ▼
message_router_actor     looks the topic up in the subscriber map (Redis)
        │  one copy per subscriber, each on that process's own queue
        ▼
listener actors          _on_<last part of the topic>_triggered(message)
```

### Sending a message

Everything is in `microdrop_utils/dramatiq_pub_sub_helpers.py`.

```python
from microdrop_utils.dramatiq_pub_sub_helpers import publish_message

publish_message(topic=SET_VOLTAGE, message="100")
```

The message is text. For a new topic, put a Pydantic model and a
`ValidatedTopicPublisher` beside the topic in the owning plugin's `consts.py`. It
checks the payload and sends it as JSON; a bad payload raises
`pydantic.ValidationError` in the sender.

```python
class PumpSpeedRequest(BaseModel):
    ul_per_min: float

pump_speed_publisher = ValidatedTopicPublisher(
    topic=SET_PUMP_SPEED, validator_class=PumpSpeedRequest
)

pump_speed_publisher.publish({"ul_per_min": 5})
```

### Receiving messages

1. **Declare the topics** in the plugin's `consts.py`: the listener's name and
   what it listens to. `+` matches one level of a topic, and `#` all the levels
   that follow.

   ```python
   ACTOR_TOPIC_DICT = {LISTENER_NAME: [PUMP_CONNECTED, "pump/signals/#"]}
   ```

2. **Contribute them** from the plugin. The router subscribes the listener when
   it exists, and unsubscribes it when the plugin unloads.

   ```python
   actor_topic_routing = List([ACTOR_TOPIC_DICT], contributes_to=ACTOR_TOPIC_ROUTES)
   ```

3. **Create the listener** with
   `generate_class_method_dramatiq_listener_actor(listener_name=…,
   class_method=…)` from `microdrop_utils/dramatiq_controller_base.py`. The
   method usually calls `basic_listener_actor_routine(self, message, topic)`,
   which calls `_on_<last part of the topic>_triggered`. For
   `pump/signals/speed_updated` that is `_on_speed_updated_triggered`. A topic
   with no such method is ignored.

4. **Remove it** in `stop()` with `unregister_dramatiq_listener_actor`.
   Otherwise the old listener keeps answering after the plugin is loaded again.

Hardware controllers use the names `on_<…>_request` and `on_<…>_signal` instead.

Handlers run on Dramatiq's worker threads. To touch a widget, move to the GUI
thread first, for example with `GUI.invoke_later`. A handler that raises is
logged with its traceback; the message is not sent again.

### The router

`message_router/plugin.py` runs `MessageRouterActor`. It keeps the subscriber map
(topic → listener and queue) in the Redis hash `microdrop:message_router_data`.
Each MicroDrop process listens on a queue of its own (`SESSION_LISTENER_QUEUE` in
`microdrop_utils/listener_queue.py`), so a separate frontend and backend each get
their copy. When a process starts, it clears the queues of processes that are no
longer running.

### The broker and workers

`microdrop_utils/broker_server_helpers.py` sets these up; the run scripts call it.

| Function | What it does |
|---|---|
| `configure_dramatiq_broker` | Makes a `RedisBroker` the global broker. Call it before anything else uses `dramatiq.get_broker()` |
| `redis_server_context` | Starts Redis if it is not running, and stops the one it started |
| `start_workers` | Empties old queues and starts the worker threads. On a computer that joined another MicroDrop it empties nothing and serves only its own queue |

The Redis address comes from `redis_settings.json` (default `127.0.0.1:6379`),
and the worker threads and timeout from `dramatiq_settings.json` (default 4
threads, 100 ms). Copy the matching `.example.json` to change them.

Every topic, with who sends and who receives it, is in
[MESSAGES.md](MESSAGES.md).

# **Dramatiq library reference**

## **Functions**

*dramatiq.get_broker()* -> (Type: Broker) - Gets the global broker instance.

    If no global broker is set, a RabbitMQ broker will be returned. If the RabbitMQ dependencies are not installed, a Redis broker will be returned.

*dramatiq.set_broker(broker: Broker)* -> None - Sets the global broker instance.

*dramatiq.get_encoder()* -> (Type: Encoder) - Gets the global encoder instance.

    Default encoder is JSONEncoder. Other option is PickleEncoder. Base class has decode and encode methods.

*dramatiq.set_encoder(encoder: Encoder)* -> None - Sets the global encoder instance.

## **Actors & Messages**

### *Overview*

Documentation on how to use Dramatiq for creating and managing actors and messages in an asynchronous task processing system. Dramatiq actors are callable objects that store metadata about how tasks should be executed asynchronously.

### Declaring an Actor

To declare an actor, use the `dramatiq.actor` decorator.

### Example

```
import dramatiq

@dramatiq.actor
def add(x, y):
    print(x + y)

# Using the actor
add(1, 2)  # Synchronously calls the function and prints 3
add.send(1, 2)  # Asynchronously sends a message to the actor
```

### Parameters

- `fn (callable)`: The function to wrap.
- `actor_class (type)`: The type created by the decorator. Defaults to `Actor`.
- `actor_name (str)`: The name of the actor.
- `queue_name (str)`: The name of the queue to use.
- `priority (int)`: The actor’s global priority.
- `broker (Broker)`: The broker to use with this actor.
- `**options`: Arbitrary options that vary with the set of middleware you use.

### Returns

- `Actor`: The decorated function.

## Actor Class

The `Actor` class is a thin wrapper around callables that stores metadata about how they should be executed asynchronously.

### Attributes

- `logger (Logger)`: The actor’s logger.
- `fn (callable)`: The underlying callable.
- `broker (Broker)`: The broker this actor is bound to.
- `actor_name (str)`: The actor’s name.
- `queue_name (str)`: The actor’s queue.
- `priority (int)`: The actor’s priority.
- `options (dict)`: Arbitrary options that are passed to the broker and middleware.

### Methods

#### `message(*args, **kwargs) -> Message`

Build a message. Useful for composing actors.

```
msg = add.message(1, 2)
```

#### `message_with_options(*, args=(), kwargs=None, **options) -> Message`

Build a message with arbitrary processing options.

```
msg = add.message_with_options(args=(1, 2), delay=1000)
```

#### `send(*args, **kwargs) -> Message`

Asynchronously send a message to this actor.

```
msg = add.send(1, 2)
```

#### `send_with_options(*, args=(), kwargs=None, delay=None, **options) -> Message`

Asynchronously send a message with arbitrary processing options.

```
msg = add.send_with_options(args=(1, 2), delay=1000)
```

## Message Class

Encapsulates metadata about messages being sent to individual actors.

### Parameters

- `queue_name (str)`: The name of the queue the message belongs to.
- `actor_name (str)`: The name of the actor that will receive the message.
- `args (tuple)`: Positional arguments passed to the actor.
- `kwargs (dict)`: Keyword arguments passed to the actor.
- `options (dict)`: Arbitrary options passed to the broker and middleware.
- `message_id (str)`: A globally unique ID assigned to the message.
- `message_timestamp (int)`: The UNIX timestamp in milliseconds when the message was first enqueued.

### Methods

#### `asdict() -> Dict[str, Any]`

Convert this message to a dictionary.

#### `copy(**attributes) -> Message`

Create a copy of this message.

#### `classmethod decode(data: bytes) -> Message`

Convert a bytestring to a message.

#### `encode() -> bytes`

Convert this message to a bytestring.

#### `get_result(*, backend=None, block=False, timeout=None) -> Any`

Get the result associated with this message from a result backend.

## Group and Pipeline

### Group

Run a group of actors in parallel.

#### Methods

- `add_completion_callback(message)`
- `property completed`
- `property completed_count`
- `get_results(*, block=False, timeout=None)`
- `run(*, delay=None)`
- `wait(*, timeout=None)`

### Pipeline

Chain actors together, passing the result of one actor to the next one in line.

#### Methods

- `property completed`
- `property completed_count`
- `get_result(*, block=False, timeout=None)`
- `get_results(*, block=False, timeout=None)`
- `run(*, delay=None)`

## Usage Examples

### Declaring and Using an Actor

```
import dramatiq

@dramatiq.actor
def add(x, y):
    return x + y

# Synchronously call the function
add(1, 2)

# Asynchronously send a message to the actor
add.send(1, 2)
```

### Creating and Sending Messages

```
# Create a message
msg = add.message(1, 2)

# Send a message with options
msg = add.send_with_options(args=(1, 2), delay=1000)
```

### Using Groups and Pipelines

```
import dramatiq

@dramatiq.actor
def task1():
    pass

@dramatiq.actor
def task2():
    pass

# Create a group
group = dramatiq.group([task1.message(), task2.message()])

# Run the group
group.run()

# Create a pipeline
pipeline = dramatiq.pipeline([task1.message(), task2.message()])

# Run the pipeline
pipeline.run()
```

