# Related systems

**torq.py** (`pip install torqpy`, `import torque`) is a **Python library for logical musical time** with an optional embedded audio graph. The systems below are peers — not a claim that torq.py replaces them, and not a performance bake-off (no fabricated benchmarks).

## Quick map

| System | Home language | Time model | Audio | Overlap with torq.py |
| --- | --- | --- | --- | --- |
| **torq.py** | Python | Logical `now`; shreds yield `Dur` | Embedded native graph + STK; optional PortAudio; MIDI/DMX cue schedules on the same clock | — |
| **ChucK** | ChucK | Strong timing; `now` advances by duration | Built-in UGens / VM | Closest conceptual peer for timing + ugens |
| **Extempore** | xtlang / Scheme | Temporal recursion, precise scheduling | Native audio | Live coding with hard timing in a dedicated runtime |
| **Tidal / Strudel** | Haskell / JS | Pattern cycles, mini-notation | Usually SuperCollider / WebAudio | Pattern-first sequencing |
| **SuperCollider** | sclang + scsynth | Language schedules; server renders | Separate audio server | Server/client audio architecture |
| **pyo** | Python | Callback / server-oriented | Own audio engine | Python DSP without torq.py’s shred clock |
| **asyncio** | Python | Wall-clock event loop | N/A | Concurrent I/O — not sample-exact musical time |

## When torq.py is a better fit

- You want **musical time in ordinary Python** (generators or `async` spelling) without a new language runtime.
- Deterministic offline render or MIDI/DMX cue lists must **share one clock** with concurrent shreds (param/cue changes at exact wake times).
- You prefer an **in-process** graph (first-party + embedded STK) over talking to scsynth/pyo as a server.
- Teaching or prototyping **strong timing** where rational `Time`/`Dur` and shred order matter more than a full DAW.
- **Fixed-timestep sim / animation ticks** (`SimClock`) that must stay deterministic with concurrent shreds — no audio required.

## When a peer is a better fit

- **ChucK** — you want the mature ChucK language, IDE, and ugen ecosystem as the primary environment.
- **Extempore** — xtlang live coding and its temporal programming model are the goal.
- **Tidal / Strudel** — pattern algebra and mini-notation are the main interface (especially browser/Haskell workflows).
- **SuperCollider** — you need scsynth’s ugen server, massive community synthdefs, or NRT pipelines already built around OSC.
- **pyo** — Python DSP objects and its server/callback style without torq.py’s logical shred scheduler.
- **asyncio** — network/UI concurrency on wall time; not a substitute for sample-accurate musical `now`.

## Honest limits (torq.py today)

- Research package; PyPI name is **`torqpy`** (not uploaded yet — clone this repo and `pip install -e .`).
- UGen coverage is growing (roadmap: [torque-ugen-roadmap.md](./torque-ugen-roadmap.md)); not peer-ecosystem complete.
- Live audio needs a host device; many VMs have none — offline stereo still works.
- Hard real-time (PREEMPT_RT audio thread) is a later profile; the native path already avoids calling Python while filling buffers.
