# torq.py public API

| | |
| --- | --- |
| Brand | **torq.py** |
| PyPI | `pip install torqpy` |
| Import | `import torque` / `from torque.cues` / `from torque.lab` / `from torque.audio` |

**Multi-domain strongly timed library** on one logical clock. Importable package: `torque` (core timing, `SimClock`, lab re-exports), `torque.cues` (MIDI/DMX schedules), `torque.lab` (protocols), and `torque.audio` (graph). Built native extensions: `torque._vm` (optional native clock), `torque._audio` (UGens / STK / PortAudio).

## `torque` — timing

```python
from torque import (
    Clock, SimClock, Shred,
    Time, Dur, Wait,
    second, ms, samp, minute,
    spork, now, wait, until, every, at,
    Pat, p, shred, ShredFn, ShredCall,
    current_clock,
    Protocol, Stimulus, Window, Timeline, TimelineEvent,
    StubDriver, StubDAQ,
)
```

### Types

| Symbol | Role |
| --- | --- |
| `Time` | Logical instant (rational seconds) |
| `Dur` | Duration (rational seconds) |
| `Wait` | Awaitable wait token from `~dur` / invert |
| `second`, `ms`, `minute` | Module-level durations |
| `samp` | One sample at 48000 Hz (use `clock.samp` for other rates) |

Legal arithmetic: `time±dur`, `time−time→dur`, `dur±dur`, `dur*number`, `dur/dur→Fraction`. Illegal mixes raise `TypeError`.

### `Clock`

| Member | Meaning |
| --- | --- |
| `Clock(sample_rate=48000)` | Logical scheduler |
| `.now` | Current `Time` |
| `.samp` / `.second` / `.ms` / `.minute` | Rate-aware units |
| `.spork(gen_or_async)` | Start a shred (creation order = tie-break) |
| `.run()` / `.run(until=Time)` | Drain shreds |
| `.advance(dur)` | Move `now` forward, run due shreds |
| `.next_wake` | Next scheduled wake or `None` |
| context manager | Binds module `spork` / `now` via contextvars |

### `SimClock` (fixed-timestep)

Subclass of `Clock` for games / animation-style ticks. Same shred wake order; advances in exact multiples of a fixed `Dur`.

| Member | Meaning |
| --- | --- |
| `SimClock(dt, sample_rate=48000)` | `dt` must be a positive `Dur` |
| `.dt` | Fixed timestep |
| `.tick` | Completed steps (`now == tick * dt` when only `step` drives) |
| `.on_step(fn)` / `@sim.on_step` | Register hook; runs after shreds due at the new tick time |
| `.step(n=1)` / `.run_ticks(n)` | Advance `n` fixed steps (shreds, then hooks, each tick) |

At each boundary: shreds at that `now` (creation order), then hooks (registration order). Replay-stable for the same sporks, hooks, and step count. Hooks bind the current clock so `now()` / `spork` work. No audio required.

### Ergonomics (`torque.ergo` / re-exported)

| Symbol | Meaning |
| --- | --- |
| `spork`, `now` | Context-bound helpers |
| `wait(dur)`, `until(time)` | Suspend helpers |
| `every(dur)`, `at(time)` | Scheduling helpers |
| `~dur` | Wait token (`Wait`); async: `await (~dur)` |
| `time ^ dur` | Time offset sugar |
| `Pat`, `p["x-x-"]` | Pattern helpers |
| `@shred` / `ShredFn` / `ShredCall` | Enables unary `+` / `+fn(...)` spork for decorated callables — not required for async |

Shreds may be generators (`yield dur` or `yield ~dur`) or `async def` driven by torq.py (not `asyncio.run`).

### Native clock

`torque.native_clock` exposes a C++-backed clock matching Python semantics when `torque._vm` is built. Same public timing ideas; see tests under `torque/tests/test_native.py`.

### Lab timing (`torque.lab` / re-exported)

| Symbol | Meaning |
| --- | --- |
| `Stimulus` | Timed onset + duration (+ payload) |
| `Window` | DAQ acquisition interval (channels, optional rate) |
| `Protocol` | Builder: `.stimulus` / `.window` / `.wait` / `.isi` / `.mark` / `.times` / `.extend` |
| `Protocol.plan()` | Deterministic offline `Timeline` (no hardware) |
| `Protocol.play()` / `.run(clock)` | Spork edges on the logical clock |
| `Timeline` / `TimelineEvent` | Sorted edges (`window_open` → `stimulus_on` → `mark` → `stimulus_off` → `window_close`) |
| `StubDriver` / `StubDAQ` | Optional stubs — record edges / fill zero buffers |

---

## `torque.cues` — MIDI / DMX

```python
from torque.cues import (
    CueSchedule, CueEvent, CueBackend,
    StubBackend, MidoBackend, has_mido,
)
```

Cue stamps ride Torque’s logical clock (shreds + `yield` / `await (~d)`). Offline `events()` is deterministic. Live backends are optional.

| Symbol | Meaning |
| --- | --- |
| `CueSchedule(clock=None, backend=None)` | Stamp API; bind a clock or use the current one |
| `.note_on(ch, note, velocity=100)` | MIDI note on (channel 0–15) |
| `.note_off(ch, note, velocity=0)` | MIDI note off |
| `.cc(ch, controller, value)` | Control change |
| `.dmx(universe, channels)` | DMX channel set (`dict` or `(ch, val)` pairs; ch 1–512, val 0–255) |
| `.events()` | Offline list sorted by time, then insertion |
| `.clear()` | Drop recorded events |
| `StubBackend` | Records live dispatches for dry-run / tests |
| `MidoBackend` | Optional live MIDI via `mido` (`has_mido()`) |
| `CueEvent` | One stamped cue (`kind`, MIDI/DMX fields, `index`) |

See [torque-cues.md](./torque-cues.md).

---

## `torque.audio` — graph

```python
from torque.audio import AudioEngine, write_wav, has_output_device
```

Requires built `torque._audio` (`bash torque/native/build_audio.sh`).

### `AudioEngine(sample_rate=48000, channels=1|2)`

| Member | Meaning |
| --- | --- |
| `.dac`, `.blackhole` | Sinks |
| `.sample_rate`, `.channels`, `.now_samples` | Engine state |
| Factories | `SinOsc`, `TriOsc`, `SawOsc`, `SqrOsc`, `Noise`, `Gain`, `ADSR`, `LPF`, `HPF`, `Delay`, `Pan`, `Clarinet`, `BlowBotl`, `Plucked` |
| `.connect(src, dst)` | Same as `src >> dst` |
| `.render(n)` / `.render_dur(dur)` | Offline buffers — mono `(N,)` or stereo `(N, 2)` |
| `.render_while(clock, until=Time)` | Interleave shreds + offline render |
| `.play_while(clock, until=Time)` | Same with PortAudio stream |
| `.start()` / `.stop()` / `.play(n)` | Live device I/O |
| `.has_output_device()` | Default output present? |

### UGen conventions

- Connect: `a >> b >> engine.dac` or `a.to(b)`
- Oscillators / filters / STK: `.freq`
- `SqrOsc.width`; `Gain.gain`; `Pan.pan`
- `ADSR.keyOn` / `keyOff` (and snake_case aliases)
- `Delay.delay`, `.mix`, `.feedback`
- STK: `noteOn(amp=0.5)` / `noteOff(amp=0.5)`

Sources (oscs, Noise, STK instruments) do not accept audio inputs.

### Helpers

| Function | Meaning |
| --- | --- |
| `write_wav(path, samples, sample_rate=48000)` | Mono or stereo float → 16-bit PCM WAV |
| `has_output_device()` | Process-wide PortAudio default output check |

---

## See also

- [strongly-timed-python.md](./strongly-timed-python.md) — semantics (includes `SimClock`)
- [torque-examples.md](./torque-examples.md) — timing snippets
- [torque-cues.md](./torque-cues.md) — MIDI / DMX cue schedules
- [torque-lab.md](./torque-lab.md) — stimuli / DAQ windows / protocols
- [torque-audio.md](./torque-audio.md) — audio / STK / live
- [torque-ugen-roadmap.md](./torque-ugen-roadmap.md) — coverage plan
- [compare.md](./compare.md) — peers
