# Roadmap: broader UGen coverage

**torq.py** keeps **one clock** (logical musical time + sample-accurate native graph). Coverage grows by adding first-party UGens and STK wrappers on that same graph — not by outsourcing audio to scsynth, pyo, or another server.

## Layers

1. **Timing language** (done) — `Time`/`Dur`, shreds, `~` / `await (~d)`, context `spork`/`now`.
2. **First-party graph** (in progress) — oscillators, Noise, ADSR, LPF/HPF, Delay, Pan, Gain, stereo dac, offline render, optional PortAudio live.
3. **Embedded STK** (in progress) — Clarinet, BlowBotl, Plucked, Brass, Saxofony, Rhodey, BeeThree, ModalBar + NRev/JCRev/PRCRev/Chorus effects tick inside torq.py’s sample loop; instrument `controlChange` is exposed. FM started (`Rhodey` / `BeeThree`); modal bars started (`ModalBar`); BandedWG / more STK later.
4. **Hard-RT profile** (later) — PREEMPT_RT / realtime audio thread; still no Python on the audio path.
5. **Peer-class breadth** — match common unit-generator sets (more filters, grain, WVIn/analysis as needed) via first-party code where STK is thin, STK where models already exist. PRCRev, instrument `controlChange`, FM (`Rhodey` / `BeeThree`), and modal (`ModalBar`) are done; BandedWG / more STK later.

## Principles

- torq.py owns scheduling and the sample clock.
- Python shapes graphs and changes params at shred wake boundaries.
- Native code renders; live I/O is optional and host-dependent.
- Prefer embedding (STK today; DaisySP only if STK vendoring fails) over IPC synth servers.
