# Lab timing — stimuli, DAQ windows, protocols, sessions

## Use case: multi-trial protocol

junnu repeats one meow-trial three times with a fixed inter-trial interval.
Laddu’s TTL line clears between trials; each trial keeps its own DAQ record
on the same logical clock:

```python
from torq import Clock, ms
from torq.lab import Protocol, Session, StubDAQ, StubDriver, dumps_session_csv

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

assert len(session.trials) == 3
assert len(daq.records) == 3
# identical schedules → identical JSON / CSV on a second run
blob = session.to_json(sort_keys=True)
csv_text = dumps_session_csv(session)  # or session.to_csv("junnu.csv")
```

Scientific-instrument helpers on the same logical clock as musical shreds.
`Stimulus`, `Window`, `Protocol`, and `Session` live in `torq.lab` (also
re-exported from `torq`). Hardware backends implement `StimulusDriver` /
`DAQDevice`; the shipping stubs record edges for dry-run. `Protocol.plan()`
always builds a deterministic offline `Timeline` with no devices — including
scheduled `inject` edges. `Session` repeats a template protocol across N
trials on one clock, with optional deterministic trial **shuffle** and
**ISI jitter**. Timeline and session snapshots are JSON-safe via `as_dict` /
`to_json` (stdlib `json`); sessions also export a wide trial CSV via
`to_csv` / `dumps_session_csv` (stdlib `csv`).

## Imports

```python
from torq import Clock, ms, second
from torq.lab import (
    Protocol, Session, TrialResult, Stimulus, Window, Timeline,
    StimulusDriver, DAQDevice, SampleRecord,
    StubDriver, StubDAQ, dumps_timeline, loads_timeline, dumps_session_csv,
)
# or: from torq import Protocol, Session, StubDriver, StubDAQ, dumps_timeline, dumps_session_csv
```

## Mental model

| Piece | Role |
| --- | --- |
| `Stimulus` | Named onset + duration (+ optional payload) |
| `Window` | DAQ acquisition interval (channels, optional rate) |
| `Sensor` / `Metric` | Patch handles with `.probe()` / `.mark(...)` (+ shared `@` / `>>`) |
| `LabEngine` / `engine(name)` | Named DAQ bind target for `@` / `.on` |
| `Protocol` | Sequence builder — cursor, waits/ISIs, marks, `inject`, `times`/`extend` |
| `Session` | N sequential trials + optional `isi`, `shuffle`, `isi_jitter` |
| `TrialResult` | Per-trial timeline, fired edges, `planned_index`, effective `isi` |
| `Timeline` | Sorted offline edges: open/on/mark/inject/off/close; `as_dict` / `to_json` |
| `dumps_timeline` / `loads_timeline` | Stdlib JSON round-trip for plan timelines |
| `dumps_session_csv` / `Session.to_csv` | Wide trial CSV from session snapshot fields |
| `StimulusDriver` / `DAQDevice` | Base interfaces — subclass for real TTL/ADC |
| `StubDriver` / `StubDAQ` | Recording stubs — lines, arm/disarm, inject, `SampleRecord` |

Same wake rules as shreds: rational `Time`/`Dur`, no wall sleep. At one instant,
edges sort `window_open` → `stimulus_on` → `mark` → `inject` → `stimulus_off` →
`window_close` so an acquisition window can bracket a stimulus (and a planned
inject lands while the window is still open).

## junnu’s trial — plan without hardware

junnu wants a 100 ms mic window with Laddu’s 20 ms meow inside it, plus a
planned mic inject so the stub buffer is reproducible offline:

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
    .inject({"mic": 0.75}, at=30 * ms, window="adc")
    .wait(100 * ms)
    .mark("done")
)

timeline = proto.plan()   # pure data — no clock, no devices
# ready@0, window_open@0, stimulus_on@25ms, inject@30ms,
# stimulus_off@45ms, window_close@100ms, done@100ms

# junnu saves the plan; Laddu reloads it later — same edges
text = dumps_timeline(timeline)
assert loads_timeline(text) == timeline
```

`onset=` / `start=` / `at=` place events relative to the protocol origin.
Default placement uses the write cursor. `advance=False` keeps overlapping
steps from pushing the cursor past a longer sibling (injects default to
`advance=False` — they are point events).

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
# len(daq.records) == 3; session.to_json() is stable across identical runs
```

`arm=True` (default) arms the driver and DAQ **once** around the whole
session and disarms in a `finally` — same idea as `Protocol.run`, without
nested arm/disarm per trial. Pass `arm=False` to manage hardware yourself.

### Shuffle and ISI jitter

junnu shuffles planned trial indices and jittered ISIs so Laddu cannot
anticipate the next gap — same `seed` → same order and jitter sequence
(`seed` defaults to `0` when a stream is needed):

```python
session = Session(proto, isi=50 * ms, name="junnu-shuffled")
session.run(
    clock,
    trials=5,
    driver=driver,
    daq=daq,
    shuffle=True,
    seed=7,
    isi_jitter=(5 * ms, 20 * ms),  # or a fixed Dur, e.g. 10 * ms
)
# session.order — planned indices in execution order
# trial.planned_index / trial.isi — recovered from session.to_json() too
# shuffle=False, isi_jitter=None (defaults): identity order; base isi only
```

Jitter is added to base `isi` **between** trials only (never before the
first). Fixed `Dur` jitter needs no RNG; a `(lo, hi)` pair draws uniformly
with `random.Random(seed)`.

## JSON-safe export

`Time` / `Dur` encode as **rational strings** (`"0"`, `"1/40"` for 25 ms) —
deterministic and reversible via `Fraction`. Event kinds, names, and payloads
must already be plain JSON types (`None` / bool / int / float / str / list /
dict with str keys). Non-JSON payloads raise `TypeError` (no silent
stringify).

| API | Role |
| --- | --- |
| `TimelineEvent.as_dict()` / `Timeline.as_dict()` | Nested JSON-safe dict (no live `ref`) |
| `Timeline.to_json()` / `dumps_timeline` / `loads_timeline` | Stdlib round-trip for plan timelines |
| `TrialResult.as_dict()` / `.to_jsonable()` / `.to_json()` | Per-trial snapshot (`planned_index`, effective `isi`) |
| `Session.as_dict()` / `.to_jsonable()` / `.to_json()` | Full multi-trial snapshot (`order`, `shuffle`, `seed`, `isi_jitter`) |
| `SampleRecord.as_dict()` | Rational start/end/mark times; list channels |

```python
import json
from torq.lab import dumps_timeline, loads_timeline

planned = proto.plan()
json.dumps(planned.as_dict())          # succeeds without a custom encoder
assert loads_timeline(dumps_timeline(planned)) == planned

blob = session.to_json(sort_keys=True)  # identical text on a second identical run
json.loads(blob)                        # trials / isi / records all plain JSON
```

## Session CSV export

junnu finishes a shuffled block and hands Laddu a spreadsheet-friendly CSV —
same snapshot fields as `as_dict()`, flattened to one row per trial (stdlib
`csv` only; nested timeline / fired / records stay in JSON).

| API | Role |
| --- | --- |
| `dumps_session_csv(session)` | Deterministic CSV text |
| `Session.to_csv(path_or_file)` | Write that text to a path or file object |

Header columns (wide; session metadata repeated on every trial row):

`name`, `session_isi`, `shuffle`, `seed`, `isi_jitter`, `order`, `index`,
`planned_index`, `origin`, `isi`

- Rational times match JSON (`session_isi`, `origin`, trial `isi`).
- `shuffle` is `true` / `false`; blank `seed` / `isi_jitter` when unused.
- Multi-value cells join with `;` (`order` planned indices; range
  `isi_jitter` as `lo;hi` rationals).
- An unrun session yields the header only.

```python
from torq.lab import dumps_session_csv

session.run(clock, trials=5, driver=driver, daq=daq, shuffle=True, seed=7)
text = dumps_session_csv(session)       # identical on a second identical run
session.to_csv("junnu-block.csv")       # Laddu opens it in a spreadsheet
```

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

Schedule injects on the protocol so offline plans and stub runs stay
reproducible — no hand-driving the DAQ during `window_open`:

```python
proto = (
    Protocol("meow-trial")
    .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
    .inject({"mic": 0.5}, at=40 * ms, window="adc")
    .wait(100 * ms)
)
timeline, fired = proto.run(Clock(), daq=StubDAQ(sample_rate=1000))
# timeline.of_kind("inject") carries the channel→float payload
# daq.records[0].by_channel["mic"][40] == 0.5
```

`Protocol.inject(values, *, at=None, window=None, advance=False)` records an
`inject` timeline edge. During `run` / `Session`, an attached DAQ receives
`daq.inject(when, values, window=...)`. Without a DAQ the timeline still
contains the edge. Named-window injects before open / after close raise on
`StubDAQ` (`KeyError`); `window=None` targets every currently open window
(and is a no-op write when none are open — the ops trail still records the
call). You can still call `StubDAQ.inject` by hand after `window_open`:

```python
daq = StubDAQ(sample_rate=1000)
daq.configure(channels=("mic", "force"), rate=1000)
daq.arm()
# … after window_open via Protocol or by hand …
daq.inject(clock.now, {"mic": 0.5, "force": -1.0})
# on close: SampleRecord with by_channel buffers + in-window marks
rec = daq.records[-1]
rec.by_channel["mic"]
rec.as_dict()   # JSON-safe; same shape as daq.buffers[name][-1]
```

## Shared patching with lab sketches

`Protocol` / `Session` own the timeline. Lab handles (`sensor` / `metric`) add
domain sugar `.probe()` (attach/read) and `.mark(...)` (annotation), then use
shared operators for bind/handoff. Distinct from `Protocol.mark`, which places
timeline edges. No `%` for lab sample windows — use `Window(..., rate=)` or
bind a clock.

```python
from torq import Clock, ms, sensor
from torq.lab import Protocol, StubDAQ, StubDriver, engine, metric

clock = Clock()
temp = sensor("temp_c").probe().on(clock)   # or temp @ engine("daq-1")
temp.mark("baseline")
ambient = metric("ambient_temp")
temp.to(ambient)
ambient.send(metric("pad.depth"), metric("warm.fade"))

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
    .mark("ready")   # timeline mark — not Sensor.mark
    .wait(100 * ms)
)
timeline, fired = proto.run(
    clock,
    driver=StubDriver(lines=("ttl0",)),
    daq=StubDAQ(sample_rate=1000),
)
```

Readable bind: `temp.on(clock)` / `temp @ engine("daq-1")`. Fan-out stays `.send(...)`.

## Hardware later

Subclass `StimulusDriver` and `DAQDevice` (or replace the stub methods) for your
TTL, LED, audio, or ADC backend. Timing stays on Torque’s clock either way —
`plan()` remains the offline source of truth for schedules and tests.
