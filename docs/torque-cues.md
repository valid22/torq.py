# torq.py MIDI / DMX cues

Cue schedules stamp MIDI and DMX events on **torq.py’s logical clock**. Shreds call the cue API at musical `now`; `yield` / `await (~d)` advance that clock. Offline, `events()` is a deterministic list. Live, an optional backend (stub or `mido`) receives each stamp.

Peers that talk MIDI/DMX over wall time are a different job — see [compare.md](./compare.md).

## Import

```python
from torque import Clock, ms, second, spork
from torque.cues import CueSchedule, StubBackend, MidoBackend, has_mido
```

## Offline phrase

junnu lays down a short MIDI line and a DMX bump; Laddu only cares that the list comes back the same every run:

```python
clock = Clock()
cues = CueSchedule(clock)

def junnu_phrase():
    cues.note_on(0, 60, 100)     # channel 0–15, note/velocity 0–127
    yield 250 * ms
    cues.note_off(0, 60)
    cues.cc(0, 1, 64)            # mod wheel
    yield 250 * ms
    cues.dmx(1, {1: 255, 2: 128})  # universe, channel→value (1–512 → 0–255)
    yield second

clock.spork(junnu_phrase())
clock.run()

for event in cues.events():
    print(event.time, event.kind)
# deterministic: note_on @ 0, note_off+cc @ 0.25s, dmx @ 0.5s
```

`CueEvent` fields depend on kind:

| Kind | Fields |
| --- | --- |
| `note_on` / `note_off` | `channel`, `note`, `velocity` |
| `cc` | `channel`, `controller`, `value` |
| `dmx` | `universe`, `channels` (sorted `(address, value)` pairs) |

`events()` sorts by logical time, then insertion index. Two shreds at the same wake stamp in creation order (junnu before Laddu if junnu was sporked first).

## Live stub

Dry-run without hardware:

```python
stub = StubBackend()
cues = CueSchedule(clock, backend=stub)
# …spork + run…
assert stub.sent[0] == ("note_on", 0, 60, 100)
```

Swap backends later with `cues.backend = StubBackend()`.

## Optional `mido`

When `mido` is installed (`pip install mido`), `has_mido()` is true and `MidoBackend` can open a MIDI output port. DMX is not sent through MIDI ports (no-op on that backend). Offline lists still work with no `mido`.

```python
if has_mido():
    cues.backend = MidoBackend()          # default output
    # or MidoBackend(port_name="My Port")
```

## Async shreds

Same stamps; async spelling uses `await (~d)`:

```python
async def laddu_blink():
    cues.dmx(2, {5: 255})
    await (~(200 * ms))
    cues.dmx(2, {5: 0})

with clock:
    spork(laddu_blink)
clock.run()
```

## Bound vs current clock

- `CueSchedule(clock)` always reads that clock’s `now`.
- `CueSchedule()` uses the current clock (`with clock:` / inside a shred).

## See also

- [api.md](./api.md) — public surface
- [torque-examples.md](./torque-examples.md) — timing snippets
- [strongly-timed-python.md](./strongly-timed-python.md) — clock semantics
