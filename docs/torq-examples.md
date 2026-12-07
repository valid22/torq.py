# torq.py examples

Copy-paste snippets for strongly timed Python. Full design: [strongly-timed-python.md](./strongly-timed-python.md). Runnable helpers live in `torq/examples.py`.

Import once:

```python
from torq import (
    Clock, SimClock, Time, Dur, Wait,
    second, ms, samp, minute,
    spork, now, wait, until, every, at, shred, Pat, p,
    Flow, Node, Bound,
)
```

## Metronome (generator)

junnu taps four times, half a second apart — no wall sleep:

```python
clock = Clock()
hits = []

def junnu_metro():
    for _ in range(4):
        hits.append(clock.now)
        yield 500 * ms          # or: yield ~ (500 * ms)

clock.spork(junnu_metro())
clock.run()
# hits at 0, 0.5s, 1s, 1.5s; clock advanced by 2s from first hit
```

## Metronome (async — no `@shred`)

Same logical clock. `await (~d)` is the async spelling of `yield ~d`. Parentheses are required by Python’s `await` grammar. torq.py drives the coroutine; this is not `asyncio.run`.

```python
clock = Clock()
hits = []

async def junnu_metro():
    for _ in range(4):
        hits.append(now())
        await (~(500 * ms))

with clock:
    spork(junnu_metro)          # async def works with no decorator
clock.run()
```

## Two shreds, same wake time

junnu was sporked first; when he and Laddu wake together, creation order wins (junnu before Laddu).

```python
clock = Clock()
log = []

def voice(name):
    for _ in range(2):
        log.append((name, clock.now))
        yield second

clock.spork(voice("junnu"))
clock.spork(voice("Laddu"))
clock.run()
# ("junnu", 0), ("Laddu", 0), ("junnu", 1s), ("Laddu", 1s)
```

## Spork sugar (`yield` / `await`)

Same accept rules as `spork`. The expression returns the `Shred` handle. Explicit `spork` stays available. Prefer showing **parameterized** children — zero-arg forms still work.

### Generator: `yield child(period, name)`

```python
clock = Clock()
log = []

def laddu(period, name):
    log.append((name, clock.now))
    yield period

def junnu():
    s = yield laddu(100 * ms, "Laddu")   # sugar for spork(laddu(100 * ms, "Laddu"))
    yield from s.join()
    log.append(("junnu", clock.now))

clock.spork(junnu())
clock.run()
```

### Async: `await child(...)` via `@shred`

Async form uses `@shred` so the child is awaitable (`await child` / `await child(...)`). Plain `await inner()` on a bare coroutine still runs inline in the same shred.

```python
clock = Clock()
log = []

@shred
async def blink(period):
    log.append(("blink", now()))
    await (~period)

async def host():
    s = await blink(50 * ms)             # parameterized await spork sugar
    await s.join()
    log.append(("host", now()))

with clock:
    spork(host)
clock.run()
```

Explicit `spork` with args stays available too:

```python
async def voice(name):
    for _ in range(2):
        log.append((name, now()))
        await (~second)

with clock:
    spork(voice("junnu"))
    spork(voice("Laddu"))
clock.run()
```

## Optional `+` via `@shred`

`@shred` is **only** for unary `+`. It is not required for async or for `spork(fn)`.

```python
clock = Clock()
hits = []

@shred
def metro(period, name):
    hits.append((name, now()))
    yield ~(period * second)
    hits.append((name, now()))

with clock:
    +metro(1, "a")              # same as spork(metro(1, "a"))
    # +metro                    # still works for zero-arg shreds
clock.run()
```

Calling `metro(...)` returns a sporkable (`ShredCall`); `spork(metro(1, "a"))` works too.

## Pattern `p["x-x-"]`

Laddu’s step pattern — hit on `x`, rest on `-`:

```python
clock = Clock()
hits = []

def play():
    for hit, step in p["x-x-", 500 * ms]:
        if hit:
            hits.append(now())
        yield step

with clock:
    spork(play)
clock.run()
# hits at 0 and 1s
```

## `with clock:` — spork / now from anywhere

junnu (parent) sporks Laddu (child) without writing `clock.` every time:

```python
clock = Clock()
log = []

def laddu():
    log.append(("Laddu", now()))
    yield ~(0 * second)

def junnu():
    log.append(("junnu", now()))
    spork(laddu)                # current clock, no clock. prefix
    yield ~second
    log.append(("junnu", now()))

with clock:
    spork(junnu)
clock.run()
```

## Shared patching (`>>` / `@` / `.on` / `.to` / `.send`)

Cross-domain shortcuts from `torq.ops` (re-exported). junnu binds a kick
node to the clock, then fans the onset to Laddu’s MIDI sketch and a lab
marker — timing still uses `yield ~d`:

```python
from torq import Clock, Node, second, spork

clock = Clock()
kick = Node("kick")
midi_note = Node("midi.note36")
lab_mark = Node("lab.kick")

(kick @ clock).send(midi_note, lab_mark)   # same as kick.on(clock).send(...)
assert kick.outs == (midi_note, lab_mark)

# one-hop handoff / flow (parenthesize when mixing with @)
drums = Node("drums")
(kick @ clock).to(drums)
kick >> drums

def junnu_pulse():
    while True:
        yield ~(second / 4)

with clock:
    spork(junnu_pulse)
```

Sim bind + route, same vocabulary:

```python
from torq import Node, SimClock, second

sim = SimClock(second / 60)
pose = Node("bot.pose")
(pose.on(sim) >> Node("synth.cutoff"))
```

Runnable helper: `torq.examples.run_shared_patching`.

## Operators cheat sheet

| Spelling | Meaning |
| --- | --- |
| `yield ~d` / `await (~d)` | wait duration `d` (`Wait` token) |
| `yield from wait(d)` | same wait, generator helper |
| `t ^ d` | `t + d` → `Time` |
| `p["x-x-", step]` / `Pat(...)` | step pattern |
| `+fn` / `+fn(...)` after `@shred` | spork on current clock |
| `spork(fn)` | spork gen or async; no decorator needed |
| `a >> b` / `a.to(b)` | stream / signal / event flow (handoff) |
| `x @ c` / `x.on(c)` | bind to clock or engine → `Bound` |
| `x.send(y, z, …)` | explicit fan-out (≥1 target) |
| `(midi.note(…) \| ch(n)) >> cues` | MIDI channel lane tag (cues only) |
| `(dmx.cue(…) \| u(n)) >> cues` | DMX universe lane tag (cues only) |
| `x % tick(n)` / `x % sim.grid(n)` | sim tick/step grid quantize → `Quantized` |

## Run until / advance

```python
clock = Clock()
clock.spork(junnu_metro())
clock.run(until=clock.now + 4 * second)
# or from outside a shred:
clock.advance(second)
```

## MIDI / DMX cues

junnu stamps program, bend, notes, channel pressure, a tiny sysex dump, and a DMX bump on the same logical clock. Offline `events()` is deterministic. Full surface: [torq-cues.md](./torq-cues.md).

```python
from torq.cues import CueSchedule

clock = Clock()
cues = CueSchedule(clock)

def junnu_phrase():
    cues.program_change(0, 12)
    cues.pitch_bend(0, 8192)  # center
    cues.note_on(0, 60, 100)
    yield 250 * ms
    cues.pitch_bend(0, 9000)
    cues.aftertouch(0, 72)  # channel pressure (alias: channel_pressure)
    cues.poly_aftertouch(0, 60, 88)  # per-note (alias: polyphonic_aftertouch)
    cues.sysex(bytes([0x43, 0x12, 0x00]))  # payload without F0/F7
    yield 250 * ms
    cues.note_off(0, 60)
    cues.cc(0, 1, 64)
    yield 250 * ms
    cues.dmx(1, {1: 255, 2: 128})
    yield second

clock.spork(junnu_phrase())
clock.run()
events = cues.events()
# Optional SMF (needs mido); Laddu’s DMX bump is skipped in the file:
# if has_mido(): cues.save_midi("junnu.mid")
```

Live dry-run keeps DMX universe frames; optional `mido` pairs via `CompositeBackend`:

```python
from torq.cues import StubBackend, CompositeBackend, has_mido, MidoBackend

stub = StubBackend()
backend = stub
if has_mido():
    backend = CompositeBackend(MidoBackend(port=my_port), stub)
cues = CueSchedule(clock, backend=backend)
```

## Fixed-timestep `SimClock`

Laddu wants 60 logical ticks a second. Shreds wake on the same clock; step hooks run after shreds at each boundary — creation order, then registration order. Replay matches when the sporks and hooks match.

```python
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
# junnu @ 0, then junnu @ dt + Laddu hook tick=1, … through tick=3
```

### Sim `%` grid quantize

Throttle a collision/impulse stream onto every 4th tick. RHS is `tick(n)` or
`sim.grid(n)` — not a bare int. Runnable helper: `torq.examples.run_sim_grid`.

```python
from torq import Node, SimClock, second, tick

sim = SimClock(second / 60)
throttled = Node("bot.impulse") % tick(4)
hits = []

@sim.on_step
def laddu():
    if throttled.due(sim):
        hits.append(sim.tick)

sim.step(12)
# hits == [4, 8, 12]
```

## Accumulator frames (update + render)

junnu’s physics runs on fixed `dt`; Laddu draws once per outer `frame` using `alpha` for interpolation. Still logical time — no wall sleep.

```python
sim = SimClock(second / 60)
log = []

@sim.on_update
def junnu_physics():
    log.append(("update", sim.tick, now()))

@sim.on_render
def laddu_draw():
    log.append(("render", sim.alpha, sim.accumulator, sim.tick))

sim.frame(sim.dt / 2)              # render only, alpha 1/2
sim.frame(sim.dt / 2)              # one update, alpha 0
sim.frame(sim.dt + sim.dt / 2)      # one update, leftover alpha 1/2
```

Replay the same hooks without building a new clock; Laddu blends with `lerp`:

```python
from torq import SimClock, lerp, second

sim = SimClock(second / 60)

@sim.on_render
def laddu_draw():
    x = lerp(0, 10)   # uses sim.alpha under with sim: / frame

with sim:
    sim.frame(sim.dt / 2)
sim.reset()           # now/tick/accumulator cleared; hooks remain
# Laddu unsubscribes draw before a second scene.
sim.off_render(laddu_draw)
sim.clear_hooks()     # drop any remaining update/render hooks
```

Full guide: [torq-sim.md](./torq-sim.md).

## Lab protocol — stimulus inside a DAQ window

junnu opens a 100 ms mic window; Laddu’s meow is the timed stimulus inside it,
with a planned mic inject so the stub buffer is reproducible. Full guide:
[torq-lab.md](./torq-lab.md).

```python
from torq import Clock, ms
from torq.lab import Protocol, StubDAQ, StubDriver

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
    .inject({"mic": 0.75}, at=30 * ms, window="adc")
    .wait(100 * ms)
    .mark("done")
)

timeline = proto.plan()          # offline, no hardware (includes inject)
clock = Clock()
driver = StubDriver(lines=("ttl0",))
daq = StubDAQ(sample_rate=1000)
timeline, fired = proto.run(clock, driver=driver, daq=daq)
# driver raises/lowers ttl0 with the meow; daq.records[0].by_channel["mic"][30] == 0.75
```

## Lab session — three meow trials

junnu repeats the trial with a 50 ms ISI; Laddu’s TTL clears between trials.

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

session = Session(proto, isi=50 * ms, name="junnu-block")
session.run(
    Clock(),
    trials=3,
    driver=StubDriver(lines=("ttl0",)),
    daq=StubDAQ(sample_rate=1000),
    shuffle=True,
    seed=7,
    isi_jitter=(5 * ms, 15 * ms),
)
# session.order / trial.planned_index / trial.isi — also in to_json() / dumps_session_csv()
csv_text = dumps_session_csv(session)  # Laddu opens the same rows in a spreadsheet
```
