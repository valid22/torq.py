"""MIDI/DMX cue schedule on Torque's logical clock.

Shreds stamp cues at logical ``now`` via ``yield`` / ``await (~d)``. Offline,
``CueSchedule.events()`` returns a deterministic list ordered by time then
insertion. ``CueSchedule.to_midi`` / ``save_midi`` export stamped MIDI kinds
to a Standard MIDI File when optional ``mido`` is installed (DMX is skipped).
Live, an optional backend (``StubBackend``, ``MidoBackend`` when ``mido`` is
installed, or ``CompositeBackend``) receives each cue as it is stamped.

Lane sugar (MIDI/DMX only): build an untagged cue, tag a channel or universe
with ``|``, then hand off to a schedule::

    (midi.note(60) | midi.ch(1)) >> cues
    (dmx.cue({1: 255}) | dmx.u(2)) >> cues

``|`` is **not** a general typed handoff (use shared ``.to`` / ``>>`` on
``Flow`` / ``Node`` for that). Always parenthesize mixes with ``>>``.

This module does not sleep on the wall clock and does not advance the
scheduler; it only records (and optionally dispatches) at the current
logical time.
"""

from __future__ import annotations

import warnings
from fractions import Fraction
from typing import Mapping, Optional, Sequence, Union

from torq.context import current_clock
from torq.ops import Flow
from torq.types import Time

_NUMBER = (int, float, Fraction)
_DMX_CHANNELS = 512
_MIDI_KINDS = frozenset(
    {
        "note_on",
        "note_off",
        "cc",
        "program_change",
        "pitch_bend",
        "aftertouch",
        "poly_aftertouch",
        "sysex",
    }
)
# Default SMF mapping: 480 TPB at 500_000 µs/beat (= 120 BPM).
_DEFAULT_TICKS_PER_BEAT = 480
_DEFAULT_TEMPO_US = 500_000

ChannelMap = Union[Mapping[int, int], Sequence[tuple[int, int]]]


def _require_mido():
    """Import ``mido`` or raise a clear ``ImportError`` (same spirit as ``MidoBackend``)."""
    try:
        import mido
    except ImportError as exc:
        raise ImportError(
            "mido is not installed. Install the optional dependency:\n"
            "  pip install mido\n"
            "Or: pip install 'torqpy[midi]'\n"
            "Offline CueSchedule.events() works without mido; "
            "to_midi / save_midi require it."
        ) from exc
    return mido


def _seconds_to_ticks(
    seconds: Fraction, *, ticks_per_beat: int, tempo: int
) -> int:
    """Map logical seconds → absolute SMF ticks under a fixed tempo.

    ``ticks = round(seconds * ticks_per_beat * 1_000_000 / tempo)`` where
    ``tempo`` is microseconds per quarter note (SMF set_tempo).
    """
    if ticks_per_beat < 1:
        raise ValueError("ticks_per_beat must be >= 1")
    if tempo < 1:
        raise ValueError("tempo must be >= 1 (microseconds per quarter note)")
    absolute = Fraction(seconds) * ticks_per_beat * 1_000_000 / tempo
    return int(round(absolute))


def _cue_to_mido_message(mido, event: "CueEvent"):
    """Build an absolute-time-free ``mido.Message`` for a MIDI cue kind."""
    kind = event.kind
    if kind == "note_on":
        return mido.Message(
            "note_on",
            channel=event.channel,
            note=event.note,
            velocity=event.velocity,
            time=0,
        )
    if kind == "note_off":
        return mido.Message(
            "note_off",
            channel=event.channel,
            note=event.note,
            velocity=event.velocity,
            time=0,
        )
    if kind == "cc":
        return mido.Message(
            "control_change",
            channel=event.channel,
            control=event.controller,
            value=event.value,
            time=0,
        )
    if kind == "program_change":
        return mido.Message(
            "program_change",
            channel=event.channel,
            program=event.value,
            time=0,
        )
    if kind == "pitch_bend":
        # CueSchedule stores absolute 0–16383 (center 8192);
        # mido pitchwheel is signed −8192…8191 with center 0.
        return mido.Message(
            "pitchwheel",
            channel=event.channel,
            pitch=event.value - 8192,
            time=0,
        )
    if kind == "aftertouch":
        # Channel pressure (MIDI channel aftertouch); mido type is ``aftertouch``.
        return mido.Message(
            "aftertouch",
            channel=event.channel,
            value=event.value,
            time=0,
        )
    if kind == "poly_aftertouch":
        # Per-note pressure; mido type is ``polytouch``.
        return mido.Message(
            "polytouch",
            channel=event.channel,
            note=event.note,
            value=event.value,
            time=0,
        )
    if kind == "sysex":
        # mido expects the inner payload only (no F0/F7 framing).
        return mido.Message("sysex", data=list(event.data), time=0)
    raise ValueError(f"not a MIDI cue kind: {kind!r}")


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
        ch_i = _as_int(ch, "dmx channel", lo=1, hi=_DMX_CHANNELS)
        val_i = _as_int(val, "dmx value", lo=0, hi=255)
        if ch_i in seen:
            raise ValueError(f"duplicate dmx channel {ch_i}")
        seen.add(ch_i)
        out.append((ch_i, val_i))
    out.sort(key=lambda pair: pair[0])
    return tuple(out)


def _normalize_sysex_data(data) -> bytes:
    """Normalize sysex payload bytes (without ``F0``/``F7`` framing).

    Accepts ``bytes`` / ``bytearray`` or a sequence of ints in ``0–255``.
    Empty payloads are rejected.
    """
    if isinstance(data, (bytes, bytearray)):
        payload = bytes(data)
    elif isinstance(data, str):
        raise TypeError(
            "sysex data must be bytes or a sequence of ints 0–255, not str"
        )
    else:
        try:
            items = list(data)
        except TypeError as exc:
            raise TypeError(
                "sysex data must be bytes or a sequence of ints 0–255"
            ) from exc
        payload = bytes(
            _as_int(item, "sysex data byte", lo=0, hi=255) for item in items
        )
    if not payload:
        raise ValueError("sysex data must be non-empty")
    return payload


# --- MIDI/DMX lane tags (`|`) -------------------------------------------------
# Restricted sugar: channel / universe tagging only. Not a general handoff.
# Style: always parenthesize mixes with ``>>`` — ``(note(60) | ch(1)) >> cues``.


class MidiChannel:
    """MIDI channel lane tag (0–15). Right operand of ``cue | ch(n)``."""

    __slots__ = ("_channel",)

    def __init__(self, channel: int):
        self._channel = _as_int(channel, "midi channel", lo=0, hi=15)

    @property
    def channel(self) -> int:
        return self._channel

    def __repr__(self):
        return f"ch({self._channel})"

    def __ror__(self, other):
        # ``plain | ch(n)`` with a non-cue left (e.g. ``int``) must not silently
        # fall through to bitwise OR.
        raise TypeError(
            f"cannot apply midi channel lane to {type(other).__name__}; "
            "left operand must be a MIDI cue (e.g. note(...), cc(...))"
        )


class DmxUniverse:
    """DMX universe lane tag. Right operand of ``cue | u(n)``."""

    __slots__ = ("_universe",)

    def __init__(self, universe: int):
        self._universe = _as_int(universe, "dmx universe", lo=0, hi=65535)

    @property
    def universe(self) -> int:
        return self._universe

    def __repr__(self):
        return f"u({self._universe})"

    def __ror__(self, other):
        raise TypeError(
            f"cannot apply dmx universe lane to {type(other).__name__}; "
            "left operand must be a DMX cue (e.g. dmx.cue(...))"
        )


def ch(channel: int) -> MidiChannel:
    """MIDI channel lane ``0–15`` for ``midi_cue | ch(n)``."""
    return MidiChannel(channel)


def u(universe: int) -> DmxUniverse:
    """DMX universe lane for ``dmx_cue | u(n)``."""
    return DmxUniverse(universe)


class MidiCue(Flow):
    """Channel-free MIDI cue payload; tag with ``| ch(n)``, then ``>>`` a schedule.

    Builders: :func:`note`, :func:`note_off`, :func:`cc`, :func:`program_change`,
    :func:`pitch_bend`, :func:`aftertouch`, :func:`poly_aftertouch` (also under
    the :data:`midi` namespace). Sysex has no channel lane — stamp via
    :meth:`CueSchedule.sysex` as usual.
    """

    __slots__ = (
        "kind",
        "note",
        "velocity",
        "controller",
        "value",
        "_channel",
    )

    def __init__(
        self,
        kind: str,
        *,
        note: Optional[int] = None,
        velocity: Optional[int] = None,
        controller: Optional[int] = None,
        value: Optional[int] = None,
        channel: Optional[int] = None,
    ):
        if kind not in _MIDI_KINDS - {"sysex"}:
            raise ValueError(f"unsupported midi cue kind {kind!r}")
        self.kind = kind
        self.note = note
        self.velocity = velocity
        self.controller = controller
        self.value = value
        self._channel = (
            None
            if channel is None
            else _as_int(channel, "midi channel", lo=0, hi=15)
        )

    @property
    def channel(self) -> Optional[int]:
        return self._channel

    def __or__(self, other):
        if not isinstance(other, MidiChannel):
            raise TypeError(
                "MIDI cues only accept midi.ch(n) / ch(n) lane tags; "
                "typed handoff stays .to(...)"
            )
        return MidiCue(
            self.kind,
            note=self.note,
            velocity=self.velocity,
            controller=self.controller,
            value=self.value,
            channel=other.channel,
        )

    def to(self, target):
        if not isinstance(target, CueSchedule):
            raise TypeError(
                f"cannot hand off MIDI cue to {type(target).__name__}; "
                "expected a CueSchedule (use .to / >> after | ch(n))"
            )
        if self._channel is None:
            raise TypeError(
                "MIDI cue needs a channel lane before >> schedule; "
                "use (cue | ch(n)) >> cues"
            )
        ch_n = self._channel
        kind = self.kind
        if kind == "note_on":
            return target.note_on(ch_n, self.note, self.velocity)
        if kind == "note_off":
            return target.note_off(ch_n, self.note, self.velocity)
        if kind == "cc":
            return target.cc(ch_n, self.controller, self.value)
        if kind == "program_change":
            return target.program_change(ch_n, self.value)
        if kind == "pitch_bend":
            return target.pitch_bend(ch_n, self.value)
        if kind == "aftertouch":
            return target.aftertouch(ch_n, self.value)
        if kind == "poly_aftertouch":
            return target.poly_aftertouch(ch_n, self.note, self.value)
        raise TypeError(f"cannot stamp midi kind {kind!r}")

    def __repr__(self):
        parts = [f"kind={self.kind!r}"]
        if self._channel is not None:
            parts.append(f"channel={self._channel}")
        if self.note is not None:
            parts.append(f"note={self.note}")
        if self.velocity is not None:
            parts.append(f"velocity={self.velocity}")
        if self.controller is not None:
            parts.append(f"controller={self.controller}")
        if self.value is not None:
            parts.append(f"value={self.value}")
        return f"MidiCue({', '.join(parts)})"


class DmxCue(Flow):
    """Universe-free DMX channel map; tag with ``| u(n)``, then ``>>`` a schedule."""

    __slots__ = ("_channels", "_universe")

    def __init__(self, channel_values: ChannelMap, *, universe: Optional[int] = None):
        self._channels = _normalize_dmx_channels(channel_values)
        self._universe = (
            None
            if universe is None
            else _as_int(universe, "dmx universe", lo=0, hi=65535)
        )

    @property
    def channels(self) -> tuple[tuple[int, int], ...]:
        return self._channels

    @property
    def universe(self) -> Optional[int]:
        return self._universe

    def __or__(self, other):
        if not isinstance(other, DmxUniverse):
            raise TypeError(
                "DMX cues only accept dmx.u(n) / u(n) lane tags; "
                "typed handoff stays .to(...)"
            )
        return DmxCue(self._channels, universe=other.universe)

    def to(self, target):
        if not isinstance(target, CueSchedule):
            raise TypeError(
                f"cannot hand off DMX cue to {type(target).__name__}; "
                "expected a CueSchedule (use .to / >> after | u(n))"
            )
        if self._universe is None:
            raise TypeError(
                "DMX cue needs a universe lane before >> schedule; "
                "use (cue | u(n)) >> cues"
            )
        return target.dmx(self._universe, self._channels)

    def __repr__(self):
        parts = [f"channels={self._channels}"]
        if self._universe is not None:
            parts.append(f"universe={self._universe}")
        return f"DmxCue({', '.join(parts)})"


def note(pitch: int, velocity: int = 100) -> MidiCue:
    """Build an untagged ``note_on`` cue (tag with ``| ch(n)``)."""
    return MidiCue(
        "note_on",
        note=_as_int(pitch, "midi note", lo=0, hi=127),
        velocity=_as_int(velocity, "midi velocity", lo=0, hi=127),
    )


def note_off(pitch: int, velocity: int = 0) -> MidiCue:
    """Build an untagged ``note_off`` cue (tag with ``| ch(n)``)."""
    return MidiCue(
        "note_off",
        note=_as_int(pitch, "midi note", lo=0, hi=127),
        velocity=_as_int(velocity, "midi velocity", lo=0, hi=127),
    )


def cc(controller: int, value: int) -> MidiCue:
    """Build an untagged control-change cue (tag with ``| ch(n)``)."""
    return MidiCue(
        "cc",
        controller=_as_int(controller, "midi controller", lo=0, hi=127),
        value=_as_int(value, "midi cc value", lo=0, hi=127),
    )


def program_change(program: int) -> MidiCue:
    """Build an untagged program-change cue (tag with ``| ch(n)``)."""
    return MidiCue(
        "program_change",
        value=_as_int(program, "midi program", lo=0, hi=127),
    )


def pitch_bend(value: int) -> MidiCue:
    """Build an untagged pitch-bend cue; absolute ``0–16383`` (center ``8192``)."""
    return MidiCue(
        "pitch_bend",
        value=_as_int(value, "midi pitch bend", lo=0, hi=16383),
    )


def aftertouch(value: int) -> MidiCue:
    """Build an untagged channel-aftertouch cue (tag with ``| ch(n)``)."""
    return MidiCue(
        "aftertouch",
        value=_as_int(value, "midi aftertouch", lo=0, hi=127),
    )


def poly_aftertouch(pitch: int, value: int) -> MidiCue:
    """Build an untagged poly-aftertouch cue (tag with ``| ch(n)``)."""
    return MidiCue(
        "poly_aftertouch",
        note=_as_int(pitch, "midi note", lo=0, hi=127),
        value=_as_int(value, "midi poly aftertouch", lo=0, hi=127),
    )


def dmx_cue(channel_values: ChannelMap) -> DmxCue:
    """Build an untagged DMX channel map (tag with ``| u(n)``)."""
    return DmxCue(channel_values)


class _MidiNamespace:
    """Draft spelling: ``midi.note(60) | midi.ch(2)``."""

    ch = staticmethod(ch)
    note = staticmethod(note)
    note_off = staticmethod(note_off)
    cc = staticmethod(cc)
    program_change = staticmethod(program_change)
    pitch_bend = staticmethod(pitch_bend)
    aftertouch = staticmethod(aftertouch)
    channel_pressure = staticmethod(aftertouch)
    poly_aftertouch = staticmethod(poly_aftertouch)
    polyphonic_aftertouch = staticmethod(poly_aftertouch)


class _DmxNamespace:
    """Draft spelling: ``dmx.cue({1: 255}) | dmx.u(1)``."""

    u = staticmethod(u)
    cue = staticmethod(dmx_cue)


midi = _MidiNamespace()
dmx = _DmxNamespace()


class CueEvent:
    """One stamped cue on the logical timeline.

    MIDI kinds use ``channel`` (0–15). Sysex uses ``data`` (payload bytes
    without ``F0``/``F7``). DMX uses ``universe`` and sorted ``channels``
    ``(address, value)`` pairs.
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
        "data",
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
        data: Optional[bytes] = None,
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
        self.data = data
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
            self.data,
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
        elif self.kind == "program_change":
            parts.extend([f"channel={self.channel}", f"program={self.value}"])
        elif self.kind == "pitch_bend":
            parts.extend([f"channel={self.channel}", f"value={self.value}"])
        elif self.kind == "aftertouch":
            parts.extend([f"channel={self.channel}", f"value={self.value}"])
        elif self.kind == "poly_aftertouch":
            parts.extend(
                [
                    f"channel={self.channel}",
                    f"note={self.note}",
                    f"value={self.value}",
                ]
            )
        elif self.kind == "sysex":
            parts.append(f"data={self.data!r}")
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

    def program_change(self, channel: int, program: int) -> None:
        return None

    def pitch_bend(self, channel: int, value: int) -> None:
        return None

    def aftertouch(self, channel: int, value: int) -> None:
        return None

    def poly_aftertouch(self, channel: int, note: int, value: int) -> None:
        return None

    def sysex(self, data: bytes) -> None:
        return None

    def dmx(self, universe: int, channels: Sequence[tuple[int, int]]) -> None:
        return None


class StubBackend(CueBackend):
    """Dry-run live sink with MIDI note tracking and DMX universe frames.

    Like a fixture box: every dispatch is appended to ``sent``, active notes
    are tracked, and DMX updates merge into per-universe 512-slot frames
    (channel 1 → index 0) the way a real DMX buffer holds levels between
    partial updates. Last program / pitch-bend / aftertouch (channel pressure)
    per channel, last poly aftertouch per ``(channel, note)``, and last
    sysex payload, are remembered for inspection (bend uses MIDI 0–16383;
    center is 8192; aftertouch / poly aftertouch are 0–127; sysex is raw
    payload bytes without ``F0``/``F7``).
    """

    def __init__(self):
        self.sent: list[tuple] = []
        self._notes_on: set[tuple[int, int]] = set()
        self._universes: dict[int, bytearray] = {}
        self._programs: dict[int, int] = {}
        self._bends: dict[int, int] = {}
        self._aftertouch: dict[int, int] = {}
        self._poly_aftertouch: dict[tuple[int, int], int] = {}
        self._sysex: Optional[bytes] = None

    def note_on(self, channel: int, note: int, velocity: int) -> None:
        self.sent.append(("note_on", channel, note, velocity))
        key = (channel, note)
        if velocity > 0:
            self._notes_on.add(key)
        else:
            # MIDI note_on with velocity 0 is note off.
            self._notes_on.discard(key)

    def note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        self.sent.append(("note_off", channel, note, velocity))
        self._notes_on.discard((channel, note))

    def cc(self, channel: int, controller: int, value: int) -> None:
        self.sent.append(("cc", channel, controller, value))
        if controller == 123:
            # All Notes Off for this channel.
            self._notes_on = {k for k in self._notes_on if k[0] != channel}

    def program_change(self, channel: int, program: int) -> None:
        self.sent.append(("program_change", channel, program))
        self._programs[channel] = program

    def pitch_bend(self, channel: int, value: int) -> None:
        self.sent.append(("pitch_bend", channel, value))
        self._bends[channel] = value

    def aftertouch(self, channel: int, value: int) -> None:
        self.sent.append(("aftertouch", channel, value))
        self._aftertouch[channel] = value

    def poly_aftertouch(self, channel: int, note: int, value: int) -> None:
        self.sent.append(("poly_aftertouch", channel, note, value))
        self._poly_aftertouch[(channel, note)] = value

    def sysex(self, data: bytes) -> None:
        payload = bytes(data)
        self.sent.append(("sysex", payload))
        self._sysex = payload

    def dmx(self, universe: int, channels: Sequence[tuple[int, int]]) -> None:
        pairs = tuple(channels)
        self.sent.append(("dmx", universe, pairs))
        frame = self._universes.setdefault(universe, bytearray(_DMX_CHANNELS))
        for ch, val in pairs:
            frame[ch - 1] = val

    def active_notes(self) -> frozenset[tuple[int, int]]:
        """``(channel, note)`` pairs still held after note_on (vel > 0)."""
        return frozenset(self._notes_on)

    def last_program(self, channel: int) -> Optional[int]:
        """Most recent program for ``channel``, or ``None`` if never set."""
        return self._programs.get(channel)

    def last_bend(self, channel: int) -> Optional[int]:
        """Most recent pitch bend (0–16383) for ``channel``, or ``None``."""
        return self._bends.get(channel)

    def last_aftertouch(self, channel: int) -> Optional[int]:
        """Most recent channel aftertouch / pressure (0–127), or ``None``."""
        return self._aftertouch.get(channel)

    def last_poly_aftertouch(self, channel: int, note: int) -> Optional[int]:
        """Most recent poly aftertouch (0–127) for ``(channel, note)``, or ``None``."""
        return self._poly_aftertouch.get((channel, note))

    def last_sysex(self) -> Optional[bytes]:
        """Most recent sysex payload (no ``F0``/``F7``), or ``None``."""
        return self._sysex

    def frame(self, universe: int) -> bytes:
        """Current 512-byte DMX frame for ``universe`` (zeros if untouched)."""
        buf = self._universes.get(universe)
        if buf is None:
            return bytes(_DMX_CHANNELS)
        return bytes(buf)

    def level(self, universe: int, channel: int) -> int:
        """Level for DMX channel ``channel`` (1–512) in ``universe``."""
        ch = _as_int(channel, "dmx channel", lo=1, hi=_DMX_CHANNELS)
        buf = self._universes.get(universe)
        if buf is None:
            return 0
        return buf[ch - 1]

    def universes(self) -> tuple[int, ...]:
        """Universe indices that have received at least one DMX update."""
        return tuple(sorted(self._universes))

    def blackout(self, universe: Optional[int] = None) -> None:
        """Zero one universe frame, or every tracked universe when omitted."""
        if universe is None:
            targets = list(self._universes)
        else:
            targets = [universe]
            self._universes.setdefault(universe, bytearray(_DMX_CHANNELS))
        for uni in targets:
            frame = self._universes[uni]
            for i in range(_DMX_CHANNELS):
                frame[i] = 0
            self.sent.append(("blackout", uni))

    def clear(self) -> None:
        self.sent.clear()
        self._notes_on.clear()
        self._universes.clear()
        self._programs.clear()
        self._bends.clear()
        self._aftertouch.clear()
        self._poly_aftertouch.clear()
        self._sysex = None


class CompositeBackend(CueBackend):
    """Fan-out: every method is forwarded to each child backend in order.

    Use to pair ``MidoBackend`` (MIDI) with ``StubBackend`` (DMX frames) or
    any other mix of sinks.
    """

    def __init__(self, *backends: CueBackend):
        if not backends:
            raise ValueError("CompositeBackend needs at least one backend")
        for backend in backends:
            if not isinstance(backend, CueBackend):
                raise TypeError(
                    f"CompositeBackend children must be CueBackend, got {type(backend).__name__}"
                )
        self.backends = backends

    def note_on(self, channel: int, note: int, velocity: int) -> None:
        for backend in self.backends:
            backend.note_on(channel, note, velocity)

    def note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        for backend in self.backends:
            backend.note_off(channel, note, velocity)

    def cc(self, channel: int, controller: int, value: int) -> None:
        for backend in self.backends:
            backend.cc(channel, controller, value)

    def program_change(self, channel: int, program: int) -> None:
        for backend in self.backends:
            backend.program_change(channel, program)

    def pitch_bend(self, channel: int, value: int) -> None:
        for backend in self.backends:
            backend.pitch_bend(channel, value)

    def aftertouch(self, channel: int, value: int) -> None:
        for backend in self.backends:
            backend.aftertouch(channel, value)

    def poly_aftertouch(self, channel: int, note: int, value: int) -> None:
        for backend in self.backends:
            backend.poly_aftertouch(channel, note, value)

    def sysex(self, data: bytes) -> None:
        for backend in self.backends:
            backend.sysex(data)

    def dmx(self, universe: int, channels: Sequence[tuple[int, int]]) -> None:
        for backend in self.backends:
            backend.dmx(universe, channels)


def has_mido() -> bool:
    """True when the optional ``mido`` package can be imported."""
    try:
        import mido  # noqa: F401
    except ImportError:
        return False
    return True


class MidoBackend(CueBackend):
    """Optional live MIDI via ``mido``. DMX is not sent (use a DMX stub / composite).

    ``port`` may be an open mido output, or ``None`` to open ``port_name``
    (default port when omitted). Pass ``virtual=True`` to open a virtual
    output (useful on hosts without hardware). With ``record=True``, sent
    messages are appended to ``sent`` for inspection. Requires
    ``pip install mido`` (and a mido backend such as ``python-rtmidi`` for
    real ports).
    """

    def __init__(
        self,
        port=None,
        port_name: Optional[str] = None,
        *,
        virtual: bool = False,
        record: bool = False,
    ):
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
        self._notes_on: set[tuple[int, int]] = set()
        self.sent: Optional[list] = [] if record else None
        if port is not None:
            if virtual or port_name is not None:
                raise ValueError("pass either port= or port_name=/virtual=, not both")
            self.port = port
        else:
            try:
                if virtual:
                    name = port_name if port_name is not None else "torq"
                    self.port = mido.open_output(name, virtual=True)
                elif port_name is not None:
                    self.port = mido.open_output(port_name)
                else:
                    self.port = mido.open_output()
            except Exception as exc:
                raise OSError(
                    "could not open a MIDI output port. Install a mido backend "
                    "(e.g. python-rtmidi), pass an open port=, use virtual=True, "
                    "or use StubBackend for dry-run."
                ) from exc
            self._owns_port = True

    @staticmethod
    def list_outputs() -> list[str]:
        """Names of available MIDI outputs, or ``[]`` if none / backend missing."""
        try:
            import mido
        except ImportError as exc:
            raise ImportError(
                "mido is not installed. Install the optional dependency:\n"
                "  pip install mido"
            ) from exc
        try:
            return list(mido.get_output_names())
        except Exception:
            return []

    def _send(self, message) -> None:
        if self.port is None:
            raise RuntimeError("MidoBackend port is closed")
        self.port.send(message)
        if self.sent is not None:
            self.sent.append(message)

    def note_on(self, channel: int, note: int, velocity: int) -> None:
        self._send(
            self._mido.Message("note_on", channel=channel, note=note, velocity=velocity)
        )
        key = (channel, note)
        if velocity > 0:
            self._notes_on.add(key)
        else:
            self._notes_on.discard(key)

    def note_off(self, channel: int, note: int, velocity: int = 0) -> None:
        self._send(
            self._mido.Message("note_off", channel=channel, note=note, velocity=velocity)
        )
        self._notes_on.discard((channel, note))

    def cc(self, channel: int, controller: int, value: int) -> None:
        self._send(
            self._mido.Message(
                "control_change", channel=channel, control=controller, value=value
            )
        )
        if controller == 123:
            self._notes_on = {k for k in self._notes_on if k[0] != channel}

    def program_change(self, channel: int, program: int) -> None:
        self._send(
            self._mido.Message(
                "program_change", channel=channel, program=program
            )
        )

    def pitch_bend(self, channel: int, value: int) -> None:
        # CueSchedule uses MIDI absolute bend 0–16383 (center 8192);
        # mido's pitchwheel is signed −8192…8191 with center 0.
        self._send(
            self._mido.Message(
                "pitchwheel", channel=channel, pitch=value - 8192
            )
        )

    def aftertouch(self, channel: int, value: int) -> None:
        self._send(
            self._mido.Message("aftertouch", channel=channel, value=value)
        )

    def poly_aftertouch(self, channel: int, note: int, value: int) -> None:
        self._send(
            self._mido.Message(
                "polytouch", channel=channel, note=note, value=value
            )
        )

    def sysex(self, data: bytes) -> None:
        # mido expects the inner payload only (no F0/F7 framing).
        self._send(self._mido.Message("sysex", data=list(data)))

    def dmx(self, universe: int, channels: Sequence[tuple[int, int]]) -> None:
        # MIDI ports do not carry DMX; leave a no-op so mixed schedules work.
        return None

    def active_notes(self) -> frozenset[tuple[int, int]]:
        return frozenset(self._notes_on)

    def panic(self) -> None:
        """All Notes Off (CC 123) on channels 0–15, then note_off for tracked notes."""
        held = sorted(self._notes_on)
        for channel in range(16):
            self.cc(channel, 123, 0)
        for channel, note in held:
            self.note_off(channel, note, 0)

    def close(self) -> None:
        if self._owns_port and self.port is not None:
            close = getattr(self.port, "close", None)
            if close is not None:
                close()
            self.port = None
            self._owns_port = False
        self._notes_on.clear()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass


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

    def program_change(self, channel: int, program: int) -> CueEvent:
        ch = _as_int(channel, "midi channel", lo=0, hi=15)
        prog = _as_int(program, "midi program", lo=0, hi=127)
        event = CueEvent(
            self._now(),
            "program_change",
            channel=ch,
            value=prog,
            index=self._seq,
        )
        self._record(event)
        self._backend.program_change(ch, prog)
        return event

    def pitch_bend(self, channel: int, value: int) -> CueEvent:
        """Pitch bend; ``value`` is MIDI absolute 0–16383 (center ``8192``)."""
        ch = _as_int(channel, "midi channel", lo=0, hi=15)
        bend = _as_int(value, "midi pitch bend", lo=0, hi=16383)
        event = CueEvent(
            self._now(),
            "pitch_bend",
            channel=ch,
            value=bend,
            index=self._seq,
        )
        self._record(event)
        self._backend.pitch_bend(ch, bend)
        return event

    def aftertouch(self, channel: int, value: int) -> CueEvent:
        """Channel aftertouch / pressure; ``value`` is 0–127.

        Public kind name is ``aftertouch`` (MIDI channel pressure). Alias:
        :meth:`channel_pressure`. Maps to mido ``aftertouch`` on live and SMF
        paths. For per-note pressure see :meth:`poly_aftertouch`.
        """
        ch = _as_int(channel, "midi channel", lo=0, hi=15)
        pressure = _as_int(value, "midi aftertouch", lo=0, hi=127)
        event = CueEvent(
            self._now(),
            "aftertouch",
            channel=ch,
            value=pressure,
            index=self._seq,
        )
        self._record(event)
        self._backend.aftertouch(ch, pressure)
        return event

    def channel_pressure(self, channel: int, value: int) -> CueEvent:
        """Alias for :meth:`aftertouch` (MIDI channel pressure)."""
        return self.aftertouch(channel, value)

    def poly_aftertouch(self, channel: int, note: int, value: int) -> CueEvent:
        """Polyphonic (per-note) aftertouch; ``value`` is 0–127.

        Public kind name is ``poly_aftertouch``. Alias:
        :meth:`polyphonic_aftertouch`. Maps to mido ``polytouch`` on live and
        SMF paths.
        """
        ch = _as_int(channel, "midi channel", lo=0, hi=15)
        n = _as_int(note, "midi note", lo=0, hi=127)
        pressure = _as_int(value, "midi poly aftertouch", lo=0, hi=127)
        event = CueEvent(
            self._now(),
            "poly_aftertouch",
            channel=ch,
            note=n,
            value=pressure,
            index=self._seq,
        )
        self._record(event)
        self._backend.poly_aftertouch(ch, n, pressure)
        return event

    def polyphonic_aftertouch(
        self, channel: int, note: int, value: int
    ) -> CueEvent:
        """Alias for :meth:`poly_aftertouch` (per-note pressure)."""
        return self.poly_aftertouch(channel, note, value)

    def sysex(self, data) -> CueEvent:
        """System exclusive; ``data`` is payload bytes without ``F0``/``F7``.

        Accepts ``bytes`` / ``bytearray`` or a sequence of ints ``0–255``.
        Empty payloads are rejected. Kind name is ``sysex``. Maps to mido
        ``Message('sysex', data=…)`` on live and SMF paths (mido adds the
        framing bytes itself).
        """
        payload = _normalize_sysex_data(data)
        event = CueEvent(
            self._now(),
            "sysex",
            data=payload,
            index=self._seq,
        )
        self._record(event)
        self._backend.sysex(payload)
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

    def to_midi(
        self,
        *,
        ticks_per_beat: int = _DEFAULT_TICKS_PER_BEAT,
        tempo: int = _DEFAULT_TEMPO_US,
        type: int = 0,
        warn_skipped: bool = False,
        return_skipped: bool = False,
    ):
        """Build a Standard MIDI File from stamped MIDI cues (requires ``mido``).

        Maps ``note_on`` / ``note_off`` / ``cc`` / ``program_change`` /
        ``pitch_bend`` / ``aftertouch`` / ``poly_aftertouch`` / ``sysex`` to
        ``mido`` messages. Absolute tick times come from logical ``Time``
        seconds under a fixed tempo::

            ticks = round(seconds * ticks_per_beat * 1_000_000 / tempo)

        Defaults are ``ticks_per_beat=480`` and ``tempo=500_000`` µs/beat
        (120 BPM). ``type`` is ``0`` (one track) or ``1`` (tempo track +
        one MIDI track). Sysex payloads are the inner bytes only (no
        ``F0``/``F7``); mido adds framing on encode.

        **DMX is omitted** from the file (lighting is not SMF). When
        ``warn_skipped`` is true, a ``UserWarning`` reports how many DMX
        events were skipped. Pass ``return_skipped=True`` to get
        ``(MidiFile, skipped_dmx_count)`` instead of just the file.

        Raises ``ImportError`` when ``mido`` is not installed (same spirit
        as ``MidoBackend`` / ``has_mido()``).
        """
        mido = _require_mido()
        if type not in (0, 1):
            raise ValueError("SMF type must be 0 or 1")
        ticks_per_beat = _as_int(
            ticks_per_beat, "ticks_per_beat", lo=1, hi=2_147_483_647
        )
        tempo = _as_int(tempo, "tempo", lo=1, hi=16_777_215)

        midi_msgs: list[tuple[int, int, object]] = []
        skipped_dmx = 0
        for event in self.events():
            if event.kind == "dmx":
                skipped_dmx += 1
                continue
            if event.kind not in _MIDI_KINDS:
                raise ValueError(f"unsupported cue kind for SMF export: {event.kind!r}")
            abs_tick = _seconds_to_ticks(
                event.time.seconds,
                ticks_per_beat=ticks_per_beat,
                tempo=tempo,
            )
            msg = _cue_to_mido_message(mido, event)
            # Stable order at equal ticks: insertion index (events() already sorts).
            midi_msgs.append((abs_tick, event.index, msg))

        if warn_skipped and skipped_dmx:
            warnings.warn(
                f"CueSchedule.to_midi skipped {skipped_dmx} DMX event(s); "
                "SMF export is MIDI-only",
                UserWarning,
                stacklevel=2,
            )

        mid = mido.MidiFile(type=type, ticks_per_beat=ticks_per_beat)
        tempo_msg = mido.MetaMessage("set_tempo", tempo=tempo, time=0)

        def _fill_track(track, messages_with_ticks: list[tuple[int, object]], *, with_tempo: bool):
            last_tick = 0
            if with_tempo:
                track.append(tempo_msg.copy())
            for abs_tick, msg in messages_with_ticks:
                delta = abs_tick - last_tick
                if delta < 0:
                    delta = 0
                out = msg.copy()
                out.time = delta
                track.append(out)
                last_tick = abs_tick

        ordered = [(t, m) for t, _i, m in midi_msgs]
        if type == 0:
            track = mido.MidiTrack()
            mid.tracks.append(track)
            _fill_track(track, ordered, with_tempo=True)
        else:
            tempo_track = mido.MidiTrack()
            tempo_track.append(tempo_msg.copy())
            mid.tracks.append(tempo_track)
            music = mido.MidiTrack()
            mid.tracks.append(music)
            _fill_track(music, ordered, with_tempo=False)

        if return_skipped:
            return mid, skipped_dmx
        return mid

    def save_midi(
        self,
        path,
        *,
        ticks_per_beat: int = _DEFAULT_TICKS_PER_BEAT,
        tempo: int = _DEFAULT_TEMPO_US,
        type: int = 0,
        warn_skipped: bool = False,
    ):
        """Write stamped MIDI cues to an SMF at ``path`` (requires ``mido``).

        Same tick/tempo policy and DMX-skip behavior as :meth:`to_midi`.
        Returns the number of DMX events omitted from the file.
        """
        mid, skipped = self.to_midi(
            ticks_per_beat=ticks_per_beat,
            tempo=tempo,
            type=type,
            warn_skipped=warn_skipped,
            return_skipped=True,
        )
        mid.save(path)
        return skipped

    def clear(self) -> None:
        self._events.clear()
        self._seq = 0

    def __len__(self) -> int:
        return len(self._events)

    def __repr__(self):
        return f"CueSchedule(events={len(self._events)}, backend={type(self._backend).__name__})"


__all__ = [
    "CompositeBackend",
    "CueBackend",
    "CueEvent",
    "CueSchedule",
    "DmxCue",
    "DmxUniverse",
    "MidiChannel",
    "MidiCue",
    "MidoBackend",
    "StubBackend",
    "aftertouch",
    "cc",
    "ch",
    "dmx",
    "dmx_cue",
    "has_mido",
    "midi",
    "note",
    "note_off",
    "pitch_bend",
    "poly_aftertouch",
    "program_change",
    "u",
]
