# torq.py public API

| | |
| --- | --- |
| Brand | **torq.py** |
| PyPI | `pip install torqpy` |
| Import | `import torq` / `from torq.cues` / `from torq.lab` / `from torq.audio` |

**Multi-domain strongly timed library** on one logical clock. Importable package: `torq` (core timing, `SimClock`, lab re-exports), `torq.cues` (MIDI/DMX schedules), `torq.lab` (protocols), and `torq.audio` (graph). Built native extensions: `torq._vm` (optional native clock), `torq._audio` (UGens / STK / PortAudio).

## `torq` — timing

```python
from torq import (
    Clock, SimClock, Shred, ShredGroup, Join, GroupJoin, lerp,
    Shared, SharedValue, SharedEvent, SharedWait,
    Time, Dur, Wait,
    second, ms, samp, minute,
    spork, shreds, now, wait, until, every, at,
    Pat, p, shred, ShredFn, ShredCall,
    Flow, Node, Bound, TickGrid, Quantized, tick,
    is_bind_target, as_bind_target, is_tick_grid, as_tick_grid,
    current_clock,
    Protocol, Session, TrialResult, Stimulus, Window, Timeline, TimelineEvent,
    StimulusDriver, DAQDevice, SampleRecord,
    StubDriver, StubDAQ, dumps_timeline, loads_timeline, dumps_session_csv,
    Sensor, Metric, LabEngine, sensor, metric,
)
```

### Types

| Symbol | Role |
| --- | --- |
| `Time` | Logical instant (rational seconds) |
| `Dur` | Duration (rational seconds) |
| `Wait` | Awaitable wait token from `~dur` / invert |
| `second`, `ms`, `minute` | Module-level durations |
| `samp` | One sample at 48000 Hz (use `clock.samp` for other rates) |

Legal arithmetic: `time±dur`, `time−time→dur`, `dur±dur`, `dur*number`, `dur/dur→Fraction`. Illegal mixes raise `TypeError`.

### `Clock`

| Member | Meaning |
| --- | --- |
| `Clock(sample_rate=48000)` | Logical scheduler |
| `.now` | Current `Time` |
| `.samp` / `.second` / `.ms` / `.minute` | Rate-aware units |
| `.spork(gen_or_async)` | Start a shred (creation order = tie-break); returns `Shred` |
| `yield` / `await` sporkable | Inside a live shred: same accept rules as `.spork`; expression result is the `Shred` (no time advance). `Dur` / `Wait` / `~d` still wait |
| `.run()` / `.run(until=Time)` | Drain shreds |
| `.advance(dur)` | Move `now` forward, run due shreds |
| `.next_wake` | Next scheduled wake or `None` |
| context manager | Binds module `spork` / `now` via contextvars |

### `Shred`

Returned by `Clock.spork` / module `spork`. Body exceptions **fail-fast**: the current `run` / `advance` / sim tick drive aborts after recording the failure.

| Member | Meaning |
| --- | --- |
| `.index` | Creation order (same-wake tie-break) |
| `.kind` | `"gen"` or `"async"` |
| `.mode` | Live / `"done"` / `"error"` (and internal yield/advance/async states) |
| `.exception` | Body exception if the shred failed; else `None` |
| `.done` | True after normal finish or recorded body failure |
| `.failed` | True when `.exception` is set |
| `.join()` | Returns a `Join` token — generators: `yield from s.join()`; async: `await s.join()` |
| `.cancel()` | Same as `clock.unspork(self)` |
| `.cancelled` | True after cancel / unspork |

| `Clock` helper | Meaning |
| --- | --- |
| `.unspork(shred)` | Cancel: remove from wake queue, stop gen worker / close async coro, wake joiners; **does not** clear `SimClock` hooks |
| `.shreds()` | Machine-local `ShredGroup` (also module `shreds()` on the current clock) |
| `.shared()` | Thin `Shared` value/event bus on this clock (also `Shared(clock)`) |

### `Shared` (cross-domain values / events)

Thin typed blackboard + signal bus stamped at logical `now`. Use across audio / MIDI / sim / lab shreds. **Not** a PySim / SimPy capacity `Store` or `Resource` (no slots, no get/put queues, no preemption).

| Member | Meaning |
| --- | --- |
| `Shared(clock)` / `clock.shared()` | Bus bound to one clock |
| `.declare(key, typ)` | Optional `isinstance` gate for later `.set` |
| `.set(key, value)` / `.get` / `.has` / `.stamp` / `.entry` | Latest-wins value + `Time` of last write |
| `.wait(key)` | Park until key exists; if already set, continue now → value |
| `.changed(key)` | Park until the **next** `.set` on key → value |
| `.emit(topic, payload=None)` | Stamp a `SharedEvent` at `now`; wake `.once` waiters |
| `.once(topic)` | Park until next emit → `SharedEvent` |
| `.values()` / `.history()` / `.clear()` | Snapshot; emit log; drop values+log (live waiters stay) |

`yield from bus.wait(...)` / `await bus.once(...)` (and `.changed`) mirror `Join`: same-clock only; `unspork` unregisters waiters; wake is `_schedule_zero` (tail of current `now`).

### `ShredGroup`

Fail-fast machine-local group. Spork with `group.spork(...)`.

| Form | Behavior |
| --- | --- |
| `async with clock.shreds() as g:` | On clean exit, `await g.join()`; on body error, cancel children |
| `with clock.shreds() as g:` | Tracks children; cancels children on exception exit; does **not** join (gens: `yield from g.join()`) |
| `g.join()` | `yield from` / `await` — wait for all children; first failure cancels siblings and re-raises |
| `g.on_step` / `g.on_render` | SimClock-only hooks owned by the group; `off_*` on exit |

Illegal yield / non-`Dur` await raise `TypeError` from the scheduler without setting `.failed`. **Spork sugar:** `s = yield child` (gen/async fn, generator, coroutine, or `@shred` wrapper) and `s = await child` / `await child(...)` (awaitable `@shred` wrappers) return the new `Shred` like `spork`; plain `await inner()` on a bare coroutine still runs inline in the same shred. Explicit `spork` and unary `+` remain. **`Join`**: parks the caller on the logical clock until the target shred finishes; re-raises `target.exception` if it failed; cancelled targets count as done without raising. Same-clock only; cannot join self. No wall-clock wait from outside a shred.

### `SimClock` (fixed-timestep)

Subclass of `Clock` for games / animation-style ticks. Same shred wake order; advances in exact multiples of a fixed `Dur`. Dual update/render cadence via an accumulator (`frame`). Full guide: [torq-sim.md](./torq-sim.md).

| Member | Meaning |
| --- | --- |
| `SimClock(dt, sample_rate=48000)` | `dt` must be a positive `Dur` |
| `.dt` / `.set_dt(dur)` | Fixed timestep; writable — retunes later `step` / `frame` ticks (keeps accumulator residual) |
| `.tick` | Completed steps (with constant `dt`, `now == tick * dt` under `step`) |
| `.grid(n)` | `TickGrid` for `%` quantize (same as `tick(n)`; does not collide with `.tick`) |
| `.accumulator` | Leftover `Dur` toward the next fixed step (`frame` only) |
| `.alpha` | `accumulator / dt` (usually `[0, 1)`; may be `>= 1` after `set_dt`) |
| `.on_step(fn, *, priority=0)` / `@sim.on_step` / `@sim.on_step(priority=…)` | Fixed-update hook; after shreds; ascending `priority`, then registration order |
| `.on_update(fn, *, priority=0)` / `@sim.on_update` | Alias for `on_step` (game-loop naming) |
| `.on_render(fn, *, priority=0)` / `@sim.on_render` | Render hook; once per `frame` after updates (not on bare `step`; same priority rules) |
| `.clear_hooks(*, update=True, render=True)` | Drop update and/or render hook lists |
| `.off_step(fn)` / `.off_update(fn)` | Unregister one update hook; silent no-op if absent |
| `.off_render(fn)` | Unregister one render hook; silent no-op if absent |
| `.paused` / `.pause()` / `.resume()` | Freeze `step` / `frame` / `run_ticks` as no-ops |
| `.timescale` | Scale `frame(elapsed)` only (default `1.0`, `>= 0`); `step` ignores it; `0` freezes `frame` |
| `.step(n=1)` / `.run_ticks(n)` | Advance `n` fixed steps by current `dt` (shreds, then update hooks); no-op while paused |
| `.frame(elapsed, *, max_steps=None)` | Bank `elapsed * timescale`, drain fixed updates, then render once; no-op while paused or `timescale == 0` |
| `.reset()` | Back to origin: `now`/`tick`/accumulator cleared; hooks stay; pending shreds cancelled via `unspork` path; pause/timescale/`dt` unchanged |
| `.lerp(a, b, t=None)` | `a + (b - a) * t`; omit `t` to use this clock’s `alpha` |
| `lerp(a, b, t=None)` | Module helper; omit `t` to use current `SimClock.alpha` |

At each fixed boundary: shreds at that `now` (creation order), then update hooks in ascending `priority` (default `0`), with registration order for ties. Each tick advances `now` by the current `dt`. `frame` banks a non-negative `elapsed * timescale`, runs as many ticks as fit (optionally capped by `max_steps`; leftover stays in the accumulator), then fires render hooks once (same priority rules). `set_dt` / assigning `.dt` retunes the quantum and keeps the accumulator residual (same shred/re-entry guards as `reset` / `pause` / `clear_hooks`; reject non-positive). `paused` freezes `step`/`frame`/`run_ticks`; `paused` wins over `timescale`. Replay-stable for the same sporks, hooks, and `step`/`frame` sequence. Hooks bind the current clock so `now()` / `spork` work. `reset` keeps hooks, pause/timescale, and `dt`; `clear_hooks` / `off_*` drop registrations. No audio required.

### Ergonomics (`torq.ergo` / re-exported)

| Symbol | Meaning |
| --- | --- |
| `spork`, `shreds`, `now` | Context-bound helpers |

| `wait(dur)`, `until(time)` | Suspend helpers |
| `every(dur)`, `at(time)` | Scheduling helpers |
| `~dur` | Wait token (`Wait`); async: `await (~dur)` |
| `time ^ dur` | Time offset sugar |
| `Pat`, `p["x-x-"]` | Pattern helpers |
| `@shred` / `ShredFn` / `ShredCall` | Enables unary `+` / `+fn(...)` and async `await fn` spork sugar — not required for `spork(fn)` or gen `yield fn` |

Shreds may be generators (`yield dur` or `yield ~dur`) or `async def` driven by torq.py (not `asyncio.run`). Inside a shred, `yield <sporkable>` / `await <sporkable>` launches like `spork` and returns the `Shred`.

### Shared patching operators (`torq.ops` / re-exported)

Cross-domain Python-valid shortcuts. One global meaning each. Existing
`with` / `while` / `yield ~d` / `await (~d)` / unary `+` stay unchanged.
Audio extras (`*` gain / `<<` sinks) are on UGens below; MIDI/DMX ships `|`
lane tags (`ch` / `u`) — see the cues section; lab ships `.probe` / `.mark` on
`Sensor` / `Metric`. Sim `%` is the tick/step grid extra (not lab sample windows).

| Form | Meaning |
| --- | --- |
| `a >> b` | Stream / signal / event flow (left-associative) |
| `x @ c` / `x.on(c)` | Bind `x` to clock or engine `c` → `Bound` |
| `x.to(y)` | Explicit one-hop handoff |
| `x.send(y, z, …)` | Explicit fan-out (requires ≥1 target; returns source) |
| `x % tick(n)` / `x % sim.grid(n)` | Sim grid quantize → `Quantized` (RHS must be `TickGrid`) |
| `Flow` | Base class; subclasses implement `.to` |
| `Node(name="")` | Lightweight patch node that records `.outs` |
| `Bound` | Result of `@` / `.on`; delegates handoff / `*` gain / `%`; proxies attrs |
| `TickGrid` / `tick(n)` / `SimClock.grid(n)` | Every-`n`-tick grid (positive int; `bool` rejected) |
| `Quantized` | Result of `%`; `.due(sim)` / `.snap_tick` / `.snap_time` / `.fire` |
| `is_bind_target` / `as_bind_target` | Clock/engine checks (`__torq_bind_target__` / `__torq_engine__`) |
| `is_tick_grid` / `as_tick_grid` | Grid checks (`__torq_tick_grid__`) |

`Clock` / `SimClock` / `NativeClock`, `AudioEngine`, and `LabEngine` are bind
targets. Parenthesize mixes (`(x @ c) >> y`, `(x @ sim) % tick(4)`). Style:
bind first, then route / quantize. Plain `int` / `Dur` on the right of `%`
raises `TypeError` (lab uses `.window` / `.on(clock.hz(...))`, not `%`).

```python
from torq import Clock, Node, SimClock, second, tick

clock = Clock()
kick = Node("kick")
midi = Node("midi")
lab = Node("lab")

bound = kick @ clock                 # same as kick.on(clock)
bound.send(midi, lab)                # fan-out; kick.outs == (midi, lab)
(kick @ clock).to(midi)              # one-hop; returns the target

sim = SimClock(second / 60)
pose = Node("bot.pose")
(pose.on(sim) >> Node("synth.cutoff"))  # sim bind + flow
impulse = Node("collision") % tick(4)   # or % sim.grid(4)
# impulse.due(sim) after step when tick in {4, 8, 12, …}
```

Audio UGens are `Flow` subclasses: `osc >> gain >> dac`, `osc.to(gain)`,
`osc.send(a, b)`, `osc @ engine` / `osc.on(clock)`, plus `node * g` → `Gain`
and `dac << src` / `blackhole << src` (`AudioSink` only).

### Native clock

`torq.native_clock` exposes a C++-backed clock matching Python semantics when `torq._vm` is built. Same public timing ideas; see tests under `torq/tests/test_native.py`.

### Lab timing (`torq.lab` / re-exported)

| Symbol | Meaning |
| --- | --- |
| `Stimulus` | Timed onset + duration (+ payload) |
| `Window` | DAQ acquisition interval (channels, optional rate) |
| `Sensor` / `sensor(name)` | Lab sensor handle (`Flow`): `.probe()` / `.mark(...)` + `>>` / `@` / `.to` / `.send` |
| `Metric` / `metric(name)` | Lab metric handle (same sugar as `Sensor`) |
| `LabEngine` / `torq.lab.engine(name)` | Named DAQ/engine bind target for `@` / `.on` |
| `Protocol` | Builder: `.stimulus` / `.window` / `.inject` / `.wait` / `.isi` / `.mark` / `.times` / `.extend` |
| `Protocol.inject(values, *, at=None, window=None, advance=False)` | Schedule a DAQ inject edge (channel→float map or float sequence) |
| `Protocol.plan()` | Deterministic offline `Timeline` (no hardware; includes `inject`) |
| `Protocol.play()` / `.run(clock, arm=True)` | Spork edges on the logical clock; optional arm/disarm; plays injects into `daq` |
| `Session(protocol, isi=…)` / `.run(clock, trials=N, arm=True, shuffle=False, seed=None, isi_jitter=None)` | N sequential trials; optional deterministic shuffle + ISI jitter; arm once; reset stubs between trials |
| `TrialResult` / `Session.as_dict()` / `.to_jsonable()` / `.to_json()` | JSON-safe snapshots (`planned_index`, effective `isi`, `order` / `seed`; rational `Time`/`Dur` strings) |
| `Session.to_csv(path)` / `dumps_session_csv(session)` | Wide trial CSV from snapshot fields (`index` / `planned_index` / effective `isi`; session metadata columns) |
| `Timeline` / `TimelineEvent` | Sorted edges (`window_open` → `stimulus_on` → `mark` → `inject` → `stimulus_off` → `window_close`); `.as_dict()` / `.to_json()` |
| `dumps_timeline` / `loads_timeline` | Stdlib JSON round-trip for plan timelines (inject payload included) |
| `StimulusDriver` / `DAQDevice` | Base hardware interfaces (no-op defaults) |
| `StubDriver` / `StubDAQ` | Recording stubs — lines, arm/disarm, inject, marks |
| `SampleRecord` | Closed DAQ window (`samples`, `by_channel`, in-window `marks`); JSON-safe `.as_dict()` |

Lab handle `.mark(name, *, when=None, payload=None)` annotates a probed sensor/metric (records on `.marks`). `Protocol.mark` remains timeline-only. No `%` for lab windows — use `Window(..., rate=)` or bind a clock / `LabEngine`.

---

## `torq.cues` — MIDI / DMX

```python
from torq.cues import (
    CueSchedule, CueEvent, CueBackend,
    StubBackend, MidoBackend, CompositeBackend, has_mido,
    midi, dmx, ch, u, note, MidiCue, DmxCue,
)
```

Cue stamps ride Torque’s logical clock (shreds + `yield` / `await (~d)`). Offline `events()` is deterministic. Live backends are optional.

### Lane tags (`|`) — MIDI/DMX only

Channel / universe tagging sugar (not general handoff). Parenthesize with `>>`:
`(midi.note(60) | midi.ch(1)) >> cues`.

| Symbol | Meaning |
| --- | --- |
| `ch(n)` / `midi.ch(n)` | MIDI channel lane `0–15` (`MidiChannel`) |
| `u(n)` / `dmx.u(n)` | DMX universe lane (`DmxUniverse`) |
| `note` / `note_off` / `cc` / `program_change` / `pitch_bend` / `aftertouch` / `poly_aftertouch` | Untagged `MidiCue` builders (also under `midi.*`) |
| `dmx.cue(channels)` / `dmx_cue(...)` | Untagged `DmxCue` channel map |
| `(cue \| lane) >> CueSchedule` | Stamp at logical `now` (same as the schedule methods) |

| Symbol | Meaning |
| --- | --- |
| `CueSchedule(clock=None, backend=None)` | Stamp API; bind a clock or use the current one |
| `.note_on(ch, note, velocity=100)` | MIDI note on (channel 0–15) |
| `.note_off(ch, note, velocity=0)` | MIDI note off |
| `.cc(ch, controller, value)` | Control change |
| `.program_change(ch, program)` | Program change (program 0–127) |
| `.pitch_bend(ch, value)` | Pitch bend (0–16383; center 8192) |
| `.aftertouch(ch, value)` | Channel aftertouch / pressure (0–127); kind `aftertouch` |
| `.channel_pressure(ch, value)` | Alias for `.aftertouch` |
| `.poly_aftertouch(ch, note, value)` | Polyphonic (per-note) aftertouch (0–127); kind `poly_aftertouch` |
| `.polyphonic_aftertouch(ch, note, value)` | Alias for `.poly_aftertouch` |
| `.sysex(data)` | System exclusive; non-empty `bytes` or ints `0–255` (payload **without** `F0`/`F7`); kind `sysex` |
| `.dmx(universe, channels)` | DMX channel set (`dict` or `(ch, val)` pairs; ch 1–512, val 0–255) |
| `.events()` | Offline list sorted by time, then insertion |
| `.to_midi(ticks_per_beat=480, tempo=500_000, type=0, …)` | Build `mido.MidiFile` from MIDI kinds (requires `mido`; **skips DMX**) |
| `.save_midi(path, …)` | Write SMF; returns skipped DMX count |
| `.clear()` | Drop recorded events |
| `StubBackend` | Dry-run sink: `sent` log, `active_notes()`, `last_program` / `last_bend` / `last_aftertouch` / `last_poly_aftertouch` / `last_sysex`, DMX `frame` / `level` / `blackout` |
| `MidoBackend` | Optional live MIDI via `mido` (`list_outputs`, `virtual=`, `record=`, `panic`, context manager) |
| `CompositeBackend(*backends)` | Fan-out to several sinks (e.g. mido + DMX stub) |
| `has_mido()` | True when optional `mido` can be imported (live + SMF export) |
| `CueEvent` | One stamped cue (`kind`, MIDI/DMX fields, `index`) |

See [torq-cues.md](./torq-cues.md).

---

## `torq.audio` — graph

```python
from torq.audio import AudioEngine, play_buf, write_wav, has_output_device
```

Requires built `torq._audio` (PyPI binary wheel, or `TORQ_NATIVE=1 pip install 'torqpy[native]'`).

### `AudioEngine(sample_rate=48000, channels=1|2)`

| Member | Meaning |
| --- | --- |
| `.dac`, `.blackhole` | `AudioSink` terminals (`sink << source` ≡ `source >> sink`) |
| `.sample_rate`, `.channels`, `.now_samples` | Engine state |
| Factories | `SinOsc`, `TriOsc`, `SawOsc`, `SqrOsc`, `Noise`, `Gain`, `ADSR`, `LPF`, `HPF`, `Delay`, `Pan`, `Clarinet`, `BlowBotl`, `Plucked`, `Brass`, `Saxofony`, `Rhodey`, `BeeThree`, `ModalBar`, `NRev`, `JCRev`, `PRCRev`, `Chorus` |
| `.connect(src, dst)` | Same as `src >> dst` |
| `.render(n)` / `.render_dur(dur)` | Offline buffers — mono `(N,)` or stereo `(N, 2)` |
| `.render_while(clock, until=Time)` | Interleave shreds + offline render |
| `.play_while(clock, until=Time)` | Same with PortAudio stream |
| `.start()` / `.stop()` / `.play(n)` | Live device I/O (render `n` from the graph) |
| `.play_buf(samples)` | Play an already-rendered float buffer |
| `.has_output_device()` | Default output present? |

### UGen conventions

- Connect: `a >> b >> engine.dac` or `a.to(b)`; fan-out `a.send(b, c)`; bind `a @ engine` / `a.on(clock)`
- Audio sugar: `node * g` inserts `Gain(g)` (AudioNode × number only; `Dur * n` unchanged); `dac << src` / `blackhole << src` reverse-patch into an `AudioSink`
- Oscillators / filters / STK: `.freq`
- `SqrOsc.width`; `Gain.gain`; `Pan.pan`
- `ADSR.keyOn` / `keyOff` (and snake_case aliases)
- `Delay.delay`, `.mix`, `.feedback`
- STK instruments: `noteOn(amp=0.5)` / `noteOff(amp=0.5)`; `controlChange(number, value)` / `control_change` (`value` in `[0, 128]`; see [torq-audio.md](./torq-audio.md) for per-instrument CC maps)
- `NRev.t60`, `.mix`; `JCRev.t60`, `.mix`; `PRCRev.t60`, `.mix`; `Chorus.depth`, `.frequency`, `.mix`

Sources (oscs, Noise, STK instruments) do not accept audio inputs. STK effects (`NRev`, `JCRev`, `PRCRev`, `Chorus`) do. `AudioNode` is an alias of `UGen`.

### Helpers

| Function | Meaning |
| --- | --- |
| `play_buf(samples, sample_rate=48000)` | Play mono/stereo float buffer via PortAudio (blocking) |
| `write_wav(path, samples, sample_rate=48000)` | Mono or stereo float → 16-bit PCM WAV (stdlib; numpy optional) |
| `has_output_device()` | Process-wide PortAudio default output check |

---

## See also

- [strongly-timed-python.md](./strongly-timed-python.md) — semantics (includes `SimClock`)
- [torq-examples.md](./torq-examples.md) — timing snippets
- [torq-sim.md](./torq-sim.md) — `SimClock` step / frame / set_dt / pause / timescale / reset / clear hooks / lerp
- [torq-cues.md](./torq-cues.md) — MIDI / DMX cue schedules
- [torq-lab.md](./torq-lab.md) — stimuli / DAQ windows / protocols
- [torq-audio.md](./torq-audio.md) — audio / STK / live
- [torq-ugen-roadmap.md](./torq-ugen-roadmap.md) — coverage plan
- [compare.md](./compare.md) — peers
