# torq.py

**Multi-domain strongly timed Python** — one logical clock for audio/synth, MIDI/DMX cues, deterministic sim ticks, and lab protocols.

torq.py advances `now` only when shreds yield a duration (or you `advance` / `run` / `SimClock.step`). It does not sleep on the wall clock. Domains share that clock: optional embedded audio UGens, cue stamps, fixed-timestep sim hooks, and stimulus/DAQ timelines all wake on the same rational `Time`/`Dur` timeline.

| | |
| --- | --- |
| **Brand** | torq.py |
| **PyPI** | `torqpy` |
| **Import** | `import torque` |

> **Status:** research package. PyPI name `torqpy` (pure-Python wheel for timing/cues/sim/lab; native audio is optional and built locally).

## Install

```bash
pip install torqpy
# or from this repo:
pip install -e .
```

Timing, shreds, cues, `SimClock`, and lab protocols need no native build. Audio (`torque.audio`) needs the optional extension:

```bash
# after pip install — sources ship inside the package:
bash "$(python -c 'import torque, pathlib; print(pathlib.Path(torque.__file__).parent / "native" / "build_audio.sh")')"
# from a git checkout:
bash torque/native/build_audio.sh
# needs: g++, python3-dev, portaudio19-dev
```

```python
import torque
from torque.audio import AudioEngine   # after building _audio
```

## Domains at a glance

| Domain | Start here | What it does |
| --- | --- | --- |
| **Core clock / shreds** | `Clock`, `spork`, `yield` / `await (~d)` | Concurrent logical time in ordinary Python |
| **Audio / synth** | `torque.audio.AudioEngine` | In-process graph + STK on the same sample clock |
| **MIDI / DMX cues** | `torque.cues.CueSchedule` | Note/CC/DMX stamps; deterministic offline `events()` |
| **Sim ticks** | `SimClock(dt)` | Fixed-timestep steps + `on_step` hooks |
| **Lab protocols** | `torque.lab.Protocol` | Stimuli, DAQ windows, offline `plan()` / live `run()` |

## Hello — each domain

### Timing (no audio)

junnu’s metronome — deterministic, no wall sleep:

```python
from torque import Clock, ms, spork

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

### Audio / synth

Laddu wants one polite meow. junnu wires a sine, an envelope, and a shred on logical time:

```python
from torque import Clock, Time, ms, spork
from torque.audio import AudioEngine, write_wav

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
write_wav("beep.wav", buf, engine.sample_rate)
```

### MIDI / DMX cues

```python
from torque import Clock, ms, second
from torque.cues import CueSchedule

clock = Clock()
cues = CueSchedule(clock)

def junnu_phrase():
    cues.note_on(0, 60, 100)
    yield 250 * ms
    cues.note_off(0, 60)
    cues.cc(0, 1, 64)
    yield 250 * ms
    cues.dmx(1, {1: 255, 2: 128})
    yield second

clock.spork(junnu_phrase())
clock.run()
events = cues.events()   # deterministic offline list
```

### Sim ticks

```python
from torque import SimClock, second, spork, now

sim = SimClock(second / 60)
log = []

def junnu():
    while True:
        log.append(("junnu", sim.now))
        yield sim.dt

@sim.on_step
def laddu_hook():
    log.append(("Laddu", now(), sim.tick))

with sim:
    spork(junnu)
sim.step(3)
```

### Lab protocol

```python
from torque import Clock, ms
from torque.lab import Protocol, StubDAQ, StubDriver

proto = (
    Protocol("meow-trial")
    .mark("ready")
    .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
    .stimulus("meow", duration=20 * ms, onset=25 * ms, payload={"who": "Laddu"}, advance=False)
    .wait(100 * ms)
    .mark("done")
)

timeline = proto.plan()          # offline, no hardware
clock = Clock()
driver, daq = StubDriver(), StubDAQ(sample_rate=1000)
timeline, fired = proto.run(clock, driver=driver, daq=daq)
```

## Features

- **Logical clock** — `Time` / `Dur` as exact rationals; `samp` ties to an integer sample rate
- **Shreds** — generator or `async def` + `await (~d)` on torq.py’s runner (not `asyncio`)
- **Ergonomics** — `with clock:`, `spork` / `now`, `~d`, `t ^ d`, `Pat` / `p["x-x-"]`, `@shred` / `+fn(...)`
- **MIDI / DMX cues** — note on/off, CC, DMX channel sets; offline `events()`; optional stub / `mido`
- **Sim ticks** — `SimClock(dt)` fixed-timestep steps + `on_step` hooks; replay-stable with shreds
- **Lab timing** — `Protocol` / `Stimulus` / `Window` for timed stimuli and DAQ windows
- **Audio graph** — oscillators, Noise, ADSR, LPF/HPF, Delay, Pan, stereo render/WAV
- **Embedded STK** — Clarinet, BlowBotl, Plucked tick on torq.py’s sample clock
- **Optional live I/O** — PortAudio when a device exists; offline always works

## Quick API

| Need | Start here |
| --- | --- |
| Types & clock | `from torque import Clock, SimClock, Time, Dur, second, ms, samp` |
| Context helpers | `spork`, `now`, `wait`, `every`, `Pat`, `p`, `shred` |
| MIDI / DMX cues | `from torque.cues import CueSchedule, StubBackend, has_mido` |
| Lab protocols | `from torque.lab import Protocol, Stimulus, Window, StubDAQ` |
| Audio | `from torque.audio import AudioEngine, write_wav, has_output_device` |
| Connect UGens | `src >> dst` or `src.to(dst)` |
| Offline | `engine.render_while(...)` / `cues.events()` / `Protocol.plan()` |
| Live | `engine.play_while(...)`; cues via stub or `mido`; lab stubs or your hardware |

Full surface: [docs/api.md](docs/api.md).

## Docs

| Doc | Contents |
| --- | --- |
| [docs/strongly-timed-python.md](docs/strongly-timed-python.md) | Timing model & type rules |
| [docs/torque-examples.md](docs/torque-examples.md) | Copy-paste timing snippets |
| [docs/torque-cues.md](docs/torque-cues.md) | MIDI / DMX cue schedules |
| [docs/torque-lab.md](docs/torque-lab.md) | Stimuli, DAQ windows, protocols |
| [docs/torque-audio.md](docs/torque-audio.md) | UGens, stereo, live, STK |
| [docs/torque-ugen-roadmap.md](docs/torque-ugen-roadmap.md) | Coverage roadmap |
| [docs/compare.md](docs/compare.md) | Related systems |
| [docs/api.md](docs/api.md) | Public API |
| [llms.txt](llms.txt) | Agent-oriented install & patterns |

## Build (optional audio extension)

The published wheel is pure Python. Native sources (`torque/native/`, including vendored STK) are included so you can build `_audio` on the machine that will run audio:

```bash
bash "$(python -c 'import torque, pathlib; print(pathlib.Path(torque.__file__).parent / "native" / "build_audio.sh")')"
# or from a checkout: bash torque/native/build_audio.sh
# needs: g++, python3-dev, portaudio19-dev
```

## Related work (peers)

See [docs/compare.md](docs/compare.md) for related systems and when each is a better fit. Peers include Extempore, Tidal/Strudel, SuperCollider, pyo, ChucK, and Python `asyncio` (wall-clock concurrency — different job).

## License

torq.py is Apache-2.0. Vendored STK under `torque/native/stk/` carries its own MIT-style license (Cook & Scavone).
