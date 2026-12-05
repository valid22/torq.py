"""Scientific-instrument timing on Torque's logical clock.

``Stimulus`` onsets, DAQ ``Window`` acquisition intervals, and ``Protocol``
sequences share the same ``Time`` / ``Dur`` model as musical shreds. Hardware
is optional: subclass ``StimulusDriver`` / ``DAQDevice`` (or use the recording
``StubDriver`` / ``StubDAQ``). ``Protocol.plan()`` always builds a deterministic
offline ``Timeline`` with no devices — including scheduled ``inject`` edges.
``Session`` repeats a template protocol across N trials on one clock, indexing
per-trial stubs without wiping prior DAQ ``records``. Optional ``shuffle`` and
``isi_jitter`` make trial order and inter-trial gaps deterministic from a seed.
Timelines and sessions export through JSON-safe ``as_dict`` / ``to_json``
helpers (stdlib ``json`` only) and a wide trial CSV via ``to_csv`` /
``dumps_session_csv`` (stdlib ``csv``).

Lab domain sugar on shared patching: ``Sensor`` / ``Metric`` support
``.probe()`` (attach/read instrumentation) and ``.mark(...)`` (annotation).
Bind with ``@`` / ``.on`` to a ``Clock`` or ``LabEngine``; route with ``>>`` /
``.to`` / ``.send``. No ``%`` for lab sample windows — use ``Window(..., rate=)``
or bind a clock instead.
"""

from __future__ import annotations

import csv
import io
import json
import math
import random
from fractions import Fraction

from torq.context import current_clock
from torq.ops import Flow
from torq.types import Dur, Time

_KIND_ORDER = {
    "window_open": 0,
    "stimulus_on": 1,
    "mark": 2,
    "inject": 3,
    "stimulus_off": 4,
    "window_close": 5,
}


def _rational_text(seconds):
    """Deterministic Fraction text for ``Time`` / ``Dur`` seconds."""
    seconds = Fraction(seconds)
    if seconds.denominator == 1:
        return str(seconds.numerator)
    return f"{seconds.numerator}/{seconds.denominator}"


def _encode_time_or_dur(value, what="time"):
    if isinstance(value, (Time, Dur)):
        return _rational_text(value.seconds)
    raise TypeError(f"cannot encode non-{what} as rational text")


def _jsonable(value, *, what="value"):
    """Convert a value to plain JSON types; ``TypeError`` on non-JSON payloads.

    ``Time`` / ``Dur`` become rational strings. Nested ``dict`` / ``list`` /
    ``tuple`` are walked. Dict keys must be strings. Non-finite floats and
    other Python objects raise ``TypeError``.
    """
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise TypeError(f"non-JSON {what}: non-finite float")
        return value
    if isinstance(value, (Time, Dur)):
        return _encode_time_or_dur(value)
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"non-JSON {what}: dict keys must be str")
            out[key] = _jsonable(item, what=what)
        return out
    if isinstance(value, (list, tuple)):
        return [_jsonable(item, what=what) for item in value]
    raise TypeError(f"non-JSON {what}: {type(value).__name__}")


def _parse_time(text, what="time"):
    if not isinstance(text, str):
        raise TypeError(f"{what} must be a rational string")
    return Time(Fraction(text))


def _parse_dur(text, what="duration"):
    if not isinstance(text, str):
        raise TypeError(f"{what} must be a rational string")
    return Dur(Fraction(text))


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


class LabEngine:
    """Named lab / DAQ engine bind target for ``@`` / ``.on(...)``."""

    __torq_engine__ = True
    __torq_bind_target__ = True
    __slots__ = ("name",)

    def __init__(self, name: str):
        if not isinstance(name, str) or not name:
            raise TypeError("lab engine name must be a non-empty string")
        self.name = name

    def __repr__(self):
        return f"LabEngine({self.name!r})"

    def __eq__(self, other):
        if not isinstance(other, LabEngine):
            return NotImplemented
        return self.name == other.name

    def __hash__(self):
        return hash((LabEngine, self.name))


def engine(name: str) -> LabEngine:
    """Return a named lab/DAQ engine bind target (``x @ engine("daq-1")``)."""
    return LabEngine(name)


class _LabHandle(Flow):
    """Shared base for :class:`Sensor` and :class:`Metric`.

    Lab domain sugar: :meth:`probe` attaches an instrumentation handle;
    :meth:`mark` stamps annotations. Participates in shared ``>>`` / ``.to`` /
    ``.send`` / ``@`` / ``.on``. Not a substitute for ``Protocol.mark``.
    """

    __slots__ = ("name", "_outs", "_probed", "_marks")
    kind = "handle"

    def __init__(self, name: str):
        if not isinstance(name, str) or not name:
            raise TypeError(f"{self.kind} name must be a non-empty string")
        self.name = name
        self._outs = []
        self._probed = False
        self._marks = []

    @property
    def probed(self) -> bool:
        """True after :meth:`probe` has been called."""
        return self._probed

    @property
    def outs(self) -> tuple:
        """Targets reached by ``.to`` / ``>>`` / ``.send`` (insertion order)."""
        return tuple(self._outs)

    @property
    def marks(self) -> tuple:
        """Annotations as ``(name, when_or_None, payload)`` in stamp order."""
        return tuple(self._marks)

    def probe(self):
        """Attach/read an instrumentation handle. Returns ``self`` for chaining.

        Typical style::

            temp = sensor("temp_c").probe().on(clock)
            temp.mark("baseline")
        """
        self._probed = True
        return self

    def mark(self, name, *, when=None, payload=None):
        """Stamp a lab marker / annotation on this handle.

        ``when`` may be a :class:`~torq.types.Time`, :class:`~torq.types.Dur`,
        or ``None`` (untimed annotation). Distinct from :meth:`Protocol.mark`,
        which places timeline edges inside a protocol plan.
        """
        if not isinstance(name, str) or not name:
            raise TypeError("mark name must be a non-empty string")
        if when is not None and not isinstance(when, (Time, Dur)):
            raise TypeError("mark when must be Time, Dur, or None")
        self._marks.append((name, when, payload))
        return self

    def to(self, target):
        if target is None:
            raise TypeError("cannot hand off to None")
        self._outs.append(target)
        return target

    def clear(self) -> None:
        """Drop recorded outs and marks; leave probed state unchanged."""
        self._outs.clear()
        self._marks.clear()

    def __repr__(self):
        flag = ", probed" if self._probed else ""
        return f"{type(self).__name__}({self.name!r}{flag})"


class Sensor(_LabHandle):
    """Named lab sensor handle (``.probe`` / ``.mark`` + shared patching)."""

    kind = "sensor"


class Metric(_LabHandle):
    """Named lab metric handle (``.probe`` / ``.mark`` + shared patching)."""

    kind = "metric"


def sensor(name: str) -> Sensor:
    """Create a :class:`Sensor` handle (``sensor("temp_c").probe()``)."""
    return Sensor(name)


def metric(name: str) -> Metric:
    """Create a :class:`Metric` handle (``metric("rpm").probe()``)."""
    return Metric(name)


class TimelineEvent:
    """One edge on a planned timeline (stimulus/window/mark/inject)."""

    __slots__ = ("time", "kind", "name", "ref", "payload")

    def __init__(self, time, kind, name, ref=None, payload=None):
        self.time = _as_time(time, "stamp")
        if kind not in _KIND_ORDER:
            raise ValueError(f"unknown timeline kind {kind!r}")
        self.kind = kind
        self.name = name
        self.ref = ref
        self.payload = payload

    def as_dict(self):
        """JSON-safe snapshot: rational ``time`` string; payload must be JSON-safe.

        Live ``ref`` (Stimulus/Window) is omitted. Non-JSON payloads raise
        ``TypeError`` (see ``_jsonable``).
        """
        return {
            "time": _encode_time_or_dur(self.time),
            "kind": self.kind,
            "name": self.name,
            "payload": _jsonable(self.payload, what="timeline payload"),
        }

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

    def as_dict(self):
        """JSON-safe snapshot: rational ``origin`` / ``duration``; event dicts."""
        return {
            "name": self.name,
            "origin": _encode_time_or_dur(self.origin),
            "duration": _encode_time_or_dur(self.duration),
            "events": [event.as_dict() for event in self.events],
        }

    def to_json(self, **kwargs):
        """Serialize with stdlib ``json.dumps`` (JSON-safe ``as_dict``)."""
        return json.dumps(self.as_dict(), **kwargs)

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


def dumps_timeline(timeline, **kwargs):
    """``json.dumps`` a ``Timeline`` via ``Timeline.as_dict``."""
    if not isinstance(timeline, Timeline):
        raise TypeError("dumps_timeline expects a Timeline")
    return timeline.to_json(**kwargs)


def loads_timeline(data):
    """Rebuild a ``Timeline`` from ``dumps_timeline`` / ``Timeline.to_json`` text or dict.

    Restores ``Time`` / ``Dur`` from rational strings. Event ``ref`` links are
    not preserved (plan equality uses time/kind/name/payload only).
    """
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, dict):
        raise TypeError("loads_timeline expects a JSON object or dict")
    raw_events = data.get("events", ())
    if not isinstance(raw_events, (list, tuple)):
        raise TypeError("timeline events must be a list")
    events = []
    for entry in raw_events:
        if not isinstance(entry, dict):
            raise TypeError("timeline event must be an object")
        events.append(
            TimelineEvent(
                _parse_time(entry["time"]),
                entry["kind"],
                entry["name"],
                payload=entry.get("payload"),
            )
        )
    return Timeline(
        events,
        origin=_parse_time(data.get("origin", "0"), what="origin"),
        duration=_parse_dur(data.get("duration", "0"), what="duration"),
        name=data.get("name", "") or "",
    )


def _as_level(value, what="level"):
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    raise TypeError(f"{what} must be a bool or 0/1")


def _positive_rate(value, what="sample rate"):
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{what} must be a positive integer")
    return value


class StimulusDriver:
    """Base stimulus / TTL sink. Protocol calls ``stimulus_on`` / ``off`` / ``mark``.

    Richer line helpers (``set_line``, ``pulse``, ``arm`` / ``disarm``) are for
    custom shreds and hardware backends; defaults are no-ops.
    """

    def arm(self):
        return None

    def disarm(self):
        return None

    def reset(self):
        return None

    def stimulus_on(self, stim, when):
        return None

    def stimulus_off(self, stim, when):
        return None

    def mark(self, name, when):
        return None

    def set_line(self, line, level, when=None):
        return None

    def pulse(self, line, *, when=None):
        return None

    def get_line(self, line):
        return False

    @property
    def armed(self):
        return False

    @property
    def active(self):
        return ()


class StubDriver(StimulusDriver):
    """Records stimulus edges and digital lines. Swap for a real TTL / LED driver.

    ``log`` keeps protocol stimulus edges only (stable for tests). ``ops`` records
    every driver call, including ``arm`` / ``set_line`` / ``mark``.
    """

    def __init__(self, lines=()):
        self.log = []
        self.ops = []
        self._armed = False
        self._lines = {name: False for name in _channels(lines)}
        self._active = {}

    @property
    def armed(self):
        return self._armed

    @property
    def active(self):
        return tuple(self._active)

    @property
    def lines(self):
        return dict(self._lines)

    def arm(self):
        self._armed = True
        self.ops.append(("arm",))

    def disarm(self):
        self._armed = False
        self.ops.append(("disarm",))

    def reset(self):
        self._active.clear()
        for name in self._lines:
            self._lines[name] = False
        self.ops.append(("reset",))

    def clear(self):
        self.log.clear()
        self.ops.clear()
        self.reset()

    def get_line(self, line):
        if not isinstance(line, str) or not line:
            raise TypeError("line name must be a non-empty string")
        return bool(self._lines.get(line, False))

    def set_line(self, line, level, when=None):
        if not isinstance(line, str) or not line:
            raise TypeError("line name must be a non-empty string")
        level = _as_level(level, "line level")
        self._lines[line] = level
        self.ops.append(("set_line", line, level, when))

    def pulse(self, line, *, when=None):
        """Momentary high→low edge on a digital line (stub records both levels)."""
        self.set_line(line, True, when=when)
        self.set_line(line, False, when=when)

    def _line_from_payload(self, payload):
        if isinstance(payload, dict) and "line" in payload:
            line = payload["line"]
            if not isinstance(line, str) or not line:
                raise TypeError("stimulus payload 'line' must be a non-empty string")
            return line
        return None

    def stimulus_on(self, stim, when):
        self._active[stim.name] = stim
        entry = ("stimulus_on", stim.name, when, stim.payload)
        self.log.append(entry)
        self.ops.append(entry)
        line = self._line_from_payload(stim.payload)
        if line is not None:
            self.set_line(line, True, when=when)

    def stimulus_off(self, stim, when):
        self._active.pop(stim.name, None)
        entry = ("stimulus_off", stim.name, when, stim.payload)
        self.log.append(entry)
        self.ops.append(entry)
        line = self._line_from_payload(stim.payload)
        if line is not None:
            self.set_line(line, False, when=when)

    def mark(self, name, when):
        self.ops.append(("mark", name, when))


class SampleRecord:
    """One closed DAQ acquisition window (stub or hardware backend)."""

    __slots__ = ("name", "start", "end", "channels", "rate", "samples", "by_channel", "marks")

    def __init__(self, name, start, end, channels, rate, samples, by_channel, marks=()):
        self.name = name
        self.start = start
        self.end = end
        self.channels = tuple(channels)
        self.rate = rate
        self.samples = list(samples)
        self.by_channel = {ch: list(vals) for ch, vals in by_channel.items()}
        self.marks = tuple(marks)

    def as_dict(self):
        """JSON-safe snapshot: rational ``start`` / ``end`` / mark times."""
        return {
            "name": self.name,
            "start": _encode_time_or_dur(self.start),
            "end": _encode_time_or_dur(self.end),
            "channels": list(self.channels),
            "rate": self.rate,
            "samples": list(self.samples),
            "by_channel": {ch: list(vals) for ch, vals in self.by_channel.items()},
            "marks": [
                [name, _encode_time_or_dur(when)] for name, when in self.marks
            ],
        }

    def __eq__(self, other):
        if not isinstance(other, SampleRecord):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    def __repr__(self):
        return (
            f"SampleRecord({self.name!r}, start={self.start!r}, end={self.end!r}, "
            f"rate={self.rate}, n={len(self.samples)})"
        )


class DAQDevice:
    """Base acquisition device. Protocol calls ``window_open`` / ``close`` / ``mark``.

    ``configure`` / ``arm`` / ``inject`` support richer backends; defaults are no-ops.
    """

    def configure(self, *, channels=None, rate=None):
        return None

    def arm(self):
        return None

    def disarm(self):
        return None

    def reset(self):
        return None

    def window_open(self, window, when):
        return None

    def window_close(self, window, when):
        return None

    def mark(self, name, when):
        return None

    def inject(self, when, values, *, window=None):
        return None

    @property
    def armed(self):
        return False


class StubDAQ(DAQDevice):
    """Records acquisition windows and fills stub sample buffers.

    ``log`` keeps window open/close edges. ``ops`` records every DAQ call.
    ``buffers`` maps window name → list of dict snapshots; ``records`` holds
    typed ``SampleRecord`` values in close order.
    """

    def __init__(self, sample_rate=1000, channels=()):
        self.sample_rate = _positive_rate(sample_rate)
        self.channels = _channels(channels)
        self.log = []
        self.ops = []
        self.buffers = {}
        self.records = []
        self._armed = False
        self._open = {}

    @property
    def armed(self):
        return self._armed

    @property
    def open_windows(self):
        return tuple(self._open)

    def configure(self, *, channels=None, rate=None):
        if channels is not None:
            self.channels = _channels(channels)
        if rate is not None:
            self.sample_rate = _positive_rate(rate, "configure rate")
        self.ops.append(("configure", self.channels, self.sample_rate))

    def arm(self):
        self._armed = True
        self.ops.append(("arm",))

    def disarm(self):
        self._armed = False
        self.ops.append(("disarm",))

    def reset(self):
        self._open.clear()
        self.ops.append(("reset",))

    def clear(self):
        self.log.clear()
        self.ops.clear()
        self.buffers.clear()
        self.records.clear()
        self.reset()

    def _sample_index(self, start, when, rate):
        idx = int((when - start).seconds * rate)
        if idx < 0:
            return 0
        return idx

    def window_open(self, window, when):
        rate = window.rate if window.rate is not None else self.sample_rate
        channels = window.channels if window.channels else self.channels
        self._open[window.name] = {
            "window": window,
            "start": when,
            "rate": rate,
            "channels": channels,
            "marks": [],
            "writes": [],
        }
        entry = ("window_open", window.name, when, channels)
        self.log.append(entry)
        self.ops.append(entry)

    def window_close(self, window, when):
        state = self._open.pop(window.name, None)
        if state is None:
            start = when
            rate = window.rate if window.rate is not None else self.sample_rate
            channels = window.channels if window.channels else self.channels
            marks = []
            writes = []
        else:
            start = state["start"]
            rate = state["rate"]
            channels = state["channels"]
            marks = list(state["marks"])
            writes = list(state["writes"])
        n = int((when - start).seconds * rate)
        if n < 0:
            n = 0
        samples = [0.0] * n
        by_channel = {ch: [0.0] * n for ch in channels}
        for idx, mapping in writes:
            if idx >= n:
                continue
            for ch, value in mapping.items():
                if ch in by_channel:
                    by_channel[ch][idx] = float(value)
            if channels:
                # flat timeline follows the first configured channel
                first = channels[0]
                if first in mapping:
                    samples[idx] = float(mapping[first])
            elif len(mapping) == 1:
                samples[idx] = float(next(iter(mapping.values())))
        record = SampleRecord(
            window.name,
            start,
            when,
            channels,
            rate,
            samples,
            by_channel,
            marks=marks,
        )
        self.records.append(record)
        self.buffers.setdefault(window.name, []).append(record.as_dict())
        entry = ("window_close", window.name, when, channels)
        self.log.append(entry)
        self.ops.append(entry)

    def mark(self, name, when):
        self.ops.append(("mark", name, when))
        for state in self._open.values():
            state["marks"].append((name, when))

    def inject(self, when, values, *, window=None):
        """Write stub sample values into open window(s) at logical ``when``."""
        if isinstance(values, dict):
            mapping = {str(k): float(v) for k, v in values.items()}
        else:
            try:
                seq = list(values)
            except TypeError as exc:
                raise TypeError("inject values must be a mapping or sequence") from exc
            mapping = None
        targets = []
        if window is None:
            targets = list(self._open.values())
        else:
            key = window if isinstance(window, str) else window.name
            if key not in self._open:
                raise KeyError(f"window {key!r} is not open")
            targets = [self._open[key]]
        for state in targets:
            channels = state["channels"]
            if mapping is None:
                if channels and len(seq) != len(channels):
                    raise ValueError("inject sequence length must match window channels")
                if channels:
                    mapping_use = {ch: float(val) for ch, val in zip(channels, seq)}
                else:
                    if len(seq) != 1:
                        raise ValueError("inject sequence needs one value when no channels")
                    mapping_use = {"": float(seq[0])}
            else:
                mapping_use = mapping
            idx = self._sample_index(state["start"], when, state["rate"])
            state["writes"].append((idx, mapping_use))
        win_key = None
        if window is not None:
            win_key = window if isinstance(window, str) else window.name
        payload = dict(values) if isinstance(values, dict) else tuple(values)
        self.ops.append(("inject", when, payload, win_key))


def _normalize_inject_values(values):
    """JSON-safe inject payload: channel→float map or float sequence."""
    if isinstance(values, dict):
        out = {}
        for key, item in values.items():
            if not isinstance(key, str):
                raise TypeError("inject mapping keys must be str")
            out[key] = float(item)
        return out
    try:
        seq = list(values)
    except TypeError as exc:
        raise TypeError("inject values must be a mapping or sequence") from exc
    return [float(item) for item in seq]


def _inject_window_name(window):
    if window is None:
        return None
    if isinstance(window, str):
        if not window:
            raise TypeError("inject window name must be a non-empty string")
        return window
    if isinstance(window, Window):
        return window.name
    raise TypeError("inject window must be a name string, Window, or None")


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
    elif event.kind == "inject" and daq is not None:
        win = event.name if event.name else None
        daq.inject(event.time, event.payload, window=win)
    elif event.kind == "mark":
        if driver is not None:
            driver.mark(event.name, event.time)
        if daq is not None:
            daq.mark(event.name, event.time)


class Protocol:
    """Experiment sequence: stimuli, DAQ windows, waits, marks, and injects.

    The write cursor advances as steps are added. Pass ``onset=`` / ``start=`` /
    ``at=`` to place events absolutely relative to the protocol origin (and
    optionally ``advance=False`` so overlapping steps do not move the cursor).
    """

    def __init__(self, name=""):
        if not isinstance(name, str):
            raise TypeError("protocol name must be a string")
        self.name = name
        self._cursor = Dur(0)
        self._stimuli = []
        self._windows = []
        self._marks = []
        self._injects = []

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
    def injects(self):
        """Scheduled injects as ``(at, values, window_name_or_None)`` tuples."""
        return tuple(self._injects)

    @property
    def duration(self):
        ends = [self._cursor]
        ends.extend(s.end for s in self._stimuli)
        ends.extend(w.end for w in self._windows)
        ends.extend(when for when, _values, _window in self._injects)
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

    def inject(self, values, *, at=None, window=None, advance=False):
        """Schedule a DAQ inject at the write cursor (or absolute ``at=``).

        ``values`` is a channel→float mapping or a float sequence (same shapes
        ``StubDAQ.inject`` accepts). ``window`` names the target acquisition
        window (string / ``Window``); ``None`` means every open window at
        playback. Default ``advance=False`` — injects are point events and do
        not move the cursor unless ``advance=True`` (cursor jumps to ``at``).

        During ``run`` / ``Session``, a attached DAQ receives
        ``daq.inject(when, values, window=...)``. Without a DAQ the timeline
        still carries the ``inject`` edge. Named-window injects outside an open
        window raise on ``StubDAQ`` (``KeyError``); ``window=None`` with no
        open windows is a no-op write (ops still record the call).
        """
        when = self._cursor if at is None else _as_dur(at, "set inject time")
        if when.seconds < 0:
            raise TypeError("inject time cannot be negative")
        payload = _normalize_inject_values(values)
        win_name = _inject_window_name(window)
        self._injects.append((when, payload, win_name))
        if advance and when > self._cursor:
            self._cursor = when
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
        for when, values, win_name in other._injects:
            self._injects.append((shift + when, values, win_name))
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
        for when, values, win_name in self._injects:
            events.append(
                TimelineEvent(
                    origin + when,
                    "inject",
                    win_name or "",
                    payload=values,
                )
            )
        return Timeline(
            events,
            origin=origin,
            duration=self.duration,
            name=self.name,
        )

    def play(self, *, origin=None, driver=None, daq=None, fired=None):
        """Generator shred: wake at each planned edge and dispatch stubs.

        Use as ``clock.spork(protocol.play(...))`` then ``clock.run()``, or
        call ``protocol.run(clock)``. Marks are forwarded to ``driver.mark`` /
        ``daq.mark`` when those backends are provided.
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

    def run(self, clock, *, origin=None, driver=None, daq=None, arm=True):
        """Spork ``play`` on ``clock``, drain shreds, return ``(timeline, fired)``.

        When ``arm`` is true (default), call ``arm`` / ``disarm`` on the driver
        and DAQ around the run so backends can prepare hardware or stub state.
        """
        fired = []
        timeline = self.plan(origin=origin)
        if arm:
            if driver is not None:
                driver.arm()
            if daq is not None:
                daq.arm()
        try:
            with clock:
                clock.spork(self.play(origin=origin, driver=driver, daq=daq, fired=fired))
            clock.run()
        finally:
            if arm:
                if driver is not None:
                    driver.disarm()
                if daq is not None:
                    daq.disarm()
        return timeline, fired

    def __repr__(self):
        return (
            f"Protocol(name={self.name!r}, duration={self.duration!r}, "
            f"stimuli={len(self._stimuli)}, windows={len(self._windows)}, "
            f"injects={len(self._injects)})"
        )


def _as_seed(value, what="seed"):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{what} must be an int or None")
    return value


def _parse_isi_jitter(value):
    """Normalize ``isi_jitter`` to ``None``, a ``Dur``, or ``(Dur, Dur)``.

    A single ``Dur`` is a fixed add-on to base ``isi``. A ``(lo, hi)`` pair
    (both ``Dur``) is sampled uniformly per gap. Both ends must be
    non-negative and ``lo <= hi``.
    """
    if value is None:
        return None
    if isinstance(value, Dur):
        if value.seconds < 0:
            raise TypeError("isi_jitter cannot be negative")
        return value
    if isinstance(value, tuple) and len(value) == 2:
        lo = _as_dur(value[0], "set isi_jitter lo")
        hi = _as_dur(value[1], "set isi_jitter hi")
        if lo.seconds < 0 or hi.seconds < 0:
            raise TypeError("isi_jitter bounds cannot be negative")
        if lo > hi:
            raise ValueError("isi_jitter lo must be <= hi")
        return (lo, hi)
    raise TypeError("isi_jitter must be a Dur, (lo, hi) Dur pair, or None")


def _encode_isi_jitter(value):
    if value is None:
        return None
    if isinstance(value, Dur):
        return _encode_time_or_dur(value)
    return [_encode_time_or_dur(value[0]), _encode_time_or_dur(value[1])]


def _sample_isi_jitter(rng, jitter):
    """Draw one jitter ``Dur`` (fixed or uniform in ``[lo, hi]``)."""
    if jitter is None:
        return Dur(0)
    if isinstance(jitter, Dur):
        return jitter
    lo, hi = jitter
    if lo == hi:
        return lo
    # Fraction(float) is bit-exact for the Random stream → deterministic Dur.
    u = Fraction(rng.random())
    return Dur(lo.seconds + (hi.seconds - lo.seconds) * u)


# Wide Session CSV: one row per trial; session fields repeated.
# ``isi_jitter`` / ``order`` use ``;`` to join multi-value cells.
_SESSION_CSV_FIELDS = (
    "name",
    "session_isi",
    "shuffle",
    "seed",
    "isi_jitter",
    "order",
    "index",
    "planned_index",
    "origin",
    "isi",
)


def _encode_csv_isi_jitter(value):
    encoded = _encode_isi_jitter(value)
    if encoded is None:
        return ""
    if isinstance(encoded, list):
        return ";".join(encoded)
    return encoded


def _encode_csv_order(order):
    return ";".join(str(i) for i in order)


class TrialResult:
    """One trial from ``Session.run``: timeline, fired edges, and stub slices.

    ``index`` is the execution position (0..N-1). ``planned_index`` is the
    pre-shuffle trial slot (equals ``index`` when ``shuffle=False``).
    ``isi`` is the effective inter-trial interval *before* this trial
    (``Dur(0)`` for the first execution).
    """

    __slots__ = (
        "index",
        "planned_index",
        "origin",
        "isi",
        "timeline",
        "fired",
        "driver_log",
        "records",
    )

    def __init__(
        self,
        index,
        origin,
        timeline,
        fired,
        driver_log=(),
        records=(),
        *,
        planned_index=None,
        isi=None,
    ):
        if isinstance(index, bool) or not isinstance(index, int) or index < 0:
            raise ValueError("trial index must be a non-negative integer")
        if planned_index is None:
            planned_index = index
        if (
            isinstance(planned_index, bool)
            or not isinstance(planned_index, int)
            or planned_index < 0
        ):
            raise ValueError("planned_index must be a non-negative integer")
        if isi is None:
            isi = Dur(0)
        else:
            isi = _as_dur(isi, "set trial isi")
        if isi.seconds < 0:
            raise TypeError("trial isi cannot be negative")
        self.index = index
        self.planned_index = planned_index
        self.origin = _as_time(origin, "set trial origin")
        self.isi = isi
        self.timeline = timeline
        self.fired = tuple(fired)
        self.driver_log = tuple(driver_log)
        self.records = tuple(records)

    def as_dict(self):
        """JSON-safe snapshot (rational times; nested timeline / record dicts)."""
        return {
            "index": self.index,
            "planned_index": self.planned_index,
            "origin": _encode_time_or_dur(self.origin),
            "isi": _encode_time_or_dur(self.isi),
            "timeline": self.timeline.as_dict(),
            "fired": [event.as_dict() for event in self.fired],
            "driver_log": _jsonable(self.driver_log, what="driver_log"),
            "records": [
                r.as_dict() if hasattr(r, "as_dict") else _jsonable(r, what="record")
                for r in self.records
            ],
        }

    def to_jsonable(self):
        """Alias for ``as_dict`` — full trial snapshot for ``json.dumps``."""
        return self.as_dict()

    def to_json(self, **kwargs):
        return json.dumps(self.as_dict(), **kwargs)

    def __eq__(self, other):
        if not isinstance(other, TrialResult):
            return NotImplemented
        return self.as_dict() == other.as_dict()

    def __repr__(self):
        return (
            f"TrialResult(index={self.index}, planned_index={self.planned_index}, "
            f"origin={self.origin!r}, isi={self.isi!r}, "
            f"events={len(self.fired)}, records={len(self.records)})"
        )


class Session:
    """Run a template ``Protocol`` N times on one clock (sequential trials).

    Holds the protocol and an optional inter-trial ``isi``. ``run`` advances
    the shared clock, collecting per-trial ``(timeline, fired)`` plus the
    ``StubDriver.log`` / ``StubDAQ.records`` entries added in that trial.

    When ``arm=True`` (default), the session arms the driver and DAQ **once**
    around all trials and disarms in a ``finally`` — matching ``Protocol.run``
    semantics without nested arm/disarm. Between trials the session calls
    ``driver.reset()`` / ``daq.reset()`` so TTL lines and open windows clear,
    but prior ``records`` / ``log`` entries stay (Session indexes the new
    slice per trial).

    ``run(..., shuffle=False, seed=None, isi_jitter=None)`` optionally reorders
    the planned trial index list and/or adds a jitter ``Dur`` (fixed or
    ``(lo, hi)`` uniform) to base ``isi`` between trials — never before the
    first. RNG defaults: ``seed=0`` when ``shuffle`` or range jitter needs a
    stream (document / recover via ``as_dict``). Same seed → same order and
    jitter sequence.
    """

    def __init__(self, protocol, *, isi=None, name=""):
        if not isinstance(protocol, Protocol):
            raise TypeError("session protocol must be a Protocol")
        if not isinstance(name, str):
            raise TypeError("session name must be a string")
        self.protocol = protocol
        if isi is None:
            isi = Dur(0)
        else:
            isi = _as_dur(isi, "set session isi")
        if isi.seconds < 0:
            raise TypeError("session isi cannot be negative")
        self.isi = isi
        self.name = name if name else protocol.name
        self._trials = []
        self._shuffle = False
        self._seed = None
        self._isi_jitter = None
        self._order = []

    @property
    def trials(self):
        return tuple(self._trials)

    @property
    def order(self):
        """Planned trial indices in execution order from the last ``run``."""
        return tuple(self._order)

    @property
    def shuffle(self):
        """Whether the last ``run`` requested shuffle."""
        return self._shuffle

    @property
    def seed(self):
        """Seed used for the last ``run`` (``None`` if RNG was unused)."""
        return self._seed

    @property
    def isi_jitter(self):
        """Jitter spec from the last ``run`` (``None``, ``Dur``, or ``(lo, hi)``)."""
        return self._isi_jitter

    def as_dict(self):
        """JSON-safe session snapshot (rational ``isi``; trial ``as_dict`` rows)."""
        return {
            "name": self.name,
            "isi": _encode_time_or_dur(self.isi),
            "shuffle": self._shuffle,
            "seed": self._seed,
            "isi_jitter": _encode_isi_jitter(self._isi_jitter),
            "order": list(self._order),
            "trials": [trial.as_dict() for trial in self._trials],
        }

    def to_jsonable(self):
        """Alias for ``as_dict`` — full session snapshot for ``json.dumps``."""
        return self.as_dict()

    def to_json(self, **kwargs):
        """Serialize with stdlib ``json.dumps`` (JSON-safe ``as_dict``)."""
        return json.dumps(self.as_dict(), **kwargs)

    def to_csv(self, path_or_file):
        """Write a wide trial CSV (same text as ``dumps_session_csv``).

        ``path_or_file`` is a filesystem path or a text file object. One data
        row per trial; session metadata columns are repeated. Nested timeline
        / fired / records stay in JSON — this is the tabular snapshot view.
        """
        text = dumps_session_csv(self)
        if hasattr(path_or_file, "write"):
            path_or_file.write(text)
            return
        with open(path_or_file, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)

    def run(
        self,
        clock,
        *,
        trials=1,
        driver=None,
        daq=None,
        arm=True,
        shuffle=False,
        seed=None,
        isi_jitter=None,
    ):
        """Run the template protocol ``trials`` times on ``clock``.

        Each trial's origin is ``clock.now`` at its start. After the first
        executed trial, ``isi + jitter`` is advanced and stubs are ``reset()``
        before the next. ``shuffle=True`` reorders planned indices
        ``0..trials-1`` with ``random.Random(seed)`` (``seed`` defaults to
        ``0`` when a stream is needed). ``isi_jitter`` is a fixed ``Dur`` or
        ``(lo, hi)`` pair added to base ``isi`` between trials only.

        Returns ``self`` (read ``.trials`` / ``.order`` / ``.as_dict()`` /
        ``.to_json()`` / ``.to_csv()``).
        """
        if isinstance(trials, bool) or not isinstance(trials, int) or trials < 1:
            raise ValueError("trial count must be a positive integer")
        if not isinstance(shuffle, bool):
            raise TypeError("shuffle must be a bool")
        seed = _as_seed(seed, "seed")
        jitter = _parse_isi_jitter(isi_jitter)
        needs_rng = shuffle or (isinstance(jitter, tuple) and jitter[0] != jitter[1])
        if needs_rng:
            if seed is None:
                seed = 0
            rng = random.Random(seed)
        else:
            rng = None
            # Preserve an explicit seed in the snapshot even when unused.
            # Leave None when the caller omitted it and no stream was needed.

        order = list(range(trials))
        if shuffle:
            rng.shuffle(order)

        self._trials = []
        self._shuffle = shuffle
        self._seed = seed
        self._isi_jitter = jitter
        self._order = list(order)

        if arm:
            if driver is not None:
                driver.arm()
            if daq is not None:
                daq.arm()
        try:
            for exec_index, planned_index in enumerate(order):
                effective_isi = Dur(0)
                if exec_index > 0:
                    effective_isi = self.isi + _sample_isi_jitter(rng, jitter)
                    if effective_isi.seconds < 0:
                        raise TypeError("effective isi cannot be negative")
                    if effective_isi.seconds > 0:
                        clock.advance(effective_isi)
                    if driver is not None:
                        driver.reset()
                    if daq is not None:
                        daq.reset()
                log_start = (
                    len(driver.log)
                    if driver is not None and hasattr(driver, "log")
                    else None
                )
                rec_start = (
                    len(daq.records)
                    if daq is not None and hasattr(daq, "records")
                    else None
                )
                origin = clock.now
                timeline, fired = self.protocol.run(
                    clock,
                    origin=origin,
                    driver=driver,
                    daq=daq,
                    arm=False,
                )
                driver_log = ()
                if log_start is not None:
                    driver_log = tuple(driver.log[log_start:])
                records = ()
                if rec_start is not None:
                    records = tuple(daq.records[rec_start:])
                self._trials.append(
                    TrialResult(
                        exec_index,
                        origin,
                        timeline,
                        fired,
                        driver_log=driver_log,
                        records=records,
                        planned_index=planned_index,
                        isi=effective_isi,
                    )
                )
        finally:
            if arm:
                if driver is not None:
                    driver.disarm()
                if daq is not None:
                    daq.disarm()
        return self

    def __repr__(self):
        return (
            f"Session(name={self.name!r}, isi={self.isi!r}, "
            f"protocol={self.protocol!r}, trials={len(self._trials)})"
        )


def dumps_session_csv(session):
    """Return a deterministic wide CSV string for ``session`` (stdlib ``csv``).

    Header columns: ``name``, ``session_isi``, ``shuffle``, ``seed``,
    ``isi_jitter``, ``order``, ``index``, ``planned_index``, ``origin``,
    ``isi``. One row per trial (session fields repeated). Rational times use
    the same encoding as JSON. ``isi_jitter`` range and ``order`` join with
    ``;``. Empty / unused optional fields are blank cells. An unrun session
    yields the header only.
    """
    if not isinstance(session, Session):
        raise TypeError("dumps_session_csv expects a Session")
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(
        buf,
        fieldnames=_SESSION_CSV_FIELDS,
        lineterminator="\n",
    )
    writer.writeheader()
    name = session.name
    session_isi = _encode_time_or_dur(session.isi)
    shuffle = "true" if session.shuffle else "false"
    seed = "" if session.seed is None else str(session.seed)
    isi_jitter = _encode_csv_isi_jitter(session.isi_jitter)
    order = _encode_csv_order(session.order)
    for trial in session.trials:
        writer.writerow(
            {
                "name": name,
                "session_isi": session_isi,
                "shuffle": shuffle,
                "seed": seed,
                "isi_jitter": isi_jitter,
                "order": order,
                "index": trial.index,
                "planned_index": trial.planned_index,
                "origin": _encode_time_or_dur(trial.origin),
                "isi": _encode_time_or_dur(trial.isi),
            }
        )
    return buf.getvalue()


__all__ = [
    "DAQDevice",
    "LabEngine",
    "Metric",
    "Protocol",
    "SampleRecord",
    "Sensor",
    "Session",
    "Stimulus",
    "StimulusDriver",
    "StubDAQ",
    "StubDriver",
    "Timeline",
    "TimelineEvent",
    "TrialResult",
    "Window",
    "dumps_session_csv",
    "dumps_timeline",
    "engine",
    "loads_timeline",
    "metric",
    "sensor",
]
