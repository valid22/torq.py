"""Scientific-instrument timing on Torque's logical clock.

``Stimulus`` onsets, DAQ ``Window`` acquisition intervals, and ``Protocol``
sequences share the same ``Time`` / ``Dur`` model as musical shreds. Hardware
is optional: ``StubDriver`` / ``StubDAQ`` record events; ``Protocol.plan()``
always builds a deterministic offline ``Timeline`` with no devices.
"""

from __future__ import annotations

from torque.context import current_clock
from torque.types import Dur, Time

_KIND_ORDER = {
    "window_open": 0,
    "stimulus_on": 1,
    "mark": 2,
    "stimulus_off": 3,
    "window_close": 4,
}


def _as_dur(value, what="use"):
    if isinstance(value, Dur):
        return value
    raise TypeError(f"cannot {what} a non-dur")


def _as_time(value, what="use"):
    if isinstance(value, Time):
        return value
    raise TypeError(f"cannot {what} a non-time")


def _channels(value):
    if value is None:
        return ()
    if isinstance(value, str):
        return (value,)
    return tuple(value)


class Stimulus:
    """A timed stimulus: onset and duration relative to a protocol origin."""

    __slots__ = ("name", "onset", "duration", "payload")

    def __init__(self, name, onset, duration, payload=None):
        if not isinstance(name, str) or not name:
            raise TypeError("stimulus name must be a non-empty string")
        self.name = name
        self.onset = _as_dur(onset, "set stimulus onset")
        self.duration = _as_dur(duration, "set stimulus duration")
        if self.onset.seconds < 0:
            raise TypeError("stimulus onset cannot be negative")
        if self.duration.seconds < 0:
            raise TypeError("stimulus duration cannot be negative")
        self.payload = payload

    @property
    def end(self):
        return self.onset + self.duration

    def __repr__(self):
        return (
            f"Stimulus({self.name!r}, onset={self.onset!r}, "
            f"duration={self.duration!r})"
        )

    def __eq__(self, other):
        if not isinstance(other, Stimulus):
            return NotImplemented
        return (
            self.name == other.name
            and self.onset == other.onset
            and self.duration == other.duration
            and self.payload == other.payload
        )


class Window:
    """A DAQ acquisition window on the logical timeline."""

    __slots__ = ("name", "start", "duration", "channels", "rate")

    def __init__(self, name, start, duration, channels=(), rate=None):
        if not isinstance(name, str) or not name:
            raise TypeError("window name must be a non-empty string")
        self.name = name
        self.start = _as_dur(start, "set window start")
        self.duration = _as_dur(duration, "set window duration")
        if self.start.seconds < 0:
            raise TypeError("window start cannot be negative")
        if self.duration.seconds < 0:
            raise TypeError("window duration cannot be negative")
        self.channels = _channels(channels)
        if rate is not None:
            if isinstance(rate, bool) or not isinstance(rate, int) or rate <= 0:
                raise ValueError("window rate must be a positive integer")
        self.rate = rate

    @property
    def end(self):
        return self.start + self.duration

    def __repr__(self):
        return (
            f"Window({self.name!r}, start={self.start!r}, "
            f"duration={self.duration!r})"
        )

    def __eq__(self, other):
        if not isinstance(other, Window):
            return NotImplemented
        return (
            self.name == other.name
            and self.start == other.start
            and self.duration == other.duration
            and self.channels == other.channels
            and self.rate == other.rate
        )


class TimelineEvent:
    """One edge on a planned timeline (stimulus/window/mark)."""

    __slots__ = ("time", "kind", "name", "ref", "payload")

    def __init__(self, time, kind, name, ref=None, payload=None):
        self.time = _as_time(time, "stamp")
        if kind not in _KIND_ORDER:
            raise ValueError(f"unknown timeline kind {kind!r}")
        self.kind = kind
        self.name = name
        self.ref = ref
        self.payload = payload

    def __repr__(self):
        return f"TimelineEvent({self.time!r}, {self.kind!r}, {self.name!r})"

    def __eq__(self, other):
        if not isinstance(other, TimelineEvent):
            return NotImplemented
        return (
            self.time == other.time
            and self.kind == other.kind
            and self.name == other.name
            and self.payload == other.payload
        )


def _event_key(event):
    return (event.time.seconds, _KIND_ORDER[event.kind], event.name)


class Timeline:
    """Deterministic offline event list for a protocol."""

    __slots__ = ("events", "origin", "duration", "name")

    def __init__(self, events, *, origin=None, duration=None, name=""):
        if origin is None:
            origin = Time(0)
        if duration is None:
            duration = Dur(0)
        self.origin = _as_time(origin, "set timeline origin")
        self.duration = _as_dur(duration, "set timeline duration")
        self.name = name
        self.events = tuple(sorted(events, key=_event_key))

    def of_kind(self, kind):
        return tuple(e for e in self.events if e.kind == kind)

    def times(self):
        return tuple(e.time for e in self.events)

    def __len__(self):
        return len(self.events)

    def __iter__(self):
        return iter(self.events)

    def __eq__(self, other):
        if not isinstance(other, Timeline):
            return NotImplemented
        return (
            self.events == other.events
            and self.origin == other.origin
            and self.duration == other.duration
            and self.name == other.name
        )

    def __repr__(self):
        return (
            f"Timeline(name={self.name!r}, duration={self.duration!r}, "
            f"events={len(self.events)})"
        )


class StubDriver:
    """Records stimulus edges. Swap for a real TTL / LED / sound driver."""

    def __init__(self):
        self.log = []

    def stimulus_on(self, stim, when):
        self.log.append(("stimulus_on", stim.name, when, stim.payload))

    def stimulus_off(self, stim, when):
        self.log.append(("stimulus_off", stim.name, when, stim.payload))


class StubDAQ:
    """Records acquisition windows and fills stub sample buffers."""

    def __init__(self, sample_rate=1000):
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
            raise ValueError("sample rate must be a positive integer")
        self.sample_rate = sample_rate
        self.log = []
        self.buffers = {}
        self._open = {}

    def window_open(self, window, when):
        self._open[window.name] = when
        self.log.append(("window_open", window.name, when, window.channels))

    def window_close(self, window, when):
        start = self._open.pop(window.name, when)
        rate = window.rate if window.rate is not None else self.sample_rate
        n = int((when - start).seconds * rate)
        if n < 0:
            n = 0
        samples = [0.0] * n
        record = {
            "start": start,
            "end": when,
            "channels": window.channels,
            "rate": rate,
            "samples": samples,
        }
        self.buffers.setdefault(window.name, []).append(record)
        self.log.append(("window_close", window.name, when, window.channels))


def _dispatch(event, *, driver, daq, fired):
    fired.append(event)
    if event.kind == "stimulus_on" and driver is not None:
        driver.stimulus_on(event.ref, event.time)
    elif event.kind == "stimulus_off" and driver is not None:
        driver.stimulus_off(event.ref, event.time)
    elif event.kind == "window_open" and daq is not None:
        daq.window_open(event.ref, event.time)
    elif event.kind == "window_close" and daq is not None:
        daq.window_close(event.ref, event.time)


class Protocol:
    """Experiment sequence: stimuli, DAQ windows, waits, and marks.

    The write cursor advances as steps are added. Pass ``onset=`` / ``start=``
    to place events absolutely relative to the protocol origin (and optionally
    ``advance=False`` so overlapping steps do not move the cursor).
    """

    def __init__(self, name=""):
        if not isinstance(name, str):
            raise TypeError("protocol name must be a string")
        self.name = name
        self._cursor = Dur(0)
        self._stimuli = []
        self._windows = []
        self._marks = []

    @property
    def cursor(self):
        return self._cursor

    @property
    def stimuli(self):
        return tuple(self._stimuli)

    @property
    def windows(self):
        return tuple(self._windows)

    @property
    def marks(self):
        return tuple(self._marks)

    @property
    def duration(self):
        ends = [self._cursor]
        ends.extend(s.end for s in self._stimuli)
        ends.extend(w.end for w in self._windows)
        longest = ends[0]
        for end in ends[1:]:
            if end > longest:
                longest = end
        return longest

    def stimulus(self, name, *, duration, onset=None, payload=None, advance=True):
        """Schedule a stimulus. Default onset is the write cursor."""
        onset_dur = self._cursor if onset is None else _as_dur(onset, "set stimulus onset")
        stim = Stimulus(name, onset_dur, duration, payload)
        self._stimuli.append(stim)
        if advance and stim.end > self._cursor:
            self._cursor = stim.end
        return self

    def window(self, name, *, duration, start=None, channels=(), rate=None, advance=True):
        """Schedule a DAQ window. Default start is the write cursor."""
        start_dur = self._cursor if start is None else _as_dur(start, "set window start")
        win = Window(name, start_dur, duration, channels=channels, rate=rate)
        self._windows.append(win)
        if advance and win.end > self._cursor:
            self._cursor = win.end
        return self

    def wait(self, dur):
        """Advance the write cursor without emitting an event."""
        dur = _as_dur(dur, "wait")
        if dur.seconds < 0:
            raise TypeError("cannot wait a negative duration")
        self._cursor = self._cursor + dur
        return self

    def isi(self, dur):
        """Inter-stimulus / inter-trial interval — alias for ``wait``."""
        return self.wait(dur)

    def mark(self, name):
        """Place a named marker at the write cursor."""
        if not isinstance(name, str) or not name:
            raise TypeError("mark name must be a non-empty string")
        self._marks.append((self._cursor, name))
        return self

    def extend(self, other, *, offset=None):
        """Append another protocol, shifted by ``offset`` (default: cursor)."""
        if not isinstance(other, Protocol):
            raise TypeError("can only extend with a Protocol")
        shift = self._cursor if offset is None else _as_dur(offset, "set extend offset")
        for stim in other._stimuli:
            self._stimuli.append(
                Stimulus(stim.name, shift + stim.onset, stim.duration, stim.payload)
            )
        for win in other._windows:
            self._windows.append(
                Window(
                    win.name,
                    shift + win.start,
                    win.duration,
                    channels=win.channels,
                    rate=win.rate,
                )
            )
        for when, name in other._marks:
            self._marks.append((shift + when, name))
        end = shift + other.duration
        if end > self._cursor:
            self._cursor = end
        return self

    def times(self, n):
        """Return a new protocol that repeats this sequence ``n`` times."""
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ValueError("repeat count must be a positive integer")
        out = Protocol(self.name)
        for _ in range(n):
            out.extend(self)
        return out

    def plan(self, *, origin=None):
        """Build a deterministic offline timeline (no hardware)."""
        if origin is None:
            origin = Time(0)
        origin = _as_time(origin, "set plan origin")
        events = []
        for stim in self._stimuli:
            events.append(
                TimelineEvent(
                    origin + stim.onset,
                    "stimulus_on",
                    stim.name,
                    ref=stim,
                    payload=stim.payload,
                )
            )
            events.append(
                TimelineEvent(
                    origin + stim.end,
                    "stimulus_off",
                    stim.name,
                    ref=stim,
                    payload=stim.payload,
                )
            )
        for win in self._windows:
            events.append(
                TimelineEvent(origin + win.start, "window_open", win.name, ref=win)
            )
            events.append(
                TimelineEvent(origin + win.end, "window_close", win.name, ref=win)
            )
        for when, name in self._marks:
            events.append(TimelineEvent(origin + when, "mark", name))
        return Timeline(
            events,
            origin=origin,
            duration=self.duration,
            name=self.name,
        )

    def play(self, *, origin=None, driver=None, daq=None, fired=None):
        """Generator shred: wake at each planned edge and dispatch stubs.

        Use as ``clock.spork(protocol.play(...))`` then ``clock.run()``, or
        call ``protocol.run(clock)``.
        """
        timeline = self.plan(origin=origin)
        if fired is None:
            fired = []
        end = timeline.origin + timeline.duration

        def shred():
            clock = current_clock()
            for event in timeline.events:
                remaining = event.time - clock.now
                if remaining.seconds < 0:
                    remaining = Dur(0)
                yield remaining
                _dispatch(event, driver=driver, daq=daq, fired=fired)
            remaining = end - clock.now
            if remaining.seconds > 0:
                yield remaining
            elif remaining.seconds < 0:
                yield Dur(0)

        return shred()

    def run(self, clock, *, origin=None, driver=None, daq=None):
        """Spork ``play`` on ``clock``, drain shreds, return ``(timeline, fired)``."""
        fired = []
        timeline = self.plan(origin=origin)
        with clock:
            clock.spork(self.play(origin=origin, driver=driver, daq=daq, fired=fired))
        clock.run()
        return timeline, fired

    def __repr__(self):
        return (
            f"Protocol(name={self.name!r}, duration={self.duration!r}, "
            f"stimuli={len(self._stimuli)}, windows={len(self._windows)})"
        )


__all__ = [
    "Protocol",
    "Stimulus",
    "StubDAQ",
    "StubDriver",
    "Timeline",
    "TimelineEvent",
    "Window",
]
