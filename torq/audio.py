"""Sample-accurate UGens on Torque's logical clock.

ChucK's ``=>`` is not valid Python. Connections use shared patching ops::

    osc >> pan >> dac
    osc.to(pan)
    osc.send(pan, engine.blackhole)
    osc @ engine          # bind; same as osc.on(engine)

Audio-domain extras (type-disjoint with Dur math / shared core)::

    (osc * 0.3) >> dac    # AudioNode × number → Gain
    dac << (noise * 0.05) # AudioSink << source ≡ source >> sink

``~`` wait tokens stay on ``Dur`` / ``Wait`` (unchanged).

The native graph (``torq._audio``) owns sample rendering. Offline mono and
stereo render always work. Live PortAudio output works when a device exists;
``has_output_device()`` reports availability.
"""

from __future__ import annotations

import wave
from array import array
from fractions import Fraction
from pathlib import Path

from torq.ops import Bound, Flow, as_bind_target
from torq.types import Dur, Time

try:
    from torq import _audio
except ImportError as exc:
    raise ImportError(
        "torq._audio is not built. Install a platform wheel (pip install torqpy) "
        "when available, or compile from source:\n"
        "  TORQ_NATIVE=1 pip install 'torqpy[native]'\n"
        "Needs a C++17 compiler, Python headers, and PortAudio.\n"
        "From a git checkout you can also run: bash torq/native/build_audio.sh"
    ) from exc


def _as_float(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
        raise TypeError(f"cannot set {what} to {type(value).__name__}")
    return float(value)


def _as_gain_factor(value) -> float:
    """Number → float gain; reject bools and non-numerics (Dur keeps its own ``*``)."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
        raise TypeError(
            f"cannot scale AudioNode by {type(value).__name__}; expected a number"
        )
    return float(value)


class UGen(Flow):
    """One node in an ``AudioEngine`` graph (audio-domain ``AudioNode``).

    Inherits shared ``>>`` / ``.to`` / ``.send`` / ``@`` / ``.on`` from
    :class:`torq.ops.Flow`. ``.to`` / ``>>`` connect inside this engine;
    ``.send`` fans out to several UGens; ``@`` / ``.on`` bind a clock or
    this engine (binding a *different* ``AudioEngine`` raises ``TypeError``).

    Audio sugar: ``node * gain`` inserts a :class:`Gain` (not fan-out).
    Reverse patch ``<<`` is only on :class:`AudioSink` (``dac`` / ``blackhole``).
    """

    __slots__ = ("engine", "id")

    def __init__(self, engine: "AudioEngine", node_id: int):
        self.engine = engine
        self.id = node_id

    def to(self, other: "UGen") -> "UGen":
        if not isinstance(other, UGen):
            return NotImplemented
        if other.engine is not self.engine:
            raise TypeError("cannot connect ugens from different engines")
        self.engine.connect(self, other)
        return other

    def on(self, clock_or_engine):
        target = as_bind_target(clock_or_engine)
        if getattr(target, "__torq_engine__", False) and target is not self.engine:
            raise TypeError("cannot bind ugen to a different audio engine")
        return Bound(self, target)

    def __mul__(self, other):
        """``node * g`` → insert ``Gain(g)`` and return it (AudioNode gain only)."""
        try:
            factor = _as_gain_factor(other)
        except TypeError:
            return NotImplemented
        gain = Gain(self.engine, factor)
        self.to(gain)
        return gain

    def __repr__(self):
        return f"{type(self).__name__}(id={self.id})"


# Draft / docs name for the audio left operand of ``*``.
AudioNode = UGen


class AudioSink(UGen):
    """Terminal graph sink (``dac`` / ``blackhole``).

    ``sink << source`` is the reverse of ``source >> sink`` (same connect;
    returns the sink). Prefer one patch direction per expression.
    """

    __slots__ = ()

    def __lshift__(self, other: "UGen") -> "AudioSink":
        if not isinstance(other, UGen):
            return NotImplemented
        result = other.to(self)
        if result is NotImplemented:
            return NotImplemented
        return self


class _Osc(UGen):
    @property
    def freq(self) -> float:
        return self.engine._raw.get_freq(self.id)

    @freq.setter
    def freq(self, value):
        self.engine._raw.set_freq(self.id, _as_float(value, "freq"))


class SinOsc(_Osc):
    def __init__(self, engine: "AudioEngine", freq: float = 440.0):
        super().__init__(engine, engine._raw.sinosc(_as_float(freq, "freq")))


class TriOsc(_Osc):
    def __init__(self, engine: "AudioEngine", freq: float = 440.0):
        super().__init__(engine, engine._raw.triosc(_as_float(freq, "freq")))


class SawOsc(_Osc):
    def __init__(self, engine: "AudioEngine", freq: float = 440.0):
        super().__init__(engine, engine._raw.sawosc(_as_float(freq, "freq")))


class SqrOsc(_Osc):
    def __init__(self, engine: "AudioEngine", freq: float = 440.0, width: float = 0.5):
        super().__init__(engine, engine._raw.sqrosc(_as_float(freq, "freq")))
        self.width = width

    @property
    def width(self) -> float:
        return self.engine._raw.get_width(self.id)

    @width.setter
    def width(self, value):
        self.engine._raw.set_width(self.id, _as_float(value, "width"))


class Noise(UGen):
    def __init__(self, engine: "AudioEngine"):
        super().__init__(engine, engine._raw.noise())


class Gain(UGen):
    def __init__(self, engine: "AudioEngine", gain: float = 1.0):
        super().__init__(engine, engine._raw.gain(_as_float(gain, "gain")))

    @property
    def gain(self) -> float:
        return self.engine._raw.get_gain(self.id)

    @gain.setter
    def gain(self, value):
        self.engine._raw.set_gain(self.id, _as_float(value, "gain"))


class ADSR(UGen):
    def __init__(
        self,
        engine: "AudioEngine",
        attack: float = 0.01,
        decay: float = 0.1,
        sustain: float = 0.5,
        release: float = 0.2,
    ):
        node_id = engine._raw.adsr(
            _as_float(attack, "attack"),
            _as_float(decay, "decay"),
            _as_float(sustain, "sustain"),
            _as_float(release, "release"),
        )
        super().__init__(engine, node_id)

    def keyOn(self) -> None:
        self.engine._raw.key_on(self.id)

    def keyOff(self) -> None:
        self.engine._raw.key_off(self.id)

    def key_on(self) -> None:
        self.keyOn()

    def key_off(self) -> None:
        self.keyOff()

    @property
    def value(self) -> float:
        return self.engine._raw.env_level(self.id)

    def set(self, attack, decay, sustain, release) -> None:
        self.engine._raw.set_adsr(
            self.id,
            _as_float(attack, "attack"),
            _as_float(decay, "decay"),
            _as_float(sustain, "sustain"),
            _as_float(release, "release"),
        )

    def get(self):
        return self.engine._raw.get_adsr(self.id)


class _Filter(UGen):
    @property
    def freq(self) -> float:
        return self.engine._raw.get_freq(self.id)

    @freq.setter
    def freq(self, value):
        self.engine._raw.set_freq(self.id, _as_float(value, "freq"))


class LPF(_Filter):
    def __init__(self, engine: "AudioEngine", freq: float = 1000.0):
        super().__init__(engine, engine._raw.lpf(_as_float(freq, "freq")))


class HPF(_Filter):
    def __init__(self, engine: "AudioEngine", freq: float = 1000.0):
        super().__init__(engine, engine._raw.hpf(_as_float(freq, "freq")))


class Delay(UGen):
    def __init__(
        self,
        engine: "AudioEngine",
        max_delay: float = 1.0,
        delay: float = 0.25,
        mix: float = 0.3,
        feedback: float = 0.0,
    ):
        node_id = engine._raw.delay(
            _as_float(max_delay, "max_delay"),
            _as_float(delay, "delay"),
            _as_float(mix, "mix"),
            _as_float(feedback, "feedback"),
        )
        super().__init__(engine, node_id)

    @property
    def delay(self) -> float:
        return self.engine._raw.get_delay(self.id)

    @delay.setter
    def delay(self, value):
        self.engine._raw.set_delay(self.id, _as_float(value, "delay"))

    @property
    def mix(self) -> float:
        return self.engine._raw.get_mix(self.id)

    @mix.setter
    def mix(self, value):
        self.engine._raw.set_mix(self.id, _as_float(value, "mix"))

    @property
    def feedback(self) -> float:
        return self.engine._raw.get_feedback(self.id)

    @feedback.setter
    def feedback(self, value):
        self.engine._raw.set_feedback(self.id, _as_float(value, "feedback"))


class Pan(UGen):
    """Constant-power pan. ``pan`` in [-1, 1] (left .. right)."""

    def __init__(self, engine: "AudioEngine", pan: float = 0.0):
        super().__init__(engine, engine._raw.pan(_as_float(pan, "pan")))

    @property
    def pan(self) -> float:
        return self.engine._raw.get_pan(self.id)

    @pan.setter
    def pan(self, value):
        self.engine._raw.set_pan(self.id, _as_float(value, "pan"))


class _StkInstrument(UGen):
    """STK instrument wrapped as a Torque source UGen (Torque owns the clock)."""

    @property
    def freq(self) -> float:
        return self.engine._raw.get_freq(self.id)

    @freq.setter
    def freq(self, value):
        self.engine._raw.set_freq(self.id, _as_float(value, "freq"))

    def noteOn(self, amplitude: float = 0.5) -> None:
        self.engine._raw.note_on(self.id, _as_float(amplitude, "amplitude"))

    def noteOff(self, amplitude: float = 0.5) -> None:
        self.engine._raw.note_off(self.id, _as_float(amplitude, "amplitude"))

    def note_on(self, amplitude: float = 0.5) -> None:
        self.noteOn(amplitude)

    def note_off(self, amplitude: float = 0.5) -> None:
        self.noteOff(amplitude)

    def controlChange(self, number: int, value) -> None:
        """STK ``controlChange``; ``value`` is in ``[0, 128]`` (STK-normalized)."""
        if isinstance(number, bool) or not isinstance(number, int):
            raise TypeError("controlChange number must be an int")
        self.engine._raw.control_change(
            self.id, number, _as_float(value, "controlChange value")
        )

    def control_change(self, number: int, value) -> None:
        self.controlChange(number, value)


class Clarinet(_StkInstrument):
    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.clarinet(_as_float(freq, "freq")))


class BlowBotl(_StkInstrument):
    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.blowbotl(_as_float(freq, "freq")))


class Plucked(_StkInstrument):
    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.plucked(_as_float(freq, "freq")))


class Brass(_StkInstrument):
    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.brass(_as_float(freq, "freq")))


class Saxofony(_StkInstrument):
    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.saxofony(_as_float(freq, "freq")))


class Rhodey(_StkInstrument):
    """STK Fender Rhodes-like electric piano (FM)."""

    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.rhodey(_as_float(freq, "freq")))


class BeeThree(_StkInstrument):
    """STK Hammond-oid organ (FM)."""

    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.beethree(_as_float(freq, "freq")))


class ModalBar(_StkInstrument):
    """STK resonant bar (marimba / vibraphone / etc. via controlChange preset)."""

    def __init__(self, engine: "AudioEngine", freq: float = 220.0):
        super().__init__(engine, engine._raw.modalbar(_as_float(freq, "freq")))


class NRev(UGen):
    """STK NRev reverberator (mono in → stereo wet). ``t60`` is decay time in seconds."""

    def __init__(self, engine: "AudioEngine", t60: float = 1.0, mix: float = 0.5):
        super().__init__(
            engine,
            engine._raw.nrev(_as_float(t60, "t60"), _as_float(mix, "mix")),
        )

    @property
    def t60(self) -> float:
        return self.engine._raw.get_t60(self.id)

    @t60.setter
    def t60(self, value):
        self.engine._raw.set_t60(self.id, _as_float(value, "t60"))

    @property
    def mix(self) -> float:
        return self.engine._raw.get_mix(self.id)

    @mix.setter
    def mix(self, value):
        self.engine._raw.set_mix(self.id, _as_float(value, "mix"))


class JCRev(UGen):
    """STK JCRev reverberator (mono in → stereo wet). ``t60`` is decay time in seconds."""

    def __init__(self, engine: "AudioEngine", t60: float = 1.0, mix: float = 0.5):
        super().__init__(
            engine,
            engine._raw.jcrev(_as_float(t60, "t60"), _as_float(mix, "mix")),
        )

    @property
    def t60(self) -> float:
        return self.engine._raw.get_t60(self.id)

    @t60.setter
    def t60(self, value):
        self.engine._raw.set_t60(self.id, _as_float(value, "t60"))

    @property
    def mix(self) -> float:
        return self.engine._raw.get_mix(self.id)

    @mix.setter
    def mix(self, value):
        self.engine._raw.set_mix(self.id, _as_float(value, "mix"))


class PRCRev(UGen):
    """STK PRCRev reverberator (mono in → stereo wet). ``t60`` is decay time in seconds."""

    def __init__(self, engine: "AudioEngine", t60: float = 1.0, mix: float = 0.5):
        super().__init__(
            engine,
            engine._raw.prcrev(_as_float(t60, "t60"), _as_float(mix, "mix")),
        )

    @property
    def t60(self) -> float:
        return self.engine._raw.get_t60(self.id)

    @t60.setter
    def t60(self, value):
        self.engine._raw.set_t60(self.id, _as_float(value, "t60"))

    @property
    def mix(self) -> float:
        return self.engine._raw.get_mix(self.id)

    @mix.setter
    def mix(self, value):
        self.engine._raw.set_mix(self.id, _as_float(value, "mix"))


class Chorus(UGen):
    """STK chorus (mono in → stereo wet). ``base_delay`` is in samples."""

    def __init__(
        self,
        engine: "AudioEngine",
        base_delay: float = 6000.0,
        depth: float = 0.2,
        frequency: float = 1.5,
        mix: float = 0.5,
    ):
        super().__init__(
            engine,
            engine._raw.chorus(
                _as_float(base_delay, "base_delay"),
                _as_float(depth, "depth"),
                _as_float(frequency, "frequency"),
                _as_float(mix, "mix"),
            ),
        )

    @property
    def depth(self) -> float:
        return self.engine._raw.get_mod_depth(self.id)

    @depth.setter
    def depth(self, value):
        self.engine._raw.set_mod_depth(self.id, _as_float(value, "depth"))

    @property
    def frequency(self) -> float:
        return self.engine._raw.get_mod_frequency(self.id)

    @frequency.setter
    def frequency(self, value):
        self.engine._raw.set_mod_frequency(self.id, _as_float(value, "frequency"))

    @property
    def mix(self) -> float:
        return self.engine._raw.get_mix(self.id)

    @mix.setter
    def mix(self, value):
        self.engine._raw.set_mix(self.id, _as_float(value, "mix"))


def _reshape_render(raw: bytes, n_samples: int, channels: int):
    try:
        import numpy as np
    except ImportError:
        mv = memoryview(raw).cast("f")
        if channels == 1:
            return mv
        return mv  # interleaved; caller can interpret
    arr = np.frombuffer(raw, dtype=np.float32).copy()
    if channels == 1:
        return arr
    return arr.reshape(n_samples, 2)


class AudioEngine:
    """Offline (and optional live) mono/stereo graph at a fixed sample rate."""

    # Valid right-hand side for shared ``@`` / ``.on(...)`` binding.
    __torq_engine__ = True
    __torq_bind_target__ = True

    def __init__(self, sample_rate: int = 48000, channels: int = 1):
        if channels not in (1, 2):
            raise ValueError("channels must be 1 or 2")
        self._raw = _audio.Engine(sample_rate, channels)
        self.dac = AudioSink(self, self._raw.dac_id())
        self.blackhole = AudioSink(self, self._raw.blackhole_id())

    @property
    def sample_rate(self) -> int:
        return self._raw.sample_rate()

    @property
    def channels(self) -> int:
        return self._raw.channels()

    @property
    def now_samples(self) -> int:
        return self._raw.now_samples()

    def SinOsc(self, freq: float = 440.0) -> SinOsc:
        return SinOsc(self, freq)

    def TriOsc(self, freq: float = 440.0) -> TriOsc:
        return TriOsc(self, freq)

    def SawOsc(self, freq: float = 440.0) -> SawOsc:
        return SawOsc(self, freq)

    def SqrOsc(self, freq: float = 440.0, width: float = 0.5) -> SqrOsc:
        return SqrOsc(self, freq, width)

    def Noise(self) -> Noise:
        return Noise(self)

    def Gain(self, gain: float = 1.0) -> Gain:
        return Gain(self, gain)

    def ADSR(
        self,
        attack: float = 0.01,
        decay: float = 0.1,
        sustain: float = 0.5,
        release: float = 0.2,
    ) -> ADSR:
        return ADSR(self, attack, decay, sustain, release)

    def LPF(self, freq: float = 1000.0) -> LPF:
        return LPF(self, freq)

    def HPF(self, freq: float = 1000.0) -> HPF:
        return HPF(self, freq)

    def Delay(
        self,
        max_delay: float = 1.0,
        delay: float = 0.25,
        mix: float = 0.3,
        feedback: float = 0.0,
    ) -> Delay:
        return Delay(self, max_delay, delay, mix, feedback)

    def Pan(self, pan: float = 0.0) -> Pan:
        return Pan(self, pan)

    def Clarinet(self, freq: float = 220.0) -> Clarinet:
        return Clarinet(self, freq)

    def BlowBotl(self, freq: float = 220.0) -> BlowBotl:
        return BlowBotl(self, freq)

    def Plucked(self, freq: float = 220.0) -> Plucked:
        return Plucked(self, freq)

    def Brass(self, freq: float = 220.0) -> Brass:
        return Brass(self, freq)

    def Saxofony(self, freq: float = 220.0) -> Saxofony:
        return Saxofony(self, freq)

    def Rhodey(self, freq: float = 220.0) -> Rhodey:
        return Rhodey(self, freq)

    def BeeThree(self, freq: float = 220.0) -> BeeThree:
        return BeeThree(self, freq)

    def ModalBar(self, freq: float = 220.0) -> ModalBar:
        return ModalBar(self, freq)

    def NRev(self, t60: float = 1.0, mix: float = 0.5) -> NRev:
        return NRev(self, t60, mix)

    def JCRev(self, t60: float = 1.0, mix: float = 0.5) -> JCRev:
        return JCRev(self, t60, mix)

    def PRCRev(self, t60: float = 1.0, mix: float = 0.5) -> PRCRev:
        return PRCRev(self, t60, mix)

    def Chorus(
        self,
        base_delay: float = 6000.0,
        depth: float = 0.2,
        frequency: float = 1.5,
        mix: float = 0.5,
    ) -> Chorus:
        return Chorus(self, base_delay, depth, frequency, mix)

    def connect(self, src: UGen, dst: UGen) -> None:
        if src.engine is not self or dst.engine is not self:
            raise TypeError("cannot connect ugens from different engines")
        self._raw.connect(src.id, dst.id)

    def render(self, n_samples: int):
        """Render ``n_samples``. Mono → shape ``(N,)``; stereo → ``(N, 2)``."""
        if not isinstance(n_samples, int) or isinstance(n_samples, bool) or n_samples < 0:
            raise TypeError("cannot render a non-integer sample count")
        raw = self._raw.render(n_samples)
        return _reshape_render(raw, n_samples, self.channels)

    def render_dur(self, dur: Dur):
        if not isinstance(dur, Dur):
            raise TypeError("cannot render a non-dur")
        if dur.seconds < 0:
            raise TypeError("cannot render a negative duration")
        count = dur.seconds * self.sample_rate
        if count.denominator != 1:
            raise TypeError("cannot render a duration that is not an integer number of samples")
        return self.render(count.numerator)

    def render_while(self, clock, until: Time):
        """Interleave shred wakes with offline sample rendering up to ``until``."""
        return self._drive_while(clock, until, play=False)

    def play_while(self, clock, until: Time):
        """Like ``render_while``, but stream blocks to PortAudio.

        Musical time still advances only by shred yields / ``until``. Waiting
        on the sound card is a device I/O wait, not a musical sleep.
        """
        self._drive_while(clock, until, play=True)

    def _drive_while(self, clock, until: Time, play: bool):
        if not isinstance(until, Time):
            raise TypeError("cannot render until a non-time")
        if clock.sample_rate != self.sample_rate:
            raise TypeError("clock and audio engine sample rates must match")
        if until < clock.now:
            raise TypeError("cannot render until a time before now")

        chunks = []
        if play:
            self.start()
        try:
            while clock.now < until:
                wake = clock.next_wake
                target = until if wake is None or wake > until else wake
                n = self._samples_between(clock.now, target)
                if n > 0:
                    if play:
                        self._raw.play(n)
                    else:
                        chunks.append(self.render(n))
                clock.run(until=target)
                expected = self._time_samples(clock.now)
                if self.now_samples != expected:
                    raise RuntimeError("audio engine and clock sample positions drifted")
                if wake is None:
                    break
        finally:
            if play:
                self.stop()

        if play:
            return None
        if not chunks:
            return self.render(0)
        try:
            import numpy as np
            return np.concatenate(chunks, axis=0)
        except ImportError:
            total = b"".join(c.tobytes() if hasattr(c, "tobytes") else bytes(c) for c in chunks)
            return memoryview(total).cast("f")

    def has_output_device(self) -> bool:
        return bool(self._raw.has_output_device())

    def start(self) -> None:
        """Open/start the PortAudio output stream."""
        self._raw.start()

    def stop(self) -> None:
        """Stop/close the PortAudio output stream."""
        self._raw.stop()

    def play(self, n_samples: int) -> None:
        """Render ``n_samples`` and write them to the live device (blocking)."""
        if not isinstance(n_samples, int) or isinstance(n_samples, bool) or n_samples < 0:
            raise TypeError("cannot play a non-integer sample count")
        self._raw.play(n_samples)

    def play_buf(self, samples, *, channels: int | None = None) -> None:
        """Play already-rendered float samples on this engine's PortAudio stream.

        ``samples`` is mono ``(N,)`` or stereo ``(N, 2)`` (or interleaved float32
        bytes). Channel count must match this engine when ``channels`` is omitted
        and the layout is unambiguous. Raises ``RuntimeError`` with a clear
        message when no output device is available.
        """
        try:
            raw_f32, n_frames, n_channels = _float_samples_as_f32_bytes(samples, channels)
        except (TypeError, ValueError, BufferError) as exc:
            raise TypeError(
                f"play_buf could not prepare samples ({type(exc).__name__}: {exc}); "
                "expected mono (N,) or stereo (N, 2) float samples"
            ) from exc
        if n_channels != self.channels:
            raise ValueError(
                f"play_buf samples have {n_channels} channel(s) but engine has "
                f"{self.channels}"
            )
        if n_frames == 0:
            return
        try:
            self._raw.play_buffer(raw_f32)
        except RuntimeError as exc:
            _reraise_live_audio_unavailable(exc)

    def _time_samples(self, instant: Time) -> int:
        count = instant.seconds * self.sample_rate
        if count.denominator != 1:
            raise TypeError("time is not an integer number of samples at this rate")
        return int(count.numerator)

    def _samples_between(self, start: Time, end: Time) -> int:
        return self._time_samples(end) - self._time_samples(start)


def _float_samples_as_f32_bytes(samples, channels: int | None = None) -> tuple[bytes, int, int]:
    """Normalize mono ``(N,)`` / stereo ``(N, 2)`` floats to interleaved float32 bytes.

    Returns ``(raw_f32, n_frames, n_channels)``. Uses numpy when installed; otherwise
    stdlib ``array`` / ``memoryview`` (no required numpy dependency).
    """
    # Bytes / memoryview / array('f') are float32 buffers — never feed them to
    # np.asarray(..., dtype=float32), which mis-parses byte strings.
    if isinstance(samples, (bytes, bytearray, memoryview, array)):
        return _float_samples_as_f32_bytes_stdlib(samples, channels)

    try:
        import numpy as np
    except ImportError:
        return _float_samples_as_f32_bytes_stdlib(samples, channels)

    data = np.asarray(samples, dtype=np.float32)
    if data.ndim == 1:
        n_channels = 1 if channels is None else int(channels)
        if n_channels not in (1, 2):
            raise ValueError("channels must be 1 or 2")
        if n_channels == 2:
            if data.size % 2 != 0:
                raise ValueError("interleaved stereo samples length must be even")
            flat = data
            n_frames = data.size // 2
        else:
            flat = data
            n_frames = data.size
    elif data.ndim == 2 and data.shape[1] == 2:
        n_channels = 2
        flat = data.reshape(-1)
        n_frames = int(data.shape[0])
    else:
        raise ValueError("samples must be shape (N,) or (N, 2)")
    if channels is not None and int(channels) != n_channels:
        raise ValueError(
            f"channels={channels} does not match sample layout ({n_channels} channels)"
        )
    return flat.astype("<f4", copy=False).tobytes(), n_frames, n_channels

def _as_float32_memoryview(samples) -> memoryview:
    """Best-effort float32 view over bytes / memoryview / array('f') / numeric sequence."""
    if isinstance(samples, memoryview):
        mv = samples
        if mv.format == "f" and mv.itemsize == 4:
            if mv.ndim == 1:
                return mv
            return memoryview(mv.tobytes()).cast("f")
        if mv.itemsize == 1 or mv.format in ("B", "b", "c"):
            return mv.cast("f")
        return memoryview(mv.tobytes()).cast("f")

    if isinstance(samples, (bytes, bytearray)):
        if len(samples) % 4 != 0:
            raise ValueError("float32 sample buffer length must be a multiple of 4")
        return memoryview(samples).cast("f")

    if isinstance(samples, array) and samples.typecode == "f":
        mv = memoryview(samples)
        # array('f') views are already format "f"; re-casting f→f raises TypeError.
        return mv if mv.format == "f" else mv.cast("f")

    # Nested stereo sequence: [(L, R), ...] or [[L, R], ...]
    if isinstance(samples, (list, tuple)) and samples and isinstance(samples[0], (list, tuple)):
        flat = array("f")
        for frame in samples:
            if len(frame) != 2:
                raise ValueError("samples must be shape (N,) or (N, 2)")
            flat.append(float(frame[0]))
            flat.append(float(frame[1]))
        return memoryview(flat)

    try:
        flat = array("f", (float(s) for s in samples))
    except TypeError as exc:
        raise TypeError(
            "samples must be mono floats, stereo pairs, or a float32 buffer"
        ) from exc
    return memoryview(flat)


def _float_samples_as_f32_bytes_stdlib(
    samples, channels: int | None = None
) -> tuple[bytes, int, int]:
    stereo_seq = (
        isinstance(samples, (list, tuple))
        and samples
        and isinstance(samples[0], (list, tuple))
    )
    mv = _as_float32_memoryview(samples)
    n = len(mv)
    if stereo_seq:
        n_channels = 2
        n_frames = n // 2
    elif channels is None:
        n_channels = 1
        n_frames = n
    else:
        n_channels = int(channels)
        if n_channels not in (1, 2):
            raise ValueError("channels must be 1 or 2")
        if n_channels == 2:
            if n % 2 != 0:
                raise ValueError("interleaved stereo samples length must be even")
            n_frames = n // 2
        else:
            n_frames = n
    return mv.tobytes(), n_frames, n_channels


def _pcm16_frames_from_f32(raw_f32: bytes) -> bytes:
    mv = memoryview(raw_f32).cast("f")
    pcm = array(
        "h",
        (max(-32767, min(32767, int(s * 32767.0))) for s in mv),
    )
    return pcm.tobytes()


def write_wav(
    path, samples, sample_rate: int = 48000, *, channels: int | None = None
) -> Path:
    """Write mono ``(N,)`` or stereo ``(N, 2)`` float samples to 16-bit PCM WAV.

    Works with the stdlib only (``wave`` + ``array``/``memoryview``) when numpy is
    absent. numpy remains optional for callers that already use it.
    """
    path = Path(path)
    try:
        raw_f32, _n_frames, n_channels = _float_samples_as_f32_bytes(samples, channels)
        frames = _pcm16_frames_from_f32(raw_f32)
    except (TypeError, ValueError, BufferError) as exc:
        raise TypeError(
            f"write_wav could not encode samples ({type(exc).__name__}: {exc}); "
            "expected mono (N,) or stereo (N, 2) float samples"
        ) from exc
    try:
        with wave.open(str(path), "wb") as wf:
            wf.setnchannels(n_channels)
            wf.setsampwidth(2)
            wf.setframerate(int(sample_rate))
            wf.writeframes(frames)
    except OSError as exc:
        raise OSError(f"write_wav could not write {path}: {exc}") from exc
    return path


def _reraise_live_audio_unavailable(exc: BaseException) -> None:
    """Normalize PortAudio open/init failures into one clear RuntimeError."""
    detail = str(exc).strip() or type(exc).__name__
    raise RuntimeError(
        "no PortAudio output device (live audio unavailable on this host); "
        f"detail: {detail}"
    ) from exc


def play_buf(
    samples,
    sample_rate: int = 48000,
    *,
    channels: int | None = None,
) -> None:
    """Play mono/stereo float samples through PortAudio (blocking).

    Raises ``RuntimeError`` when no default output device is available (typical on
    headless CI). numpy is not required.
    """
    try:
        raw_f32, n_frames, n_channels = _float_samples_as_f32_bytes(samples, channels)
    except (TypeError, ValueError, BufferError) as exc:
        raise TypeError(
            f"play_buf could not prepare samples ({type(exc).__name__}: {exc}); "
            "expected mono (N,) or stereo (N, 2) float samples"
        ) from exc
    eng = AudioEngine(int(sample_rate), n_channels)
    try:
        eng.play_buf(raw_f32, channels=n_channels)
    finally:
        eng.stop()


def has_output_device() -> bool:
    """True when PortAudio reports a default output device."""
    eng = AudioEngine(48000, 1)
    try:
        return eng.has_output_device()
    finally:
        eng.stop()
