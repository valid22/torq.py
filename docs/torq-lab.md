# Lab timing — stimuli, DAQ windows, protocols, sessions

Scientific-instrument helpers on the same logical clock as musical shreds.
`Stimulus`, `Window`, `Protocol`, and `Session` live in `torq.lab` (also
re-exported from `torq`). Hardware backends implement `StimulusDriver` /
`DAQDevice`; the shipping stubs record edges for dry-run. `Protocol.plan()`
always builds a deterministic offline `Timeline` with no devices. `Session`
repeats a template protocol across N trials on one clock.

## Imports

```python
from torq import Clock, ms, second
from torq.lab import (
    Protocol, Session, TrialResult, Stimulus, Window, Timeline,
    StimulusDriver, DAQDevice, SampleRecord,
    StubDriver, StubDAQ,
)
# or: from torq import Protocol, Session, StubDriver, StubDAQ
```

## Mental model

| Piece | Role |
| --- | --- |
| `Stimulus` | Named onset + duration (+ optional payload) |
| `Window` | DAQ acquisition interval (channels, optional rate) |
| `Protocol` | Sequence builder — cursor, waits/ISIs, marks, `times`/`extend` |
| `Session` | N sequential trials of a template protocol + optional inter-trial `isi` |
| `TrialResult` | Per-trial timeline, fired edges, stub log/record slices |
| `Timeline` | Sorted offline edges: open/on/mark/off/close |
| `StimulusDriver` / `DAQDevice` | Base interfaces — subclass for real TTL/ADC |
| `StubDriver` / `StubDAQ` | Recording stubs — lines, arm/disarm, inject, `SampleRecord` |

Same wake rules as shreds: rational `Time`/`Dur`, no wall sleep. At one instant,
edges sort `window_open` → `stimulus_on` → `mark` → `stimulus_off` → `window_close`
so an acquisition window can bracket a stimulus cleanly.

## junnu’s trial — plan without hardware

junnu wants a 100 ms mic window with Laddu’s 20 ms meow inside it:

```python
proto = (
    Protocol("meow-trial")
    .mark("ready")
    .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
    .stimulus(
        "meow",
        duration=20 * ms,
        onset=25 * ms,
        payload={"who": "Laddu"},
        advance=False,
    )
    .wait(100 * ms)
    .mark("done")
)

timeline = proto.plan()   # pure data — no clock, no devices
# ready@0, window_open@0, stimulus_on@25ms, stimulus_off@45ms,
# window_close@100ms, done@100ms
```

`onset=` / `start=` place events relative to the protocol origin. Default
placement uses the write cursor. `advance=False` keeps overlapping steps from
pushing the cursor past a longer sibling.

## Run on the clock with stubs

```python
clock = Clock()
driver = StubDriver(lines=("ttl0",))
daq = StubDAQ(sample_rate=1000)
timeline, fired = proto.run(clock, driver=driver, daq=daq)
# fired matches timeline; daq.buffers["adc"][0]["samples"] has 100 stub zeros
# marks land in driver.ops / daq.ops and inside the closed SampleRecord
# clock.now == 100ms
```

`run(..., arm=True)` (default) calls `arm` / `disarm` around the session.
Stimulus edges stay in `driver.log`; the fuller `driver.ops` / `daq.ops` trails
include arm, marks, line changes, and injects.

Or spork the generator yourself:

```python
with clock:
    clock.spork(proto.play(driver=driver, daq=daq))
clock.run()
```

## Blocks and repeats

```python
trial = Protocol("trial").stimulus("flash", duration=10 * ms).isi(40 * ms)
block = trial.times(3)          # 150 ms total, three flashes
block.extend(Protocol("tail").mark("done"))
```

`times(n)` concatenates one offline timeline. For **separate trials** with
per-trial records and a clean arm boundary, use `Session` instead.

## Multi-trial Session

junnu repeats the meow-trial three times with a 50 ms ISI. Laddu’s TTL line
clears between trials (`driver.reset()` / `daq.reset()`); prior
`StubDAQ.records` stay — `Session` indexes the new slice per trial.

```python
from torq.lab import Protocol, Session, StubDAQ, StubDriver

proto = (
    Protocol("meow-trial")
    .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
    .stimulus(
        "meow",
        duration=20 * ms,
        onset=25 * ms,
        payload={"who": "Laddu", "line": "ttl0"},
        advance=False,
    )
    .wait(100 * ms)
)

clock = Clock()
driver = StubDriver(lines=("ttl0",))
daq = StubDAQ(sample_rate=1000)
session = Session(proto, isi=50 * ms, name="junnu-block")
session.run(clock, trials=3, driver=driver, daq=daq)
# len(session.trials) == 3; each trial.fired matches that trial's plan()
# len(daq.records) == 3; session.as_dict() is stable across identical runs
```

`arm=True` (default) arms the driver and DAQ **once** around the whole
session and disarms in a `finally` — same idea as `Protocol.run`, without
nested arm/disarm per trial. Pass `arm=False` to manage hardware yourself.

## Richer driver / DAQ surfaces

### Stimulus lines

`StubDriver` tracks named digital lines. A stimulus payload may include
`{"line": "ttl0"}` so `stimulus_on` / `off` raise and lower that line. Custom
shreds can also call `set_line` / `pulse` directly:

```python
driver = StubDriver(lines=("ttl0", "gate"))
driver.arm()
driver.set_line("gate", True, when=clock.now)
driver.pulse("ttl0", when=clock.now)
```

### DAQ configure, inject, records

```python
daq = StubDAQ(sample_rate=1000)
daq.configure(channels=("mic", "force"), rate=1000)
daq.arm()
# … after window_open via Protocol or by hand …
daq.inject(clock.now, {"mic": 0.5, "force": -1.0})
# on close: SampleRecord with by_channel buffers + in-window marks
rec = daq.records[-1]
rec.by_channel["mic"]
rec.as_dict()   # same shape as daq.buffers[name][-1]
```

## Hardware later

Subclass `StimulusDriver` and `DAQDevice` (or replace the stub methods) for your
TTL, LED, audio, or ADC backend. Timing stays on Torque’s clock either way —
`plan()` remains the offline source of truth for schedules and tests.
