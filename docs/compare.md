# Related systems

**torq.py** (`pip install torqpy`, `import torq`) is a **multi-domain strongly timed Python library**: audio/synth, MIDI/DMX cues, deterministic sim ticks, and lab protocols share one logical clock. The systems below are peers — related work only, not the headline, and not a performance bake-off (no fabricated benchmarks).

## Quick map

| System | Home language | Time model | Domains / audio | Overlap with torq.py |
| --- | --- | --- | --- | --- |
| **torq.py** | Python | Logical `now`; shreds yield `Dur` | Audio graph + STK; MIDI/DMX cues; `SimClock`; lab `Protocol` — one clock | — |
| **Extempore** | xtlang / Scheme | Temporal recursion, precise scheduling | Native audio | Live coding with hard timing in a dedicated runtime |
| **Tidal / Strudel** | Haskell / JS | Pattern cycles, mini-notation | Usually SuperCollider / WebAudio | Pattern-first sequencing |
| **SuperCollider** | sclang + scsynth | Language schedules; server renders | Separate audio server | Server/client audio architecture |
| **pyo** | Python | Callback / server-oriented | Own audio engine | Python DSP without torq.py’s shred clock |
| **ChucK** | ChucK | Strong timing; `now` advances by duration | Built-in UGens / VM | Closest conceptual peer for timing + ugens |
| **asyncio** | Python | Wall-clock event loop | N/A | Concurrent I/O — not sample-exact logical time |

## When torq.py is a better fit

- You want **strong timing in ordinary Python** (generators or `async` spelling) across more than one domain — not only audio.
- Deterministic offline render, MIDI/DMX cue lists, sim ticks, or lab timelines must **share one clock** with concurrent shreds.
- You prefer an **in-process** audio graph (first-party + embedded STK) over talking to scsynth/pyo as a server.
- Teaching or prototyping **strong timing** where rational `Time`/`Dur` and shred order matter more than a full DAW or instrument IDE.
- **Fixed-timestep sim / animation ticks** (`SimClock` `step` / accumulator `frame`) or **lab stimulus/DAQ windows** that must stay deterministic with shreds — no audio required.

## When a peer is a better fit

- **Extempore** — xtlang live coding and its temporal programming model are the goal.
- **Tidal / Strudel** — pattern algebra and mini-notation are the main interface (especially browser/Haskell workflows).
- **SuperCollider** — you need scsynth’s ugen server, massive community synthdefs, or NRT pipelines already built around OSC.
- **pyo** — Python DSP objects and its server/callback style without torq.py’s logical shred scheduler.
- **ChucK** — you want that language, IDE, and ugen ecosystem as the primary environment.
- **asyncio** — network/UI concurrency on wall time; not a substitute for sample-accurate logical `now`.

## Honest limits (torq.py today)

- Research package; PyPI name is **`torqpy`** (not uploaded yet — clone this repo and `pip install -e .`).
- UGen coverage is growing (roadmap: [torq-ugen-roadmap.md](./torq-ugen-roadmap.md)); not peer-ecosystem complete.
- Live audio needs a host device; many VMs have none — offline stereo still works.
- Hard real-time (PREEMPT_RT audio thread) is a later profile; the native path already avoids calling Python while filling buffers.
