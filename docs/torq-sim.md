# Sim ticks — fixed `dt`, frames, reset, clear hooks, lerp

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
| `step(n)` / `run_ticks(n)` | Advance `n` fixed ticks (shreds, then update hooks) |
| `frame(elapsed)` | Accumulator: drain updates, then one render with `alpha` |
| `on_step` / `on_update` | Fixed-update hooks (aliases; registration order) |
| `on_render` | Once per `frame` after updates (not on bare `step`) |
| `clear_hooks` / `off_step` / `off_render` | Drop all or one hook; silent no-op if missing |
| `accumulator` / `alpha` | Leftover `Dur` and blend factor in `[0, 1)` |
| `reset()` | Back to origin for a replay loop; hooks stay, shreds clear |
| `lerp(a, b, t=None)` | `a + (b - a) * t`; omit `t` to use current `alpha` |

At each fixed boundary: shreds due at that `now` run first (creation order),
then update hooks (registration order). Same sporks, same hooks, same
`step` / `frame` sequence → same replay.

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

`step(n)` drives `now` to `(tick + n) * dt` from the origin, so timing does
not accumulate error. Prefer `step` when you want the tick counter and hook
phase; ordinary `run` / `advance` still work.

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
    blend = sim.alpha          # Fraction in [0, 1)
    leftover = sim.accumulator

sim.frame(sim.dt / 2)          # 0 updates, render with alpha 1/2
sim.frame(sim.dt + sim.dt / 2)  # 1 update, leftover alpha 1/2
```

`frame(elapsed)`:

1. Add non-negative `elapsed` to the accumulator.
2. While `accumulator >= dt` (and under optional `max_steps`): one fixed tick,
   subtract `dt`.
3. Fire `on_render` once with leftover `alpha = accumulator / dt`.

`max_steps` caps substeps per frame; leftover duration stays in the
accumulator so a later `frame` can catch up. Bare `step` does not touch the
accumulator or call render hooks.

## `reset` — replay without a new clock

After a run, `reset()` returns the sim to the origin: `now == Time(0)`,
`tick == 0`, `accumulator == Dur(0)`, `alpha == 0`. Pending shreds are
dropped (empty queue, like a fresh clock). Registered update/render hooks
**remain** so the same loop can replay.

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

## See also

- [api.md](./api.md) — `SimClock` / `lerp` table
- [strongly-timed-python.md](./strongly-timed-python.md) — timing semantics
- [torq-examples.md](./torq-examples.md) — copy-paste snippets
- `torq/examples.py` — `run_sim_ticks` / `run_sim_frames`
