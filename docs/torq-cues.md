# torq.py MIDI / DMX cues

Cue schedules stamp MIDI and DMX events on **torq.py’s logical clock**. Shreds call the cue API at musical `now`; `yield` / `await (~d)` advance that clock. Offline, `events()` is a deterministic list. Live, an optional backend (stub frames, `mido`, or a composite of both) receives each stamp.

Peers that talk MIDI/DMX over wall time are a different job — see [compare.md](./compare.md).

## Import

```python
from torq import Clock, ms, second, spork
from torq.cues import (
    CueSchedule, StubBackend, MidoBackend, CompositeBackend, has_mido,
)
```

## Offline phrase

junnu picks a program, centers the bend wheel, then lays notes and a DMX bump; Laddu only cares that the list comes back the same every run:

```python
clock = Clock()
cues = CueSchedule(clock)

def junnu_phrase():
    cues.program_change(0, 12)   # program 0–127
    cues.pitch_bend(0, 8192)     # absolute bend 0–16383; center 8192
    cues.note_on(0, 60, 100)     # channel 0–15, note/velocity 0–127
    yield 250 * ms
    cues.pitch_bend(0, 9000)     # slight bend up while held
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
# deterministic: program+bend+note_on @ 0, bend @ 0.25s, note_off+cc @ 0.5s, dmx @ 0.75s
```

`CueEvent` fields depend on kind:

| Kind | Fields |
| --- | --- |
| `note_on` / `note_off` | `channel`, `note`, `velocity` |
| `cc` | `channel`, `controller`, `value` |
| `program_change` | `channel`, `value` (program 0–127) |
| `pitch_bend` | `channel`, `value` (0–16383; center **8192**) |
| `dmx` | `universe`, `channels` (sorted `(address, value)` pairs) |

`events()` sorts by logical time, then insertion index. Two shreds at the same wake stamp in creation order (junnu before Laddu if junnu was sporked first).

## Live stub (MIDI + DMX frames)

Dry-run without hardware. `StubBackend` logs every dispatch, tracks held notes, and merges DMX into per-universe 512-slot frames (partial updates keep prior levels — junnu bumps channel 1, Laddu later overwrites channel 3, channel 1 stays lit):

```python
stub = StubBackend()
cues = CueSchedule(clock, backend=stub)
# …spork + run…
assert stub.sent[0] == ("program_change", 0, 12)
assert stub.last_program(0) == 12
assert stub.last_bend(0) == 9000
stub.dmx(1, {1: 255})
stub.dmx(1, {3: 40})
assert stub.level(1, 1) == 255 and stub.level(1, 3) == 40
assert len(stub.frame(1)) == 512
stub.blackout(1)   # zeros the universe frame
```

`active_notes()` is the set of `(channel, note)` still held after `note_on` (velocity 0 or `note_off` / CC 123 clears them). `last_program(ch)` / `last_bend(ch)` remember the most recent program or bend for that channel (`None` if never set).

Swap backends later with `cues.backend = StubBackend()`.

## Optional `mido`

When `mido` is installed (`pip install mido`, plus a mido I/O backend such as `python-rtmidi` for real ports), `has_mido()` is true and `MidoBackend` opens a MIDI output. DMX is not sent through MIDI ports (no-op — pair with `StubBackend` via `CompositeBackend`). Offline lists still work with no `mido`.

```python
if has_mido():
    print(MidoBackend.list_outputs())     # [] if no backend / ports
    with MidoBackend(port_name="My Port", record=True) as midi:
        cues.backend = midi
        # … or MidoBackend(virtual=True) for a virtual port
        # midi.panic()  # CC 123 all channels + note_off for tracked notes
```

`record=True` appends sent `mido.Message` objects to `midi.sent`. Context manager / `.close()` only closes ports this backend opened.

## Composite live sinks

Fan out one stamp to several backends (MIDI out + DMX frame stub):

```python
midi = MidoBackend(port=existing_port) if has_mido() else StubBackend()
dmx = StubBackend()
cues.backend = CompositeBackend(midi, dmx)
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
- [torq-examples.md](./torq-examples.md) — timing snippets
- [strongly-timed-python.md](./strongly-timed-python.md) — clock semantics
