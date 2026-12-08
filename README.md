# torq.py

[![PyPI version](https://img.shields.io/pypi/v/torqpy.svg)](https://pypi.org/project/torqpy/)
[![Python versions](https://img.shields.io/pypi/pyversions/torqpy.svg)](https://pypi.org/project/torqpy/)
[![License](https://img.shields.io/pypi/l/torqpy.svg)](https://github.com/valid22/torq.py/blob/main/LICENSE)

**Strongly timed concurrent Python on one logical clock** — audio/synth, MIDI/DMX cues, deterministic sim ticks, and lab protocols share the same rational `Time` / `Dur` timeline.

`now` advances only when shreds yield a duration (or you `advance` / `run` / `SimClock.step` / `frame`). No wall-clock sleep for logical waits. Timing, cues, sim, and lab are pure-Python; optional native `_vm` / `_audio` ship as binary wheels when available.

> **Status:** research / alpha (`0.4.x`). APIs may evolve. PyPI project **`torqpy`**; import **`torq`**; brand **torq.py**.

## Install

```bash
pip install torqpy
```

On platforms with a matching binary wheel (manylinux, macOS, Windows release builds), that install already includes `torq._vm` and `torq._audio`. Timing / shreds / cues / `SimClock` / lab need no native code either way.

```python
import torq   # package name on PyPI is torqpy; import is torq
```

Editable checkout:

```bash
git clone https://github.com/valid22/torq.py.git
cd torq.py
pip install -e ".[dev]"
python3 -m unittest discover -s torq/tests
```

### Optional native extensions (`[native]`)

`torq.audio` and `torq.native_clock` need the compiled extensions. Prefer a binary wheel from PyPI. When no matching wheel is available (or you are on a git checkout), build both `_vm` and `_audio` from the included sources with setuptools:

```bash
# toolchain: C++17 compiler, Python headers, PortAudio (e.g. portaudio19-dev / brew install portaudio)
TORQ_NATIVE=1 pip install 'torqpy[native]'
# from a git checkout:
TORQ_NATIVE=1 pip install -e '.[native]'
```

`TORQ_NATIVE=1` tells the setuptools `Extension` build to compile; the `[native]` extra documents that you want the native feature set. In-place helpers remain as `bash torq/native/build_vm.sh` / `build_audio.sh` if you prefer not to reinstall.

## Quickstart

junnu’s four-hit metronome — deterministic, no wall sleep:

```python
from torq import Clock, ms, spork

clock = Clock()
hits = []

def junnu_metro():
    for _ in range(4):
        hits.append(clock.now)
        yield 500 * ms

clock.spork(junnu_metro())
clock.run()
# hits at 0, 0.5s, 1s, 1.5s
```

Laddu’s polite meow on the same clock (needs `_audio` from a wheel or `torqpy[native]`). Play is primary; WAV export is optional and does not need numpy:

```python
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine, play_buf, write_wav

engine = AudioEngine(48_000)
osc = engine.SinOsc(440)
env = engine.ADSR(0.01, 0.1, 0.3, 0.2)
osc >> env >> engine.Gain(0.35) >> engine.dac

clock = Clock(sample_rate=48_000)

def laddu_meow():
    env.keyOn()
    yield 300 * ms
    env.keyOff()
    yield 300 * ms

with clock:
    spork(laddu_meow)
buf = engine.render_while(clock, until=Time(0) + 600 * ms)
try:
    play_buf(buf, engine.sample_rate)
except RuntimeError:
    pass  # no output device
write_wav("beep.wav", buf, engine.sample_rate)
```

## Features by domain

| Domain | Entry points | Highlights |
| --- | --- | --- |
| **Core clock / shreds** | `Clock`, `Time`, `Dur`, `spork`, `yield` / `await (~d)` | Exact rational time; concurrent shreds in ordinary Python |
| **Ergonomics** | `with clock:`, `now`, `wait`, `~d`, `t ^ d`, `Pat` / `p["x-x-"]`, `@shred` | Context-local clock; patterns; unary `+` spork |
| **Shared values / events** | `Shared` / `clock.shared()` | Thin typed keys + emit/once on the logical clock (not a PySim capacity Store) |
| **Shared patching** | `Flow`, `Node`, `Bound`; `>>`, `@` / `.on`, `.to`, `.send` | Clock/engine bind + explicit handoff/fan-out across domains |
| **Audio / synth** | `torq.audio.AudioEngine` | In-process UGens + embedded STK (Clarinet…Saxofony, Rhodey/BeeThree FM, ModalBar with `controlChange`, NRev, JCRev, PRCRev, Chorus) on torq.py’s sample clock; `*` gain / `<<` sink patch; `play_buf` / offline `write_wav` (no numpy required); optional PortAudio |
| **MIDI / DMX cues** | `torq.cues.CueSchedule`; `\|` lane tags | Note/CC/program/bend/aftertouch/poly aftertouch/sysex/DMX stamps; `(midi.note(…) \| ch(n)) >> cues` / `(dmx.cue(…) \| u(n)) >> cues`; deterministic `events()`; SMF export (optional `mido`); stub / `mido` / composite sinks |
| **Sim ticks** | `SimClock(dt)` | Fixed-timestep `step` / accumulator `frame` + `set_dt` / hook `priority` / `pause` / `timescale` / `reset` / `clear_hooks` / `lerp`; `%` grid quantize via `tick(n)` / `sim.grid(n)`; replay-stable |
| **Lab protocols** | `torq.lab.Protocol` / `Session`; `sensor` / `metric` | Stimuli, DAQ windows, planned `inject` steps, multi-trial sessions with shuffle / ISI jitter; JSON-safe Timeline/session export + Session CSV; `.probe()` / `.mark()` handles (no `%`); stubs |

### Shared values / events

Thin typed keys and signals on the logical clock — cross-domain coordination
without a PySim capacity `Store` / `Resource`:

```python
from torq import Clock, Shared, ms, spork

clock = Clock()
bus = clock.shared()  # or Shared(clock)

def junnu():
    yield 100 * ms
    bus.set("cue", "go")
    bus.emit("hit", 60)

def laddu():
    yield from bus.wait("cue")     # parks until set; value is "go"
    ev = yield from bus.once("hit")
    # ev.payload == 60 at the same now as the emit

with clock:
    spork(laddu)
    spork(junnu)
clock.run()
```

### Shared patching

Python-valid shortcuts shared across domains. One meaning each: `>>` flow,
`@` / `.on(...)` clock-or-engine bind, `.to(...)` one-hop handoff,
`.send(...)` explicit fan-out. Sim-domain `%` quantizes onto `tick(n)` /
`sim.grid(n)` (not lab windows; reject plain `int`/`Dur` on the right).
Timing idioms stay (`with` / `while` / `yield ~d` / `await (~d)` / unary `+`).
Parenthesize mixes with `@`: `(event @ sim) % tick(4)`.

junnu’s kick onset fans out to Laddu’s MIDI note and a lab marker sketch:

```python
from torq import Clock, Node, second, spork

clock = Clock()
kick = Node("kick")
midi_note = Node("midi.note36")
lab_mark = Node("lab.kick")

(kick @ clock).send(midi_note, lab_mark)   # or kick.on(clock).send(...)
# kick.outs == (midi_note, lab_mark); prefer parens when mixing ops

def junnu_pulse():
    while True:
        yield ~(second / 4)                # timing still uses yield ~d

with clock:
    spork(junnu_pulse)
```

Audio UGens share the same vocabulary — bind then route, or chain with `>>` —
plus audio sugar (`*` gain, `<<` into sinks). Prefer one patch direction per
line; parenthesize mixes with `@`. MIDI/DMX `|` lanes, lab `.probe`/`.mark`,
and sim `%` grids are shipped:

```python
from torq.audio import AudioEngine

engine = AudioEngine(48_000)
osc = engine.SinOsc(440)
env = engine.ADSR(0.01, 0.1, 0.3, 0.2)
(osc @ engine) >> env >> engine.Gain(0.35) >> engine.dac
env.send(engine.blackhole)                 # tap for metering / dry-run
engine.dac << (engine.Noise() * 0.05)      # AudioSink << (AudioNode * gain)
```

### MIDI / DMX cues

```python
from torq import Clock, ms, second
from torq.cues import CueSchedule, midi, dmx

clock = Clock()
cues = CueSchedule(clock)

def junnu_phrase():
    cues.program_change(0, 12)
    cues.pitch_bend(0, 8192)  # center (0–16383)
    # Lane sugar: tag channel / universe, then >> the schedule
    (midi.note(60, velocity=100) | midi.ch(0)) >> cues
    yield 250 * ms
    cues.pitch_bend(0, 9000)
    cues.aftertouch(0, 72)  # channel pressure (alias: channel_pressure)
    cues.poly_aftertouch(0, 60, 88)  # per-note pressure (alias: polyphonic_aftertouch)
    cues.sysex(bytes([0x43, 0x12, 0x00]))  # payload without F0/F7
    yield 250 * ms
    (midi.note_off(60) | midi.ch(0)) >> cues
    cues.cc(0, 1, 64)
    yield 250 * ms
    (dmx.cue({1: 255, 2: 128}) | dmx.u(1)) >> cues
    yield second

clock.spork(junnu_phrase())
clock.run()
events = cues.events()  # deterministic offline list
# optional: cues.save_midi("junnu.mid")  # needs mido; DMX omitted from SMF
```

### Sim ticks

```python
from torq import Node, SimClock, second, spork, now, tick

sim = SimClock(second / 60)
log = []
impulse = Node("bot.impulse")
throttled = impulse % tick(4)   # or impulse % sim.grid(4)

def junnu():
    while True:
        log.append(("junnu", sim.now))
        yield sim.dt

@sim.on_step
def laddu_hook():
    log.append(("Laddu", now(), sim.tick))
    if throttled.due(sim):          # every 4th completed tick
        log.append(("grid", sim.tick))

with sim:
    spork(junnu)
sim.step(3)

# Accumulator frame: fixed updates + render alpha
@sim.on_update
def junnu_physics():
    pass

@sim.on_update(priority=10)
def laddu_hud_prep():
    pass  # higher priority runs after junnu within the update phase

@sim.on_render
def laddu_draw():
    blend = sim.alpha   # Fraction in [0, 1)
    x = sim.lerp(0, 10) # uses alpha when t omitted

sim.frame(sim.dt / 2)
sim.pause()             # junnu freezes the chase; Laddu inspects alpha
sim.frame(sim.dt)       # no-op while paused
sim.resume()
sim.timescale = 2.0     # frame banks elapsed * 2; step ignores timescale
sim.reset()             # replay from origin; hooks stay, shreds clear
sim.off_render(laddu_draw)  # Laddu unsubscribes draw before a second scene
sim.clear_hooks()       # drop remaining update/render hooks
```

### Lab protocol

```python
from torq import Clock, ms
from torq.lab import Protocol, Session, StubDAQ, StubDriver

proto = (
    Protocol("meow-trial")
    .mark("ready")
    .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
    .stimulus(
        "meow",
        duration=20 * ms,
        onset=25 * ms,
        payload={"who": "Laddu", "line": "ttl0"},
        advance=False,
    )
    .inject({"mic": 0.75}, at=30 * ms, window="adc")  # planned stub sample
    .wait(100 * ms)
    .mark("done")
)

timeline = proto.plan()  # offline, no hardware (includes inject edges)
clock = Clock()
driver, daq = StubDriver(lines=("ttl0",)), StubDAQ(sample_rate=1000)
timeline, fired = proto.run(clock, driver=driver, daq=daq)
# daq.records[0].by_channel["mic"][30] == 0.75

# Multi-trial session: N runs on one clock, stubs reset between trials
session = Session(proto, isi=50 * ms)
session.run(
    Clock(),
    trials=3,
    driver=StubDriver(lines=("ttl0",)),
    daq=StubDAQ(),
    shuffle=True,           # deterministic order from seed (default seed=0)
    seed=7,
    isi_jitter=(5 * ms, 15 * ms),  # added to isi between trials only
)
# session.order / trial.planned_index / trial.isi — visible in to_json() / to_csv()
```

## Documentation

**API docs (Mintlify):** curated site rooted at [`docs/`](docs/) (`docs.json` + MDX).

- **Mintlify:** https://torq-py.mintlify.site/
- **GitHub Pages:** https://valid22.github.io/torq.py/

Pushes to `main` that touch `docs/` redeploy both hosts (`.github/workflows/mintlify.yml` + `.github/workflows/docs-pages.yml`). Local preview:

```bash
npm i -g mint   # or: npx mint@latest …
cd docs && mint dev
# open http://localhost:3000
```

| Doc | Contents |
| --- | --- |
| [docs/](docs/) Mintlify site | Public API reference (types, clock, shreds, Shared, operators, audio/MIDI/sim/lab) |
| [docs/api.md](docs/api.md) | Compact public API surface (source of truth tables) |
| [docs/strongly-timed-python.md](docs/strongly-timed-python.md) | Timing model & type rules |
| [docs/torq-examples.md](docs/torq-examples.md) | Copy-paste timing + shared patching snippets |
| [docs/torq-sim.md](docs/torq-sim.md) | SimClock step / frame / set_dt / pause / timescale / reset / clear hooks / lerp / `%` grid |
| [docs/torq-cues.md](docs/torq-cues.md) | MIDI / DMX cue schedules |
| [docs/torq-lab.md](docs/torq-lab.md) | Stimuli, DAQ windows, protocols, multi-trial sessions |
| [docs/torq-audio.md](docs/torq-audio.md) | UGens, stereo, live, STK |
| [docs/torq-ugen-roadmap.md](docs/torq-ugen-roadmap.md) | Audio coverage roadmap |
| [docs/compare.md](docs/compare.md) | Related systems (peers, not the headline) |
| [llms.txt](llms.txt) | Agent-oriented install & patterns |

## Contributing

Issues and PRs welcome at [github.com/valid22/torq.py](https://github.com/valid22/torq.py).

```bash
pip install -e ".[dev]"
python3 -m pytest torq/tests
# or: python3 -m unittest discover -s torq/tests
```

Optional native extensions (used by audio + some tests): `TORQ_NATIVE=1 pip install -e '.[native,midi]'` (or the `torq/native/build_*.sh` helpers). CI builds native and runs the full pytest suite, including Mintlify/docs example fences.

## License

Apache-2.0. Vendored STK under `torq/native/stk/` carries its own MIT-style license (Cook & Scavone).
