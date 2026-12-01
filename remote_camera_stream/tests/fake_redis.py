# (C) Copyright 2024-2026 Blue Ocean Technologies, Inc., Toronto, ON
# All rights reserved.
#
# This software is provided without warranty under the terms of the AGPL-3.0
# license included in LICENSE and may be redistributed only under the
# conditions described in the aforementioned license. The license is also
# available online at https://www.gnu.org/licenses/agpl-3.0.txt
#
# Thanks for using Microdrop open source!

"""An in-memory stand-in for the few Redis calls the camera stream makes."""


def _as_bytes(value):
    if isinstance(value, bytes):
        return value

    return str(value).encode()


class FakePipeline:
    def __init__(self, redis):
        self._redis = redis
        self._calls = []

    def exists(self, key):
        self._calls.append(lambda: self._redis.exists(key))

    def get(self, key):
        self._calls.append(lambda: self._redis.get(key))

    def execute(self):
        if self._redis.fail_with is not None:
            raise self._redis.fail_with

        return [call() for call in self._calls]


class FakeRedis:
    """Keys, capped streams and the compare-and-delete script.

    ``XREAD`` from ``$`` returns the entries added since the previous read,
    as if they arrived while the read blocked. Set ``fail_with`` to an
    exception for every call to raise it.
    """

    def __init__(self):
        self.values = {}
        self.ttls = {}
        self.streams = {}
        self.fail_with = None
        self._next_id = 1
        self._read_up_to = {}

    def _check(self):
        if self.fail_with is not None:
            raise self.fail_with

    def pipeline(self):
        return FakePipeline(self)

    def exists(self, key):
        self._check()

        return int(key in self.values or key in self.streams)

    def get(self, key):
        self._check()

        return self.values.get(key)

    def set(self, key, value, ex=None):
        self._check()
        self.values[key] = _as_bytes(value)
        self.ttls[key] = ex

    def delete(self, key):
        self._check()
        self.values.pop(key, None)
        self.streams.pop(key, None)

    def xadd(self, key, fields, maxlen=None, approximate=True):
        self._check()
        entry_id = f"{self._next_id}-0".encode()
        self._next_id += 1

        entries = self.streams.setdefault(key, [])
        entries.append(
            (entry_id, {_as_bytes(k): _as_bytes(v) for k, v in fields.items()})
        )

        if maxlen is not None:
            del entries[:-maxlen]

        return entry_id

    def xread(self, streams, count=None, block=None):
        self._check()
        reply = []

        for key, last_id in streams.items():
            entries = self.streams.get(key, [])
            newest = self._id(entries[-1][0]) if entries else 0

            # The first read from "$" finds only what is already there: old.
            if last_id == "$":
                after = self._read_up_to.get(key, newest)
            else:
                after = self._id(last_id)

            newer = [entry for entry in entries if self._id(entry[0]) > after]

            self._read_up_to[key] = newest

            if newer:
                reply.append([key.encode(), newer[:count] if count else newer])

        return reply

    @staticmethod
    def _id(entry_id):
        text = entry_id.decode() if isinstance(entry_id, bytes) else entry_id

        return int(text.split("-")[0])

    def register_script(self, script):
        def compare_and_delete(keys, args):
            self._check()

            if self.values.get(keys[0]) == _as_bytes(args[0]):
                del self.values[keys[0]]

                return 1

            return 0

        return compare_and_delete

    def close(self):
        pass


class FakeClock:
    """A settable monotonic clock."""

    def __init__(self, now=100.0):
        self.now = now

    def __call__(self):
        return self.now
