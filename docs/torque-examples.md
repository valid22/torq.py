# torq.py examples

Copy-paste snippets for strongly timed Python. Full design: [strongly-timed-python.md](./strongly-timed-python.md). Runnable helpers live in `torque/examples.py`.

Import once:

```python
from torque import (
    Clock, Time, Dur, Wait,
    second, ms, samp, minute,
    spork, now, wait, until, every, at, shred, Pat, p,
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

Async form:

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
def tick():
    hits.append(now())
    yield ~second
    hits.append(now())

with clock:
    +tick                       # same as spork(tick)
clock.run()
```

Calling `tick()` still runs the function (returns a generator or coroutine as usual).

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

## Operators cheat sheet

| Spelling | Meaning |
| --- | --- |
| `yield ~d` / `await (~d)` | wait duration `d` (`Wait` token) |
| `yield from wait(d)` | same wait, generator helper |
| `t ^ d` | `t + d` → `Time` |
| `p["x-x-", step]` / `Pat(...)` | step pattern |
| `+fn` after `@shred` | spork on current clock |
| `spork(fn)` | spork gen or async; no decorator needed |

## Run until / advance

```python
clock = Clock()
clock.spork(junnu_metro())
clock.run(until=clock.now + 4 * second)
# or from outside a shred:
clock.advance(second)
```

## Lab protocol — stimulus inside a DAQ window

junnu opens a 100 ms mic window; Laddu’s meow is the timed stimulus inside it. Full guide: [torque-lab.md](./torque-lab.md).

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
