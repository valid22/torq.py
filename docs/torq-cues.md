# torq.py MIDI / DMX cues

## Use case: export a phrase to MIDI

junnu stamps a short MIDI phrase on the logical clock; Laddu’s DMX bump rides along for the live show but is skipped when the same schedule becomes a Standard MIDI File:

```python
from torq import Clock, ms, second, spork
from torq.cues import CueSchedule, has_mido

clock = Clock()
cues = CueSchedule(clock)

def junnu_phrase():
    cues.program_change(0, 12)
    cues.pitch_bend(0, 8192)     # center
    cues.note_on(0, 60, 100)
    yield 250 * ms
    cues.pitch_bend(0, 9000)
    cues.aftertouch(0, 72)
    cues.poly_aftertouch(0, 60, 88)  # junnu presses that single key
    cues.sysex(bytes([0x43, 0x12, 0x00]))  # tiny manufacturer dump
    yield 250 * ms
    cues.note_off(0, 60)
    cues.cc(0, 1, 64)
    yield 250 * ms
    cues.dmx(1, {1: 255, 2: 128})  # lighting — omitted from SMF
    yield second

with clock:
    spork(junnu_phrase)
clock.run()

for event in cues.events():
    print(event.time, event.kind)

if has_mido():
    skipped = cues.save_midi("junnu.mid")  # MIDI kinds only; skipped == 1 (DMX)
    mid, n = cues.to_midi(return_skipped=True)
    assert n == skipped
```

Cue schedules stamp MIDI and DMX events on **torq.py’s logical clock**. Shreds call the cue API at musical `now`; `yield` / `await (~d)` advance that clock. Offline, `events()` is a deterministic list; `to_midi` / `save_midi` export stamped MIDI kinds to a Standard MIDI File when optional `mido` is installed. Live, an optional backend (stub frames, `mido`, or a composite of both) receives each stamp.

Peers that talk MIDI/DMX over wall time are a different job — see [compare.md](./compare.md).

## Import

```python
from torq import Clock, ms, second, spork
from torq.cues import (
    CueSchedule, StubBackend, MidoBackend, CompositeBackend, has_mido,
    midi, dmx, ch, u, note,  # lane tags + builders
)
```

## Lane tags (`|`) — channel / universe only

MIDI/DMX extra: tag a cue with a lane, then hand it to a `CueSchedule` with
`>>` / `.to(...)`. **Not** a general typed handoff (that stays `.to` on shared
`Flow` / `Node`). Parenthesize mixes with `>>` — `|` is looser than `>>`.

junnu builds a note, tags channel 2, and stamps; Laddu’s wash hits universe 1:

```python
from torq import Clock, ms, second, spork
from torq.cues import CueSchedule, midi, dmx, ch

clock = Clock()
cues = CueSchedule(clock)

def junnu_lanes():
    (midi.note(48, velocity=96) | midi.ch(2)) >> cues
    (midi.cc(74, 64) | ch(2)) >> cues          # ch is also a free function
    yield 250 * ms
    (dmx.cue({1: 255, 2: 128}) | dmx.u(1)) >> cues
    yield second

with clock:
    spork(junnu_lanes)
clock.run()
# note_on/cc on channel 2 @ 0; dmx universe 1 @ 0.25s
```

| Form | Meaning |
| --- | --- |
| `midi.ch(n)` / `ch(n)` | MIDI channel lane `0–15` |
| `dmx.u(n)` / `u(n)` | DMX universe lane |
| `midi.note` / `note_off` / `cc` / … | Untagged MIDI builders (then `\| ch`) |
| `dmx.cue({ch: val, …})` | Untagged DMX map (then `\| u`) |
| `(cue \| lane) >> schedule` | Stamp onto `CueSchedule` at logical `now` |

Untagged cues raise if you `>>` a schedule without a lane. Wrong-domain lanes
(`note \| u(1)`, `dmx.cue(…) \| ch(0)`) and plain `int \| ch(n)` raise
`TypeError` — never silent bitwise OR.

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
    cues.aftertouch(0, 72)       # channel pressure 0–127 (alias: channel_pressure)
    cues.poly_aftertouch(0, 60, 88)  # per-note pressure 0–127 (alias: polyphonic_aftertouch)
    cues.sysex(bytes([0x43, 0x12, 0x00]))  # payload without F0/F7; empty rejected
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
# deterministic: program+bend+note_on @ 0, bend+aftertouch+poly_aftertouch+sysex @ 0.25s, note_off+cc @ 0.5s, dmx @ 0.75s
```

`CueEvent` fields depend on kind:

| Kind | Fields |
| --- | --- |
| `note_on` / `note_off` | `channel`, `note`, `velocity` |
| `cc` | `channel`, `controller`, `value` |
| `program_change` | `channel`, `value` (program 0–127) |
| `pitch_bend` | `channel`, `value` (0–16383; center **8192**) |
| `aftertouch` | `channel`, `value` (channel pressure 0–127; alias API `channel_pressure`) |
| `poly_aftertouch` | `channel`, `note`, `value` (per-note pressure 0–127; alias API `polyphonic_aftertouch`) |
| `sysex` | `data` (non-empty payload bytes without `F0`/`F7`; also accepts a sequence of ints `0–255`) |
| `dmx` | `universe`, `channels` (sorted `(address, value)` pairs) |

`events()` sorts by logical time, then insertion index. Two shreds at the same wake stamp in creation order (junnu before Laddu if junnu was sporked first).

## Offline SMF / MidiFile export

When `mido` is installed (`pip install mido` or `pip install 'torqpy[midi]'`), junnu’s phrase becomes a Standard MIDI File. **DMX is skipped** (lighting is not SMF); `save_midi` returns the skipped count, and `warn_skipped=True` emits a `UserWarning`.

Tick policy (fixed tempo, documented defaults):

```text
ticks = round(seconds * ticks_per_beat * 1_000_000 / tempo)
```

Defaults: `ticks_per_beat=480`, `tempo=500_000` µs/beat (120 BPM). `type=0` (one track) or `type=1` (tempo track + one MIDI track). Pitch bend uses the same absolute→signed mapping as `MidoBackend` (center 8192 → mido `pitch=0`). Channel aftertouch maps to mido `aftertouch`; poly aftertouch maps to mido `polytouch`; sysex maps to mido `Message('sysex', data=…)` with the **inner payload only** (no `F0`/`F7` — mido adds framing). Without `mido`, `to_midi` / `save_midi` raise a clear `ImportError` (same spirit as `MidoBackend`); check `has_mido()` first if you want to gate.

```python
if has_mido():
    mid = cues.to_midi()                 # mido.MidiFile (MIDI kinds only)
    skipped = cues.save_midi("junnu.mid")  # DMX count omitted from the file
    mid, n = cues.to_midi(return_skipped=True)
    assert n == skipped
```

## Live stub (MIDI + DMX frames)

Dry-run without hardware. `StubBackend` logs every dispatch, tracks held notes, and merges DMX into per-universe 512-slot frames (partial updates keep prior levels — junnu bumps channel 1, Laddu later overwrites channel 3, channel 1 stays lit):

```python
stub = StubBackend()
cues = CueSchedule(clock, backend=stub)
# …spork + run…
assert stub.sent[0] == ("program_change", 0, 12)
assert stub.last_program(0) == 12
assert stub.last_bend(0) == 9000
assert stub.last_aftertouch(0) == 72
assert stub.last_poly_aftertouch(0, 60) == 88
assert stub.last_sysex() == bytes([0x43, 0x12, 0x00])  # Laddu sees junnu’s dump
stub.dmx(1, {1: 255})
stub.dmx(1, {3: 40})
assert stub.level(1, 1) == 255 and stub.level(1, 3) == 40
assert len(stub.frame(1)) == 512
stub.blackout(1)   # zeros the universe frame
```

`active_notes()` is the set of `(channel, note)` still held after `note_on` (velocity 0 or `note_off` / CC 123 clears them). `last_program(ch)` / `last_bend(ch)` / `last_aftertouch(ch)` remember the most recent program, bend, or channel pressure for that channel (`None` if never set). `last_poly_aftertouch(ch, note)` remembers the most recent per-note pressure for that key. `last_sysex()` remembers the most recent sysex payload (`None` if never set).

Swap backends later with `cues.backend = StubBackend()`.

## Optional `mido`

When `mido` is installed (`pip install mido` / `torqpy[midi]`, plus a mido I/O backend such as `python-rtmidi` for real ports), `has_mido()` is true: `MidoBackend` opens a MIDI output, and `to_midi` / `save_midi` build SMF. DMX is not sent through MIDI ports (no-op — pair with `StubBackend` via `CompositeBackend`) and is omitted from SMF export. Offline `events()` still works with no `mido`.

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

## Shared patching alongside cues

`CueSchedule` stamps MIDI/DMX; lightweight `Node` sketches use the shared
operators when junnu wants an onset graph that fans out before the stamps.
Same clock for both:

```python
from torq import Clock, Node, ms, second, spork
from torq.cues import CueSchedule

clock = Clock()
cues = CueSchedule(clock)

kick = Node("kick")
midi_note = Node("midi.note36")
dmx_flash = Node("dmx.strobe")
(kick @ clock).send(midi_note, dmx_flash)   # sketch the fan-out
# kick.on(clock).to(midi_note)              # one-hop form

def junnu_phrase():
    cues.note_on(0, 36, 100)                # real stamp at logical now
    cues.dmx(1, {1: 255})
    yield 250 * ms
    cues.note_off(0, 36)
    yield second

with clock:
    spork(junnu_phrase)
clock.run()
events = cues.events()
```

## See also

- [api.md](./api.md) — public surface (includes shared operators)
- [torq-examples.md](./torq-examples.md) — timing + patching snippets
- [strongly-timed-python.md](./strongly-timed-python.md) — clock semantics
