"""MIDI/DMX cue schedule on Torque's logical clock.

Shreds stamp cues at logical ``now`` via ``yield`` / ``await (~d)``. Offline,
``CueSchedule.events()`` returns a deterministic list ordered by time then
insertion. Live, an optional backend (``StubBackend`` or ``MidoBackend`` when
``mido`` is installed) receives each cue as it is stamped.

This module does not sleep on the wall clock and does not advance the
scheduler; it only records (and optionally dispatches) at the current
logical time.
"""

from __future__ import annotations

from fractions import Fraction
from typing import Mapping, Optional, Sequence, Union

from torque.context import current_clock
from torque.types import Time

_NUMBER = (int, float, Fraction)

ChannelMap = Union[Mapping[int, int], Sequence[tuple[int, int]]]


def _as_int(value, what: str, *, lo: int, hi: int) -> int:
    if isinstance(value, bool) or not isinstance(value, _NUMBER):
        raise TypeError(f"cannot set {what} to {type(value).__name__}")
    if isinstance(value, float):
        if not value.is_finite() or value != int(value):
            raise ValueError(f"{what} must be an integer in [{lo}, {hi}]")
        value = int(value)
    elif isinstance(value, Fraction):
        if value.denominator != 1:
            raise ValueError(f"{what} must be an integer in [{lo}, {hi}]")
        value = int(value)
    if value < lo or value > hi:
        raise ValueError(f"{what} must be an integer in [{lo}, {hi}]")
    return int(value)


def _normalize_dmx_channels(channel_values: ChannelMap) -> tuple[tuple[int, int], ...]:
    if isinstance(channel_values, Mapping):
        items = list(channel_values.items())
    else:
        try:
            items = list(channel_values)
        except TypeError as exc:
            raise TypeError("dmx channels must be a mapping or sequence of pairs") from exc
    out = []
    seen = set()
    for item in items:
        try:
            ch, val = item
        except (TypeError, ValueError) as exc:
            raise TypeError("dmx channels must be (channel, value) pairs") from exc
        ch_i = _as_int(ch, "dmx channel", lo=1, hi=512)
        val_i = _as_int(val, "dmx value", lo=0, hi=255)
        if ch_i in seen:
            raise ValueError(f"duplicate dmx channel {ch_i}")
        seen.add(ch_i)
        out.append((ch_i, val_i))
    out.sort(key=lambda pair: pair[0])
    return tuple(out)


class CueEvent:
    """One stamped cue on the logical timeline.

    MIDI kinds use ``channel`` (0–15). DMX uses ``universe`` and sorted
    ``channels`` ``(address, value)`` pairs.
    """

    __slots__ = (
        "time",
        "kind",
        "channel",
        "note",
        "velocity",
        "controller",
        "value",
        "universe",
        "channels",
        "index",
    )

    def __init__(
        self,
        time: Time,
        kind: str,
        *,
        channel: Optional[int] = None,
        note: Optional[int] = None,
        velocity: Optional[int] = None,
        controller: Optional[int] = None,
        value: Optional[int] = None,
        universe: Optional[int] = None,
        channels: Optional[tuple[tuple[int, int], ...]] = None,
        index: int = 0,
    ):
        if not isinstance(time, Time):
            raise TypeError("cue time must be a Time")
        self.time = time
        self.kind = kind
        self.channel = channel
        self.note = note
        self.velocity = velocity
        self.controller = controller
        self.value = value
        self.universe = universe
        self.channels = channels
        self.index = index

    def as_tuple(self):
        """Stable, hashable snapshot for tests and offline diffs."""
        return (
            self.time.seconds,
            self.kind,
            self.channel,
            self.note,
            self.velocity,
            self.controller,
            self.value,
            self.universe,
            self.channels,
            self.index,
        )

    def __eq__(self, other):
        if not isinstance(other, CueEvent):
            return NotImplemented
        return self.as_tuple() == other.as_tuple()

    def __repr__(self):
        parts = [f"time={self.time}", f"kind={self.kind!r}"]
        if self.kind in ("note_on", "note_off"):
            parts.extend(
                [
                    f"channel={self.channel}",
                    f"note={self.note}",
                    f"velocity={self.velocity}",
                ]
            )
        elif self.kind == "cc":
            parts.extend(
                [
                    f"channel={self.channel}",
                    f"controller={self.controller}",
                    f"value={self.value}",
                ]
            )
        elif self.kind == "dmx":
            parts.extend([f"universe={self.universe}", f"channels={self.channels}"])
        parts.append(f"index={self.index}")
        return f"CueEvent({', '.join(parts)})"


class CueBackend:
    """Live sink for stamped cues. Default methods are no-ops."""

    def note_on(self, channel: int, note: int, velocity: int) -> None:
        return None

    def note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        return None

    def cc(self, channel: int, controller: int, value: int) -> None:
        return None

    def dmx(self, universe: int, channels: Sequence[tuple[int, int]]) -> None:
        return None


class StubBackend(CueBackend):
    """Records live dispatches for dry-run and tests."""

    def __init__(self):
        self.sent: list[tuple] = []

    def note_on(self, channel: int, note: int, velocity: int) -> None:
        self.sent.append(("note_on", channel, note, velocity))

    def note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        self.sent.append(("note_off", channel, note, velocity))

    def cc(self, channel: int, controller: int, value: int) -> None:
        self.sent.append(("cc", channel, controller, value))

    def dmx(self, universe: int, channels: Sequence[tuple[int, int]]) -> None:
        self.sent.append(("dmx", universe, tuple(channels)))

    def clear(self) -> None:
        self.sent.clear()


def has_mido() -> bool:
    """True when the optional ``mido`` package can be imported."""
    try:
        import mido  # noqa: F401
    except ImportError:
        return False
    return True


class MidoBackend(CueBackend):
    """Optional live MIDI via ``mido``. DMX is not sent (use a DMX backend).

    ``port`` may be an open mido output, or ``None`` to open ``port_name``
    (default port when omitted). Requires ``pip install mido``.
    """

    def __init__(self, port=None, port_name: Optional[str] = None):
        try:
            import mido
        except ImportError as exc:
            raise ImportError(
                "mido is not installed. Install the optional dependency:\n"
                "  pip install mido\n"
                "Or use StubBackend / no backend for offline cue lists."
            ) from exc
        self._mido = mido
        self._owns_port = False
        if port is not None:
            self.port = port
        else:
            self.port = mido.open_output(port_name) if port_name else mido.open_output()
            self._owns_port = True

    def note_on(self, channel: int, note: int, velocity: int) -> None:
        self.port.send(
            self._mido.Message("note_on", channel=channel, note=note, velocity=velocity)
        )

    def note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        self.port.send(
            self._mido.Message("note_off", channel=channel, note=note, velocity=velocity)
        )

    def cc(self, channel: int, controller: int, value: int) -> None:
        self.port.send(
            self._mido.Message(
                "control_change", channel=channel, control=controller, value=value
            )
        )

    def dmx(self, universe: int, channels: Sequence[tuple[int, int]]) -> None:
        # MIDI ports do not carry DMX; leave a no-op so mixed schedules work.
        return None

    def close(self) -> None:
        if self._owns_port and self.port is not None:
            self.port.close()
            self.port = None


class CueSchedule:
    """Cue API driven by shreds on a logical clock.

    Bind a ``clock`` to stamp against that clock's ``now``, or omit it and use
    the current clock (``with clock:`` / inside a shred). Pass ``backend`` for
    live dispatch; omit it for offline-only recording.
    """

    def __init__(self, clock=None, backend: Optional[CueBackend] = None):
        self._clock = clock
        self._backend = backend if backend is not None else CueBackend()
        self._events: list[CueEvent] = []
        self._seq = 0

    @property
    def backend(self) -> CueBackend:
        return self._backend

    @backend.setter
    def backend(self, backend: CueBackend) -> None:
        if backend is None:
            raise TypeError("backend must not be None; use CueBackend() for a no-op")
        self._backend = backend

    def _now(self) -> Time:
        if self._clock is not None:
            return self._clock.now
        return current_clock().now

    def _record(self, event: CueEvent) -> CueEvent:
        self._events.append(event)
        self._seq += 1
        return event

    def note_on(self, channel: int, note: int, velocity: int = 100) -> CueEvent:
        ch = _as_int(channel, "midi channel", lo=0, hi=15)
        n = _as_int(note, "midi note", lo=0, hi=127)
        vel = _as_int(velocity, "midi velocity", lo=0, hi=127)
        event = CueEvent(
            self._now(),
            "note_on",
            channel=ch,
            note=n,
            velocity=vel,
            index=self._seq,
        )
        self._record(event)
        self._backend.note_on(ch, n, vel)
        return event

    def note_off(self, channel: int, note: int, velocity: int = 0) -> CueEvent:
        ch = _as_int(channel, "midi channel", lo=0, hi=15)
        n = _as_int(note, "midi note", lo=0, hi=127)
        vel = _as_int(velocity, "midi velocity", lo=0, hi=127)
        event = CueEvent(
            self._now(),
            "note_off",
            channel=ch,
            note=n,
            velocity=vel,
            index=self._seq,
        )
        self._record(event)
        self._backend.note_off(ch, n, vel)
        return event

    def cc(self, channel: int, controller: int, value: int) -> CueEvent:
        ch = _as_int(channel, "midi channel", lo=0, hi=15)
        ctrl = _as_int(controller, "midi controller", lo=0, hi=127)
        val = _as_int(value, "midi cc value", lo=0, hi=127)
        event = CueEvent(
            self._now(),
            "cc",
            channel=ch,
            controller=ctrl,
            value=val,
            index=self._seq,
        )
        self._record(event)
        self._backend.cc(ch, ctrl, val)
        return event

    def dmx(self, universe: int, channel_values: ChannelMap) -> CueEvent:
        uni = _as_int(universe, "dmx universe", lo=0, hi=65535)
        channels = _normalize_dmx_channels(channel_values)
        event = CueEvent(
            self._now(),
            "dmx",
            universe=uni,
            channels=channels,
            index=self._seq,
        )
        self._record(event)
        self._backend.dmx(uni, channels)
        return event

    def events(self) -> list[CueEvent]:
        """Deterministic offline list: time ascending, then insertion index."""
        return sorted(self._events, key=lambda e: (e.time.seconds, e.index))

    def clear(self) -> None:
        self._events.clear()
        self._seq = 0

    def __len__(self) -> int:
        return len(self._events)

    def __repr__(self):
        return f"CueSchedule(events={len(self._events)}, backend={type(self._backend).__name__})"


__all__ = [
    "CueBackend",
    "CueEvent",
    "CueSchedule",
    "MidoBackend",
    "StubBackend",
    "has_mido",
]
