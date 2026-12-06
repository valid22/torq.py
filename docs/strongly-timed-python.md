# Strongly timed Python

**torq.py**’s timing model in ordinary Python: no new syntax and no parser. Durations are values, `now` is logical time, and concurrent shreds interleave only when they yield a duration. When junnu yields, Laddu waits his turn. (Peers with similar strong-timing ideas are listed in [compare.md](./compare.md).)

The importable package is `torq` (`pip install torqpy` when published), source and tests under this repo’s `torq/` directory. It does not sleep on the wall clock. This document does not move that core into C++. The Python types and the scheduler tests remain the proof of the semantics.

## Type rules

`Time` and `Dur` are distinct types. Each one stores a rational count of seconds (`fractions.Fraction`). Wake times compare exactly, with no binary-float drift.

| Expression | Result |
| --- | --- |
| `time + dur`, `dur + time` | `Time` |
| `time - dur` | `Time` |
| `time - time` | `Dur` |
| `dur + dur`, `dur - dur` | `Dur` |
| `dur * number`, `number * dur`, `dur / number` | `Dur` |
| `dur / dur` | `Fraction` |

A `Clock` has an integer sample rate `R` (default 48000). On that clock, `samp` is exactly one sample:

- `clock.samp == second / R`
- `clock.second == second`
- `clock.ms == second / 1000`
- `clock.minute == 60 * second`

`second`, `ms`, and `minute` do not depend on the rate. `R * clock.samp == second` exactly, so a sample is an exact duration. Advancing by `n * clock.samp` lands on sample `n`. A duration such as `ms` at 44100 Hz can fall between samples; the rational value stays exact, and ordering still does not drift.

Module-level `samp` is one sample at 48000 Hz, matching `Clock()` with no arguments. Pair a clock with its own `clock.samp` when the rate is not 48000.

Illegal mixes raise `TypeError` and name the operation. That includes `time + time`, `time * number`, comparing a `Time` with a `Dur`, yielding a non-`Dur`, and advancing by a negative duration. Logical time does not run backward.

## `now` and shreds

`Clock.now` is a `Time`. It starts at zero. It is not the wall clock. The scheduler never calls `time.sleep` and never reads `time.time`. The program moves `now` by yielding a `Dur` from a shred, or by calling `Clock.advance`.

A shred is a generator. `Clock.spork` starts it and assigns a creation index, increasing by one for each call. The shred runs until it yields a `Dur` or returns. The yield schedules its next wake at `now + dur`. Yielding a sporkable (generator, gen fn, coroutine, async fn, or `@shred` wrapper) is sugar for `spork(...)` and the yield expression receives the new `Shred` — no time advance. `yield ~d` / `yield Dur` still wait.

The waiting shred with the earliest wake time runs next. When two shreds wake at the same time, the smaller creation index runs first. That tie-break is stable for the life of the clock — if junnu was sporked before Laddu, junnu runs first at a shared wake. A shred that yields a zero duration is placed after the other shreds already waiting at this `now`, so it does not cut in front of them.

`Clock.run()` runs until every shred has finished. `Clock.run(until=t)` runs every shred whose wake time is at or before the `Time` `t`, then leaves `now` at `t`. `Clock.advance(dur)` moves `now` forward by that `Dur` and runs every shred that comes due on the way. All three follow the same queue, so the trace depends on spork order and yielded durations, not on which form advanced the clock.

If a shred body raises, the drive **fail-fast** aborts: the original exception propagates out of `run` / `advance` / a sim tick, and the shred records it on `Shred.exception` with `mode == "error"` (so `.failed` / `.done` are true). Sibling shreds may still be queued. Scheduler rejects (illegal yield, non-`Dur` await) raise without marking a body failure.

A shred can wait for another on the same clock with `yield from other.join()` (generators) or `await other.join()` (async). That parks the caller until `other` finishes; if `other` failed, the join re-raises `other.exception`. This is logical-time suspension only — not a wall-clock block from ordinary code outside a shred.

`clock.unspork(shred)` / `shred.cancel()` removes a shred from the wake queue, stops its gen worker (or closes an async coro), and wakes anyone joined on it. Cancelled shreds are `.done` and `.cancelled` (not `.failed`). Sim hooks are clock-scoped: cancel does **not** unregister `on_step` / `on_render`. `SimClock.reset()` cancels pending shreds the same way so gen workers are not left blocked on their inbox.

Machine-local groups: `async with clock.shreds() as g:` (or `with clock.shreds() as g:` plus `yield from g.join()` for generators). Children use the same `while` / `yield ~d` / `await (~d)` spelling. Fail-fast: the first child failure cancels siblings. Optional `g.on_step` / `g.on_render` on a `SimClock` are unregistered when the group exits.

Cross-domain coordination without a DES capacity layer: `Shared(clock)` / `clock.shared()` holds typed latest-wins values (`set` / `wait` / `changed`) and emit/once events stamped at `now`. junnu can `set("cue", …)` while Laddu `yield from bus.wait("cue")` on the same clock — audio, MIDI, sim, and lab shreds share the bus. This is **not** a PySim `Resource` / `Store`.

## Public API

```python
from torq import Clock, Time, Dur, second, ms, samp, minute

clock = Clock(sample_rate=48_000)   # now is Time zero; second == 48_000 * clock.samp

def every_second():
    while True:
        yield second

clock.spork(every_second())
clock.run(until=clock.now + 4 * second)   # target is a Time
clock.advance(second)                      # imperative advance from ordinary code
```

`yield second` and `clock.advance(second)` are the same logical step. Inside a shred, prefer `yield`. `advance` is the call from ordinary code, or from a shred when you want the clock object to perform the step.

## Examples

Metronome. Four beats, half a second apart. The clock finishes at two seconds because each beat yields before the next, and the last yield is the last thing the shred does. Nothing sleeps.

```python
hits = []

def junnu_metro():
    for _ in range(4):
        hits.append(clock.now)
        yield 500 * ms

clock = Clock()
clock.spork(junnu_metro())
clock.run()
# hits: 0, 500 ms, 1 second, 1500 ms
# clock.now - hits[0] == 2 * second
```

Two shreds on one clock. They yield the same duration, so they wake together. junnu was sporked first, so he runs before Laddu at both instants.

```python
log = []

def voice(name):
    for _ in range(2):
        log.append((name, clock.now))
        yield second

clock = Clock()
clock.spork(voice("junnu"))
clock.spork(voice("Laddu"))
clock.run()
# ("junnu", 0), ("Laddu", 0), ("junnu", 1 second), ("Laddu", 1 second)
```

## Ergonomics

The low-level API stays: generators, `yield` a `Dur`, `clock.spork`, `clock.run`. The ergonomics layer adds a current clock, wait helpers, operators, and optional async spelling. It does not remake another language’s syntax and does not use `asyncio`’s event loop.

Shared patching (`>>`, `@` / `.on(...)`, `.to(...)`, `.send(...)` on `Flow` /
`Node` / UGens) is additive to these timing idioms — same logical clock, no
new parser. See [api.md](./api.md) and [torq-examples.md](./torq-examples.md).

### Current clock

`with clock:` sets a context-local current clock (`contextvars`). Nested clocks push and pop. `clock.run` / `clock.advance` also push for the drive. Module-level helpers bind to whatever is current:

```python
from torq import Clock, spork, now, wait, every, second

clock = Clock()

@every(second)
def tick():
    hits.append(now())

with clock:
    spork(tick)
clock.run(until=clock.now + 4 * second)
```

`spork` accepts a generator, generator function, coroutine, or async function. No decorator is required. Generator shreds on `Clock` pin that clock into their thread so `now` / `spork` / `wait` work inside them. Async shreds run on the clock’s logical runner with the same current clock.

### Async shreds (`await (~d)`)

Familiar spelling, same logical clock. torq.py drives the coroutine when it awaits a `Wait`; it does not call `asyncio.run` or sleep on the wall clock.

```python
async def voice(name):
    log.append((name, now()))
    await (~second)
    log.append((name, now()))

with clock:
    spork(voice("junnu"))   # no @shred needed
    spork(voice("Laddu"))
clock.run()
```

`Wait.__await__` yields the duration to torq.py’s scheduler. Prefer `await (~d)` (clear wait token). Parentheses are required: Python’s `await` grammar does not accept a bare unary `~` after `await`. Plain `Dur` is not awaitable on purpose.

### Operators (honest Python limits)

| Form | Meaning | Limit |
| --- | --- | --- |
| `yield ~d` | wait duration `d` (generators) | `~d` returns a `Wait` (a `Dur` subclass). `__invert__` cannot inject a `yield` into the caller. |
| `await (~d)` | wait duration `d` (async shreds) | Same `Wait`; torq.py’s runner schedules the wake. Not asyncio. |
| `s = yield child` | spork sugar (generators) | Same accept rules as `spork`; yield result is the `Shred`. |
| `s = await child` / `await child(...)` | spork sugar (async, `@shred`) | `ShredFn` / `ShredCall` are awaitable; result is the `Shred`. Plain `await coro()` stays inline. |
| `t ^ d` | `t + d` → `Time` | Shortcut for a wake time. |
| `p["x-x-"]` / `Pat("x-x-", step=...)` | step pattern | `x` (or any non-rest) is a hit; `-` / `.` / `_` rest. Iterate `(hit, step)` or `yield from pat.play()`. |
| `+name` / `+name(...)` after `@shred` | spork on the current clock | You cannot add `__pos__` to every function. `@shred` enables unary `+` and async `await` spork sugar. Not required for `spork(name)` or gen `yield name`. |

### Helpers

- `wait(d)` — one-shot generator; use `yield from wait(d)`. Async prefers `await (~d)`.
- `until(t)` — wait until logical time `t` (`yield from until(t)`). Past times yield a zero duration.
- `@every(dur)` — wraps the body in `while True`, then waits `dur` (works for plain, generator, and async functions).
- `@at(time)` — wait until `time`, run once.
- `@shred` — optional; enables `+fn` / `+fn(...)` and async `await fn` / `await fn(...)` to spork. Calling `fn(...)` returns a sporkable (`ShredCall`); `spork(fn(...))` and gen `yield fn` work too. `spork(fn)` works with or without `@shred`.

```python
def one_shot():
    bang()
    yield ~second          # generator spelling

async def one_shot_async():
    bang()
    await (~second)          # async spelling; spork(one_shot_async) — no @shred

@shred
@every(500 * ms)
def metro():
    hits.append(now())

@shred
def voice(name):
    hits.append((name, now()))
    yield ~second

with clock:
    +metro                 # same as spork(metro); @shred only for this +
    +voice("a")            # same as spork(voice("a"))

for hit, step in Pat("x-x-", step=200 * ms):
    if hit:
        bang()
    yield step
```

More copy-paste examples (metronome yield/await, two shreds, `+` via `@shred`, patterns, `with clock:`, fixed-timestep `SimClock`): [torq-examples.md](./torq-examples.md). The same flows are in `torq/examples.py`.

## Fixed-timestep sim ticks (`SimClock`)

`SimClock` is a `Clock` with a fixed positive `Dur` `dt`. Use it when junnu wants game- or animation-style ticks on the same logical timeline as shreds — not wall-clock frames.

```python
from torq import SimClock, second, spork

sim = SimClock(second / 60)   # 60 Hz logical ticks
hits = []

def pulse():
    while True:
        hits.append(sim.now)
        yield sim.dt

@sim.on_step
def after_shreds():
    # runs after shreds due at this tick; now() / spork work here
    pass

sim.spork(pulse())
sim.step(120)                 # now == 2 * second, tick == 120
```

Each `step` (alias `run_ticks`) advances `now` by the current `dt`. With a constant `dt` from the origin, `now` stays `tick * dt`, so timing does not accumulate error. At each boundary, shreds due at that `now` run first (creation order), then `on_step` / `on_update` hooks run in ascending `priority` (default `0`), with registration order for ties — so all-default registrations keep today’s order. The same sporks, the same hooks, and the same step count replay to the same trace. Ordinary `run` / `advance` still work; prefer `step` when you want the tick counter and hook phase.

`set_dt(dur)` (or assigning `.dt`) retunes the fixed quantum for later `step` / `frame` ticks — junnu retunes mid-chase; Laddu’s hook count matches the new `dt`. Keeps the frame accumulator residual (so leftover `>=` the new `dt` still drains on the next `frame`; `alpha` may briefly be `>= 1`). Rejects non-positive `dt`. Same shred/re-entry guards as `reset` / `pause` / `clear_hooks`.

### Accumulator frame (update + render)

When the outer loop feeds variable logical slices (still `Dur`, never wall sleep), use `frame(elapsed)`: bank time in an accumulator, drain fixed updates, then fire `on_render` once with interpolation `alpha = accumulator / dt`.

```python
sim = SimClock(second / 60)

@sim.on_update
def junnu_physics():
    # fixed dt; same phase as on_step; default priority 0
    pass

@sim.on_update(priority=10)
def laddu_hud_prep():
    # higher priority runs after junnu within the update phase
    pass

@sim.on_render
def laddu_draw():
    blend = sim.alpha          # usually Fraction in [0, 1)
    leftover = sim.accumulator

sim.frame(sim.dt / 2)          # 0 updates, render with alpha 1/2
sim.frame(sim.dt + sim.dt / 2)  # 1 update, leftover alpha 1/2
```

`max_steps` caps substeps per frame; leftover duration stays in the accumulator so a later `frame` can catch up. Bare `step` does not touch the accumulator or call render hooks. Render hooks use the same ascending-`priority` / registration-order rules.

`pause()` / `resume()` (and `paused`) freeze `step` / `frame` / `run_ticks` as no-ops — junnu freezes the chase while Laddu inspects `alpha`. `timescale` (default `1.0`, `>= 0`) scales only `frame` (`elapsed * timescale`); `step` ignores it; `timescale == 0` freezes `frame` like pause; `paused` wins over timescale. Same shred/re-entry guards as `reset`.

`reset()` returns the sim to the origin (`now` / `tick` / accumulator cleared) for a replay loop: hooks stay registered; pending shreds are cancelled via the `unspork` path; pause/timescale/`dt` are left unchanged. Use `clear_hooks()` or `off_step` / `off_render` to drop registrations (silent no-op if a callable is missing; same shred/re-entry guards as `reset`). `lerp(a, b)` (or `sim.lerp`) blends with the current `alpha` when `t` is omitted — handy inside `on_render`. Full guide: [torq-sim.md](./torq-sim.md).

## What the Python core promises

Logical time here is sample-accurate and deterministic. The same spork order and the same yielded durations produce the same wake order on every run.

A Python thread that advances `now` still shares the GIL with the rest of the process, and the garbage collector can pause it for an unbounded interval. Those pauses leave logical `now` unchanged and miss wall-clock deadlines. The package does not talk to an audio device in this timing-only layer.

## A native timing thread

Keeping the scheduler in Python is the semantics proof. A C or C++ core is how you would put the same semantics on an audio callback. It does not replace `Time`, `Dur`, or the wake-order rule.

Practical sample-accurate audio is achievable when a native thread owns `now` and the shred and unit-generator scheduler, releases the GIL, and never calls back into Python. That thread does not allocate, does not take a lock that can block, and does not run a garbage collector. Python stays the authoring side and only enqueues control events on a lock-free queue. That pattern is shared with some peer audio systems (see [compare.md](./compare.md)).

Strict hard real-time is still an operating-system property. A normal desktop kernel can preempt any C++ thread. Meeting a deadline also needs `mlockall`, a real-time scheduling policy, and a callback that does not take a page fault.

Either way, the language semantics stay the ones in this document: `Time` and `Dur`, shreds that yield a duration, and a deterministic wake order.

## C++ extension

`torq/native/vm.cpp` builds to `torq._vm` via setuptools (`TORQ_NATIVE=1 pip install 'torqpy[native]'`) or the in-place `build_vm.sh` helper. The extension owns the sample counter `now` and the shred wake queue. Wakes are integer sample counts. `spork` assigns a creation id and queues that shred at the current sample. `yield_dur` reschedules it. When two shreds share a wake sample, the smaller creation id runs first. A zero-sample yield is placed after the shreds already waiting at that sample. `pop` returns the next id and the sample `now` has moved to, or nothing if the queue is idle or the next wake is past an until-sample.

Python keeps the generators, `Time`, and `Dur`. `NativeClock` in `torq/native_clock.py` calls `spork`, `pop`, `yield_dur`, and `now_samples`, then runs the generator itself. The extension does not call back into Python, does not open an audio device, and does not sleep. It is invoked on the Python thread. It is not the audio callback described above; that callback would run this same queue without entering Python.

A duration must be an integer number of samples at the clock's rate. At 48000 Hz, `second` and `500 * ms` are exact. A duration that falls between samples, such as `ms` at 44100 Hz, is rejected here. The pure Python `Clock` still keeps that value as a rational.

Build from the repo root:

```bash
TORQ_NATIVE=1 pip install -e '.[native]'   # preferred (builds _vm + _audio)
bash torq/native/build_vm.sh               # in-place _vm only
```

## Lab timing

Timed stimuli, DAQ acquisition windows, and experiment protocols schedule on the same logical clock — see [torq-lab.md](./torq-lab.md). `Protocol.plan()` is a deterministic offline timeline; `StimulusDriver` / `DAQDevice` (and recording stubs) stay optional.

## Audio (v2)

UGens, offline render, and timed parameter changes are documented in [torq-audio.md](./torq-audio.md). The timing API in this document stays the language layer.
