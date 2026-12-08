# torq.py audio (v2 + stereo/live + STK)

## Use case: click track

junnu needs four evenly spaced clicks so Laddu can rehearse an entrance. Same logical clock as every other shred — offline render, no wall sleep:

```python
from torq import Clock, Time, ms, second, spork
from torq.audio import AudioEngine, write_wav

engine = AudioEngine(48_000)
osc = engine.SinOsc(1000)
env = engine.ADSR(0.001, 0.02, 0.0, 0.02)
osc >> env >> engine.Gain(0.45) >> engine.dac

clock = Clock(sample_rate=48_000)

def junnu_clicks():
    for _ in range(4):
        env.keyOn()
        yield 40 * ms
        env.keyOff()
        yield 460 * ms          # 500 ms between click starts

with clock:
    spork(junnu_clicks)
buf = engine.render_while(clock, until=Time(0) + 2 * second)
write_wav("click-track.wav", buf, engine.sample_rate)
```

Sample-accurate UGens on the strongly timed language. Timing API from [strongly-timed-python.md](./strongly-timed-python.md) is unchanged. torq.py owns the sample clock; there is no scsynth/pyo (or other) audio server.

## What shipped

| Category | UGens |
| --- | --- |
| Oscillators | `SinOsc`, `TriOsc`, `SawOsc`, `SqrOsc` (`.width`) |
| Noise | `Noise` |
| Envelope | `ADSR` (`keyOn` / `keyOff`) |
| Filter | `LPF`, `HPF` |
| Time | `Delay` (`.delay`, `.mix`, `.feedback`) |
| Space | `Pan` (`pan` in `[-1, 1]`, constant-power) |
| STK instruments | `Clarinet`, `BlowBotl`, `Plucked`, `Brass`, `Saxofony`, `Rhodey`, `BeeThree`, `ModalBar` (`noteOn` / `noteOff`, `.freq`, `controlChange` / `control_change`) |
| STK effects | `NRev` / `JCRev` / `PRCRev` (`.t60`, `.mix`), `Chorus` (`.depth`, `.frequency`, `.mix`) — mono in → stereo wet |
| Level / sink | `Gain`, stereo-capable `dac`, `blackhole` |

- Connect with shared patching: `>>` / `.to()` / `.send(...)` / `@` / `.on(...)`
- Audio sugar: `(osc * 0.3) >> dac` inserts a `Gain`; `dac << (noise * 0.05)` patches into an `AudioSink` (`dac` / `blackhole` only). Prefer one patch direction per line. `~` wait tokens stay on durations.
- Offline: `render` / `render_dur` / `render_while` — mono `(N,)` or stereo `(N, 2)`
- Live: PortAudio blocking output via `start` / `play` / `play_buf` / `play_while` / `stop`
- `play_buf(samples, sample_rate=…)` — play an already-rendered float buffer (clear `RuntimeError` with no device)
- `write_wav` uses the stdlib when numpy is absent (plain `pip install torqpy` is enough for WAV export)
- `has_output_device()` — False when the host has no default output device

## Shared patching on UGens

UGens are `Flow` subclasses, so the same core operators work as on `Node`.
junnu binds the oscillator to the engine, then chains into Laddu’s envelope
and a metering tap:

```python
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine, play_buf, write_wav

engine = AudioEngine(48_000)
osc = engine.SinOsc(440)
env = engine.ADSR(0.01, 0.1, 0.3, 0.2)
gain = engine.Gain(0.35)

(osc @ engine) >> env >> gain >> engine.dac   # bind, then route
env.send(engine.blackhole)                    # fan-out tap (dry-run / meter)
# same one-hop form: osc.to(env); readable bind: osc.on(engine)

clock = Clock(sample_rate=48_000)

def laddu_meow():
    env.keyOn()
    yield 300 * ms
    env.keyOff()
    yield 300 * ms

with clock:
    spork(laddu_meow)
buf = engine.render_while(clock, until=Time(0) + 600 * ms)
try:
    play_buf(buf, engine.sample_rate)
except RuntimeError:
    pass
write_wav("beep.wav", buf, engine.sample_rate)
```

Parenthesize mixes: `(osc @ engine) >> env`. Binding an UGen to a *different*
`AudioEngine` raises `TypeError`; clocks are fine (`osc @ clock`).

### Gain / sink sugar

`AudioNode` (`UGen`) × number inserts a `Gain` (not fan-out; `Dur * n` stays
duration math). `AudioSink` (`dac` / `blackhole`) accepts reverse patch:

```python
from torq.audio import AudioEngine

engine = AudioEngine(48_000)
saw = engine.SawOsc(110)
# node * number → Gain; Dur * number stays duration math
engine.dac << (saw * 0.2)
# same graph as: (saw * 0.2) >> engine.dac
```

## STK backend / torq.py–owned clock

Vendored STK (subset under `torq/native/stk/`) is **embedded** in `torq._audio`. Each STK `Instrmnt` is a torq.py source UGen: on every sample of the graph, the node calls `instrument->tick()`. Shreds change `.freq` / `noteOn` / `noteOff` / `controlChange` on logical time between render/play blocks — same as first-party UGens.

```python
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine, write_wav

engine = AudioEngine(48_000)
clar = engine.Clarinet(220)
clar >> engine.Gain(0.25) >> engine.dac

clock = Clock(sample_rate=48_000)

def laddu_phrase():
    clar.noteOn(0.6)
    yield 300 * ms
    clar.freq = 277
    yield 200 * ms
    clar.noteOff(0.5)
    yield 200 * ms

with clock:
    spork(laddu_phrase)
buf = engine.render_while(clock, until=Time(0) + 700 * ms)
write_wav("clarinet.wav", buf, engine.sample_rate)
```

Also: `engine.BlowBotl(freq)`, `engine.Plucked(freq)`, `engine.Brass(freq)`, `engine.Saxofony(freq)`, `engine.Rhodey(freq)`, `engine.BeeThree(freq)`, `engine.ModalBar(freq)`.

FM voices need the vendored rawwaves under `torq/native/stk/rawwaves/` (`sinewave.raw`, `fwavblnk.raw`); `ModalBar` needs `marmstk1.raw`. The native bridge sets STK’s rawwave path automatically.

### STK `controlChange`

`controlChange(number, value)` (alias `control_change`) forwards to STK `Instrmnt::controlChange`. Values follow STK’s normalized **0–128** range (`ValueError` outside). Unknown CC numbers are ignored by STK (no exception). `Plucked` has no mapped controls — the call is accepted and is a no-op.

| Instrument | CC | Meaning |
| --- | --- | --- |
| Clarinet | 2 | Reed stiffness |
| Clarinet | 4 | Noise gain |
| Clarinet | 11 | Vibrato frequency |
| Clarinet | 1 | Vibrato gain |
| Clarinet | 128 | Breath pressure |
| BlowBotl | 4 | Noise gain |
| BlowBotl | 11 | Vibrato frequency |
| BlowBotl | 1 | Vibrato gain |
| BlowBotl | 128 | Volume |
| Brass | 2 | Lip tension |
| Brass | 4 | Slide length |
| Brass | 11 | Vibrato frequency |
| Brass | 1 | Vibrato gain |
| Brass | 128 | Volume |
| Saxofony | 2 | Reed stiffness |
| Saxofony | 26 | Reed aperture |
| Saxofony | 4 | Noise gain |
| Saxofony | 11 | Blow position |
| Saxofony | 29 | Vibrato frequency |
| Saxofony | 1 | Vibrato gain |
| Saxofony | 128 | Breath pressure |
| Rhodey | 2 | Modulator index one |
| Rhodey | 4 | Crossfade of outputs |
| Rhodey | 11 | LFO speed |
| Rhodey | 1 | LFO depth |
| Rhodey | 128 | ADSR 2 & 4 target |
| BeeThree | 2 | Operator 4 (feedback) gain |
| BeeThree | 4 | Operator 3 gain |
| BeeThree | 11 | LFO speed |
| BeeThree | 1 | LFO depth |
| BeeThree | 128 | ADSR 2 & 4 target |
| ModalBar | 2 | Stick hardness |
| ModalBar | 4 | Stick position |
| ModalBar | 1 | Vibrato gain |
| ModalBar | 11 | Vibrato frequency |
| ModalBar | 8 | Direct stick mix |
| ModalBar | 128 | Volume (envelope target) |
| ModalBar | 16 | Modal preset (0–8: Marimba, Vibraphone, Agogo, Wood1, Reso, Wood2, Beats, Two Fixed, Clump) |
| Plucked | — | no mapped CCs (no-op) |

Laddu breathes the bottle while junnu holds the pitch:

```python
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine

engine = AudioEngine(48_000)
bottle = engine.BlowBotl(196)
bottle >> engine.Gain(0.28) >> engine.dac
clock = Clock(sample_rate=48_000)

def bottle_breath():
    bottle.noteOn(0.6)
    yield 120 * ms
    bottle.controlChange(4, 90)   # noise up mid-note
    yield 180 * ms
    bottle.control_change(1, 40)  # vibrato gain
    yield 100 * ms
    bottle.noteOff(0.4)
    yield 80 * ms

with clock:
    spork(bottle_breath)
buf = engine.render_while(clock, until=Time(0) + 480 * ms)
```

### STK effects on the same clock

`NRev`, `JCRev`, `PRCRev`, and `Chorus` are effect UGens: they take graph audio in, tick STK once per sample, and emit stereo wet (mono engines average L/R at the dac).

```python
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine, write_wav

engine = AudioEngine(48_000, channels=2)
pluck = engine.Plucked(196)
rev = engine.NRev(t60=1.4, mix=0.35)
chorus = engine.Chorus(base_delay=2500, depth=0.25, frequency=1.8, mix=0.4)
pluck >> chorus >> rev >> engine.Gain(0.3) >> engine.dac

clock = Clock(sample_rate=48_000)

def junnu_room():
    pluck.noteOn(0.7)
    yield 400 * ms
    rev.mix = 0.6
    yield 400 * ms
    pluck.noteOff(0.4)
    yield 500 * ms

with clock:
    spork(junnu_room)
buf = engine.render_while(clock, until=Time(0) + 1300 * ms)
write_wav("room.wav", buf, engine.sample_rate)
```

Junnu prefers a shorter JC room when Laddu’s pluck needs less wash:

```python
from torq.audio import AudioEngine

engine = AudioEngine(48_000, channels=2)
pluck = engine.Plucked(220)
room = engine.JCRev(t60=0.9, mix=0.4)
pluck >> room >> engine.Gain(0.3) >> engine.dac
pluck.noteOn(0.7)
buf = engine.render(4800)
```

Laddu’s bottle gets a smaller PRC room when the hallway should stay bright:

```python
from torq.audio import AudioEngine

engine = AudioEngine(48_000, channels=2)
bottle = engine.BlowBotl(196)
room = engine.PRCRev(t60=0.7, mix=0.3)
bottle >> room >> engine.Gain(0.28) >> engine.dac
bottle.noteOn(0.6)
buf = engine.render(4800)
```

**Hard real-time** (PREEMPT_RT / dedicated audio thread priority) is a later profile. Today’s contract still holds: the native fill/play path does **not** call into Python; musical time advances only via shred wakes / `until`. Live PortAudio writes are device I/O waits, not musical sleeps.

**Not used:** SuperCollider `scsynth`, pyo, or any out-of-process synth server. DaisySP is the fallback if STK were painful to vendor; STK is the chosen embed.

### Pattern: wrap another STK instrument

1. Copy the instrument’s `.h` / `.cpp` and transitive deps into `torq/native/stk/` (headers already include the common bases used by Clarinet/BlowBotl/Plucked/Brass/Saxofony/Rhodey/BeeThree/ModalBar; FM/modal also need `rawwaves/`).
2. Add a `KIND_*`, construct `new stk::ThatInstr(...)` in `make_stk_instrument`, tick in `pull`.
3. Expose a thin Python class subclassing `_StkInstrument` with `>>`, `.freq`, `noteOn`/`noteOff`, and `controlChange` when the STK model maps CCs.
4. Rebuild with `TORQ_NATIVE=1 pip install -e '.[native]'` (or `bash torq/native/build_audio.sh`).

junnu finds a Rhodes under the bench; Laddu holds the sustain:

```python
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine

engine = AudioEngine(48_000)
rhodes = engine.Rhodey(261.63)
rhodes >> engine.Gain(0.3) >> engine.dac

clock = Clock(sample_rate=48_000)

def phrase():
    rhodes.noteOn(0.65)
    yield 120 * ms
    rhodes.controlChange(2, 90)  # brighter modulator
    yield 280 * ms
    rhodes.noteOff(0.4)
    yield 100 * ms

with clock:
    spork(phrase)
buf = engine.render_while(clock, until=Time(0) + 500 * ms)
```

Laddu flips the modal bar to vibraphone while junnu keeps striking:

```python
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine

engine = AudioEngine(48_000)
bar = engine.ModalBar(220)
bar >> engine.Gain(0.35) >> engine.dac

clock = Clock(sample_rate=48_000)

def phrase():
    bar.controlChange(16, 0)  # marimba
    bar.noteOn(0.7)
    yield 200 * ms
    bar.controlChange(16, 1)  # vibraphone
    bar.noteOn(0.65)
    yield 300 * ms
    bar.noteOff(0.4)
    yield 100 * ms

with clock:
    spork(phrase)
buf = engine.render_while(clock, until=Time(0) + 600 * ms)
```

### Pattern: wrap an STK effect

1. Vendor the effect + deps (see `Effect.h`, `Delay.h` for `NRev`/`JCRev`/`PRCRev`; `Chorus` needs `DelayL` / `SineWave`).
2. Add `KIND_*`, store `stk::Effect*`, tick with mono sum-of-inputs each sample, write stereo `lastOut`.
3. Expose mix / effect-specific params on a thin Python `UGen` subclass.
4. Rebuild with `TORQ_NATIVE=1 pip install -e '.[native]'` (or `bash torq/native/build_audio.sh`).

See [torq-ugen-roadmap.md](./torq-ugen-roadmap.md) for coverage goals.

## Stereo offline WAV

```python
from torq import second
from torq.audio import AudioEngine, write_wav

engine = AudioEngine(48_000, channels=2)
osc = engine.SinOsc(440)
pan = engine.Pan(-0.6)          # Laddu prefers left
osc >> pan >> engine.Gain(0.25) >> engine.dac
buf = engine.render_dur(second)  # shape (48000, 2)
write_wav("stereo-beep.wav", buf, engine.sample_rate)
```

## Live output (PortAudio)

```python
# torq-example-skip: live PortAudio sketch (ellipsis; needs an output device)
from torq import Clock, Time, ms, spork
from torq.audio import AudioEngine, has_output_device

if not has_output_device():
    raise SystemExit("no audio device — use offline render_while / write_wav")

engine = AudioEngine(48_000, channels=2)
clock = Clock(sample_rate=48_000)
# build graph + spork shreds, then:
# engine.play_while(clock, until=Time(0) + 500 * ms)
```

**Limitation:** Headless hosts often have no PortAudio device — offline mono/stereo still works. Check `has_output_device()` before `start` / `play` / `play_while`.

## Build

Prefer a PyPI binary wheel (`pip install torqpy`) — release wheels ship `_vm` and `_audio`. From source / no matching wheel:

```bash
TORQ_NATIVE=1 pip install 'torqpy[native]'
# git checkout:
TORQ_NATIVE=1 pip install -e '.[native]'
# in-place helper (same objects):
bash torq/native/build_audio.sh
```

Toolchain: C++17 compiler, Python headers, PortAudio (`portaudio19-dev` / `brew install portaudio`). STK is vendored (no system STK package).
