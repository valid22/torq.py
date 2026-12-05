# Sim ticks — fixed `dt`, frames, `set_dt`, pause, timescale, reset, clear hooks, lerp

## Use case: pause a game loop

junnu freezes the chase mid-frame so Laddu can inspect the last drawn
`alpha`. While paused, `frame` and `step` are no-ops — resume and the
fixed-timestep loop continues from the same tick:

```python
from torq import SimClock, second, spork, now

sim = SimClock(second / 60)
log = []

def junnu_chase():
    while True:
        log.append(("junnu", sim.now, sim.tick))
        yield sim.dt

@sim.on_update
def physics():
    log.append(("update", sim.tick))

@sim.on_render
def laddu_draw():
    log.append(("draw", float(sim.alpha)))

with sim:
    spork(junnu_chase)

sim.frame(sim.dt)          # one fixed update + render
sim.pause()                # freeze the chase
sim.frame(sim.dt)          # no-op; Laddu still sees the frozen alpha
sim.step(3)                # also no-op while paused
assert sim.tick == 1 and sim.paused
sim.resume()
sim.frame(sim.dt)          # chase runs again
assert sim.tick == 2
```

`SimClock` is Torque’s fixed-timestep clock for games and animation-style
loops on the same logical timeline as shreds. No wall sleep: `step` and
`frame` advance rational `Time` / `Dur` only.

## Imports

```python
from torq import SimClock, Dur, Time, second, ms, spork, now, lerp
```

## Mental model

| Piece | Role |
| --- | --- |
| `SimClock(dt)` | Fixed positive `Dur` timestep |
| `set_dt(dur)` / `.dt = …` | Retune the fixed quantum; keeps accumulator residual |
| `step(n)` / `run_ticks(n)` | Advance `n` fixed ticks (shreds, then update hooks) |
| `frame(elapsed)` | Accumulator: bank `elapsed * timescale`, drain updates, then one render with `alpha` |
| `pause()` / `resume()` / `paused` | Freeze `step` / `frame` / `run_ticks` as no-ops |
| `timescale` | Scale `frame` only (default `1.0`, `>= 0`); `step` ignores it |
| `on_step` / `on_update` | Fixed-update hooks (aliases; ascending `priority`, default `0`) |
| `on_render` | Once per `frame` after updates (not on bare `step`; same priority rules) |
| `clear_hooks` / `off_step` / `off_render` | Drop all or one hook; silent no-op if missing |
| `accumulator` / `alpha` | Leftover `Dur` and blend factor (usually `[0, 1)`) |
| `reset()` | Back to origin for a replay loop; hooks stay; pending shreds cancelled (gen workers stop); pause/timescale/`dt` unchanged |
| `lerp(a, b, t=None)` | `a + (b - a) * t`; omit `t` to use current `alpha` |

At each fixed boundary: shreds due at that `now` run first (creation order),
then update hooks in ascending `priority` (default `0`), with registration
order for ties. Same sporks, same hooks, same `step` / `frame` sequence →
same replay.

## `step` — fixed ticks

Laddu wants 60 logical ticks a second. junnu’s shred wakes on the same clock;
the step hook runs after shreds at each boundary.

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
# now == 3 * dt, tick == 3
```

Each `step` advances `now` by the current `dt`. With a constant `dt` from
the origin, `now` stays `tick * dt`, so timing does not accumulate error.
Prefer `step` when you want the tick counter and hook phase; ordinary
`run` / `advance` still work.

## `set_dt` — retune the fixed quantum

junnu retunes tick size mid-chase; Laddu’s hook count matches the new `dt`.
`set_dt(dur)` (or `sim.dt = dur`) changes the fixed integrator step used by
later `step` / `frame` ticks. Non-positive `dt` is rejected. The frame
accumulator residual is **kept** (not cleared): if leftover time is already
`>=` the new `dt`, the next `frame` can still drain ticks, and `alpha` may
briefly be `>= 1` until then. Same shred / re-entry guards as `reset` /
`pause` / `clear_hooks`. `reset()` leaves `dt` unchanged.

```python
sim = SimClock(100 * ms)
log = []

@sim.on_update
def laddu_count():
    log.append((sim.tick, sim.dt))

sim.step(1)                 # now += 100ms
sim.set_dt(50 * ms)         # junnu retunes mid-chase
sim.step(1)                 # now += 50ms; Laddu sees the new quantum
assert sim.now == Time(0) + 150 * ms
assert log == [(1, 100 * ms), (2, 50 * ms)]

sim2 = SimClock(100 * ms)
sim2.frame(75 * ms)         # no tick yet; residual 75ms
sim2.set_dt(50 * ms)        # keep residual; next frame can still tick
assert sim2.frame(0 * ms) == 1
assert sim2.accumulator == 25 * ms
```

## `frame` — update + render

junnu’s physics runs on fixed `dt`; Laddu draws once per outer `frame` using
`alpha` for interpolation.

```python
sim = SimClock(second / 60)

@sim.on_update
def junnu_physics():
    # fixed dt; same phase as on_step
    pass

@sim.on_render
def laddu_draw():
    blend = sim.alpha          # usually Fraction in [0, 1)
    leftover = sim.accumulator

sim.frame(sim.dt / 2)          # 0 updates, render with alpha 1/2
sim.frame(sim.dt + sim.dt / 2)  # 1 update, leftover alpha 1/2
```

`frame(elapsed)`:

1. If `paused` or `timescale == 0`: no-op (`now` / tick / accumulator
   unchanged; hooks skipped).
2. Add non-negative `elapsed * timescale` to the accumulator.
3. While `accumulator >= dt` (and under optional `max_steps`): one fixed tick,
   subtract `dt`.
4. Fire `on_render` once with leftover `alpha = accumulator / dt`.

`max_steps` caps substeps per frame; leftover duration stays in the
accumulator so a later `frame` can catch up. Bare `step` does not touch the
accumulator or call render hooks, and ignores `timescale`.

## Hook priorities

Within each phase (`on_step` / `on_update`, and separately `on_render`), hooks
dispatch in **ascending `priority`** (default `0`), then **registration order**
for ties. All-default registrations keep today’s order. `off_*` /
`clear_hooks` stay identity-based and unchanged in meaning.

junnu’s physics stays at `priority=0`; Laddu’s HUD render prep runs later at a
higher priority so the draw list is ready after the scene.

```python
sim = SimClock(second / 60)
log = []

@sim.on_update
def junnu_physics():
    log.append("junnu")

@sim.on_update(priority=10)
def laddu_hud_prep():
    log.append("laddu")

sim.step(1)
assert log == ["junnu", "laddu"]

@sim.on_render
def scene():
    pass

@sim.on_render(priority=5)
def laddu_hud():
    pass

sim.frame(0 * second)   # scene, then laddu_hud
```

## `pause` / `timescale` — freeze or scale advancement

junnu freezes the chase while Laddu inspects `alpha`. While paused,
`step` / `frame` / `run_ticks` leave `now`, tick, accumulator, and hooks
unchanged (return `0`). `resume()` (or `paused = False`) restores normal
advancement. `paused` wins over `timescale`.

`timescale` (float, default `1.0`, must be `>= 0`) scales only `frame`:
`frame(elapsed)` banks `elapsed * timescale`. `timescale = 2.0` doubles
ticks per wall/logical elapsed; `timescale = 0` freezes `frame` like pause
while `step` still advances. Same shred / re-entry guards as `reset`.

```python
sim = SimClock(second / 60)

@sim.on_update
def junnu_physics():
    pass

@sim.on_render
def laddu_draw():
    blend = sim.alpha

sim.frame(sim.dt)          # one update
sim.pause()                # junnu freezes the chase
sim.frame(sim.dt)          # no-op; Laddu still sees the frozen alpha
sim.step(3)                # also no-op while paused
sim.resume()
sim.timescale = 2.0
sim.frame(sim.dt)          # two fixed ticks
```

## `reset` — replay without a new clock

After a run, `reset()` returns the sim to the origin: `now == Time(0)`,
`tick == 0`, `accumulator == Dur(0)`, `alpha == 0`. Pending shreds are
cancelled the same way as `unspork` (gen workers stop; empty queue).
Registered update/render hooks **remain** so the same loop can replay.
`paused`, `timescale`, and `dt` are left unchanged.

```python
sim = SimClock(second / 60)
traces = []

@sim.on_update
def junnu_physics():
    traces.append(("u", sim.tick))

@sim.on_render
def laddu_draw():
    traces.append(("r", sim.alpha))

sim.frame(sim.dt + sim.dt / 2)
sim.reset()
traces.clear()
sim.frame(sim.dt + sim.dt / 2)   # same cadence → same trace shape
```

Cannot reset from inside a shred, or while `step` / `frame` / `run` is
already driving the clock.

## `clear_hooks` / `off_*` — drop registrations

`reset()` keeps hooks so a replay loop can reuse them. When a scene is done,
drop them without constructing a new `SimClock`:

- `clear_hooks(*, update=True, render=True)` — clear update and/or render lists.
- `off_step(fn)` / `off_update(fn)` — remove one fixed-update callable.
- `off_render(fn)` — remove one render callable.

Missing callables are a silent no-op (same guard family as `reset`: illegal
from a shred or while `step` / `frame` / `run` is driving).

```python
sim = SimClock(second / 60)

@sim.on_update
def junnu_physics():
    pass

@sim.on_render
def laddu_draw():
    pass

sim.frame(sim.dt)
# Laddu unsubscribes draw before a second scene.
sim.off_render(laddu_draw)
sim.clear_hooks()          # drop whatever remains
sim.reset()                # clean origin + empty hook lists
```

## `lerp` — blend with `alpha`

`lerp(a, b, t=None)` is `a + (b - a) * t`. Omit `t` to read the current
`SimClock.alpha` (works inside `on_render` under `with sim:` / while the sim
clock is pushed). `sim.lerp(...)` is the same math on that instance.

```python
sim = SimClock(second)

@sim.on_render
def laddu_draw():
    # junnu was at 0 last update; will be at 10 next — Laddu draws in between
    x = lerp(0, 10)          # uses sim.alpha
    y = sim.lerp(100, 200)

with sim:
    sim.frame(sim.dt / 2)    # alpha 1/2 → x == 5, y == 150
```

Pass an explicit `t` anytime (no current clock required):
`lerp(0, 8, 0.5) == 4.0`.

## Shared patching on `SimClock`

`SimClock` is a bind target for `@` / `.on(...)`. junnu sketches a pose →
cutoff flow and a collision fan-out while the fixed-timestep loop runs:

```python
from torq import Node, SimClock, second, spork, now

sim = SimClock(second / 60)

pose = Node("bot.pose")
(pose @ sim).to(Node("synth.cutoff"))       # or pose.on(sim) >> …

hit = Node("collision")
hit.on(sim).send(Node("click"), Node("midi60"), Node("hits"))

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

## `%` — tick / step grid quantize

Sim-only sugar: quantize a patch event/stream onto every `n`th fixed tick.
Right-hand side must be a `TickGrid` from `tick(n)` or `sim.grid(n)` — not a
bare `int` / `Dur`, and not lab sample windows. Parenthesize mixes with `@`.

```python
from torq import Node, SimClock, second, tick

sim = SimClock(second / 60)
impulse = Node("bot.impulse")
throttled = impulse % tick(4)       # same as impulse % sim.grid(4)
# (impulse @ sim) % tick(4)         # bind first, then quantize

log = []

@sim.on_step
def laddu():
    if throttled.due(sim):          # True at tick 4, 8, 12, …
        log.append(sim.tick)
        throttled.fire(Node("sfx"), sim)

sim.step(12)
# log == [4, 8, 12]
# throttled.snap_tick(sim) == 12; snap_time uses constant dt from origin
```

`.tick` remains the completed-step counter; `.grid(n)` is the factory (the
draft’s `sim.tick(n)` spelling without colliding with that property).
Structural `.to` / `>>` / `.send` still delegate to the source — gate with
`.due` / `.fire`.

## See also

- [api.md](./api.md) — `SimClock` / `lerp` / shared operators / `tick` / `Quantized`
- [strongly-timed-python.md](./strongly-timed-python.md) — timing semantics
- [torq-examples.md](./torq-examples.md) — copy-paste snippets
- `torq/examples.py` — `run_sim_ticks` / `run_sim_frames` / `run_sim_grid` / `run_shared_patching`
