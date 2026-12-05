"""Thin typed shared values and events on a logical clock.

Cross-domain blackboard + signal bus stamped at ``clock.now``. Shreds across
audio, MIDI/DMX, sim, and lab can ``set`` / ``wait`` values and ``emit`` /
``once`` events without a second process API.

This is **not** a PySim / SimPy ``Resource`` or capacity ``Store``: no slots,
no get/put item queues, no preemption, no congestion stats.
"""

from __future__ import annotations


class SharedValue:
    """Latest value for a key, stamped at logical ``time``."""

    __slots__ = ("key", "value", "time", "typ")

    def __init__(self, key, value, time, typ=None):
        self.key = key
        self.value = value
        self.time = time
        self.typ = typ

    def __repr__(self):
        return f"SharedValue(key={self.key!r}, value={self.value!r}, time={self.time})"


class SharedEvent:
    """One emitted bus event, stamped at logical ``time``."""

    __slots__ = ("topic", "payload", "time", "seq")

    def __init__(self, topic, payload, time, seq):
        self.topic = topic
        self.payload = payload
        self.time = time
        self.seq = seq

    def __repr__(self):
        return (
            f"SharedEvent(topic={self.topic!r}, payload={self.payload!r}, "
            f"time={self.time}, seq={self.seq})"
        )


class SharedWait:
    """Park token for ``yield from`` / ``await`` on a :class:`Shared` bus.

    Not a ``Dur``. The scheduler parks the caller until the wait is ready,
    then ``yield from`` / ``await`` resumes with the value or
    :class:`SharedEvent`. Logical time only — not a wall-clock block.
    """

    __slots__ = (
        "shared",
        "kind",
        "name",
        "_ready",
        "_result",
        "_shred",
        "_bucket",
    )

    def __init__(self, shared, kind, name):
        self.shared = shared
        self.kind = kind  # "wait" | "changed" | "once"
        self.name = name
        self._ready = False
        self._result = None
        self._shred = None
        self._bucket = None  # list this wait is registered on

    def __iter__(self):
        if not self._ready:
            yield self
        return self._result

    def __await__(self):
        if not self._ready:
            yield self
        return self._result

    def _fulfill(self, result):
        """Mark ready and schedule the parked shred (if any)."""
        if self._ready:
            return
        self._ready = True
        self._result = result
        shred = self._shred
        self._shred = None
        if shred is None:
            return
        shred._shared_wait = None
        if shred.mode == "cancelled":
            return
        self.shared.clock._schedule_zero(shred)

    def _cancel(self, shred):
        """Drop this wait when ``shred`` is unsporked."""
        if self._shred is shred:
            self._shred = None
        if self._bucket is not None:
            try:
                self._bucket.remove(self)
            except ValueError:
                pass
            self._bucket = None

    def __repr__(self):
        return f"<SharedWait {self.kind} {self.name!r} ready={self._ready}>"


class Shared:
    """Typed shared values and events on one logical clock.

    Latest-wins keys via ``set`` / ``get`` / ``wait`` / ``changed``. Fan-out
    signals via ``emit`` / ``once``. Optional ``declare(key, typ)`` gates
    later writes with ``isinstance``.
    """

    def __init__(self, clock):
        from torq.clock import Clock

        if not isinstance(clock, Clock):
            raise TypeError("Shared requires a Clock")
        self.clock = clock
        self._types = {}
        self._values = {}
        self._wait_waiters = {}  # key -> [SharedWait]
        self._changed_waiters = {}  # key -> [SharedWait]
        self._once_waiters = {}  # topic -> [SharedWait]
        self._history = []
        self._seq = 0

    def declare(self, key, typ):
        """Declare an optional type gate for ``key`` (``isinstance`` on ``set``)."""
        if typ is None:
            raise TypeError("declare typ must not be None")
        self._types[key] = typ
        return self

    def set(self, key, value):
        """Write ``value`` at ``clock.now``; wake ``wait`` / ``changed`` waiters."""
        typ = self._types.get(key)
        if typ is not None and not isinstance(value, typ):
            raise TypeError(
                f"shared key {key!r} expects {typ!r}, got {type(value).__name__}"
            )
        now = self.clock.now
        entry = SharedValue(key, value, now, typ)
        self._values[key] = entry
        self._wake_list(self._wait_waiters.pop(key, []), value)
        self._wake_list(self._changed_waiters.pop(key, []), value)
        return entry

    def get(self, key, default=None):
        """Return the current raw value, or ``default`` if unset."""
        entry = self._values.get(key)
        if entry is None:
            return default
        return entry.value

    def has(self, key):
        """True when ``key`` has been set at least once since the last ``clear``."""
        return key in self._values

    def stamp(self, key):
        """``Time`` of the last ``set`` for ``key``, or ``None``."""
        entry = self._values.get(key)
        if entry is None:
            return None
        return entry.time

    def entry(self, key):
        """Return the :class:`SharedValue` for ``key``, or ``None``."""
        return self._values.get(key)

    def wait(self, key):
        """Park until ``key`` exists; if already set, continue at this ``now``.

        ``yield from shared.wait(key)`` / ``await shared.wait(key)`` → value.
        """
        w = SharedWait(self, "wait", key)
        if key in self._values:
            w._ready = True
            w._result = self._values[key].value
            return w
        bucket = self._wait_waiters.setdefault(key, [])
        bucket.append(w)
        w._bucket = bucket
        return w

    def changed(self, key):
        """Park until the next ``set`` on ``key`` (even if already set).

        ``yield from shared.changed(key)`` / ``await shared.changed(key)`` → value.
        """
        w = SharedWait(self, "changed", key)
        bucket = self._changed_waiters.setdefault(key, [])
        bucket.append(w)
        w._bucket = bucket
        return w

    def emit(self, topic, payload=None):
        """Stamp an event at ``clock.now`` and wake ``once`` waiters."""
        self._seq += 1
        event = SharedEvent(topic, payload, self.clock.now, self._seq)
        self._history.append(event)
        self._wake_list(self._once_waiters.pop(topic, []), event)
        return event

    def once(self, topic):
        """Park until the next ``emit`` on ``topic``.

        ``yield from shared.once(topic)`` / ``await shared.once(topic)`` →
        :class:`SharedEvent`.
        """
        w = SharedWait(self, "once", topic)
        bucket = self._once_waiters.setdefault(topic, [])
        bucket.append(w)
        w._bucket = bucket
        return w

    def values(self):
        """Snapshot of current key → raw value (insertion order of first set)."""
        return {key: entry.value for key, entry in self._values.items()}

    def history(self):
        """Tuple of emitted :class:`SharedEvent` since the last ``clear``."""
        return tuple(self._history)

    def clear(self):
        """Drop values and event history. Live waiters are left registered."""
        self._values.clear()
        self._history.clear()
        self._types.clear()

    def _wake_list(self, waiters, result):
        for wait in waiters:
            wait._bucket = None
            wait._fulfill(result)

    def __repr__(self):
        return f"Shared(clock={self.clock!r}, keys={list(self._values)!r})"
