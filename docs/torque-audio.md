# torq.py audio (v2 + stereo/live + STK)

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
| STK instruments | `Clarinet`, `BlowBotl`, `Plucked` (`noteOn` / `noteOff`, `.freq`) |
| Level / sink | `Gain`, stereo-capable `dac`, `blackhole` |

- Connect with `>>` / `.to()`
- Offline: `render` / `render_dur` / `render_while` — mono `(N,)` or stereo `(N, 2)`
- Live: PortAudio blocking output via `start` / `play` / `play_while` / `stop`
- `has_output_device()` — False when the host has no default output (this cloud VM has none)

## STK backend / torq.py–owned clock

Vendored STK (subset under `torque/native/stk/`) is **embedded** in `torque._audio`. Each STK `Instrmnt` is a torq.py source UGen: on every sample of the graph, the node calls `instrument->tick()`. Shreds change `.freq` / `noteOn` / `noteOff` on logical time between render/play blocks — same as first-party UGens.

```python
from torque import Clock, Time, ms, spork
from torque.audio import AudioEngine, write_wav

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

Also: `engine.BlowBotl(freq)`, `engine.Plucked(freq)`.

**Hard real-time** (PREEMPT_RT / dedicated audio thread priority) is a later profile. Today’s contract still holds: the native fill/play path does **not** call into Python; musical time advances only via shred wakes / `until`. Live PortAudio writes are device I/O waits, not musical sleeps.

**Not used:** SuperCollider `scsynth`, pyo, or any out-of-process synth server. DaisySP is the fallback if STK were painful to vendor; STK is the chosen embed.

### Pattern: wrap another STK instrument

1. Copy the instrument’s `.h` / `.cpp` and transitive deps into `torque/native/stk/` (headers already include the common bases used by Clarinet/BlowBotl/Plucked).
2. Add a `KIND_*`, construct `new stk::ThatInstr(...)` in `make_stk_instrument`, tick in `pull`.
3. Expose a thin Python class subclassing `_StkInstrument` with `>>`, `.freq`, `noteOn`/`noteOff`.
4. Rebuild with `bash torque/native/build_audio.sh`.

See [torque-ugen-roadmap.md](./torque-ugen-roadmap.md) for coverage goals.

## Stereo offline WAV

```python
from torque import second
from torque.audio import AudioEngine, write_wav

engine = AudioEngine(48_000, channels=2)
osc = engine.SinOsc(440)
pan = engine.Pan(-0.6)          # Laddu prefers left
osc >> pan >> engine.Gain(0.25) >> engine.dac
buf = engine.render_dur(second)  # shape (48000, 2)
write_wav("stereo-beep.wav", buf, engine.sample_rate)
```

## Live output (PortAudio)

```python
from torque.audio import AudioEngine, has_output_device

if not has_output_device():
    raise SystemExit("no audio device — use offline render_while / write_wav")

engine = AudioEngine(48_000, channels=2)
# ... graph + shreds ...
engine.play_while(clock, until=...)
```

**Limitation:** Cloud/agent VMs often have zero PortAudio devices — offline mono/stereo still works.

## Build

```bash
bash torque/native/build_audio.sh
# equivalent:
g++ -std=c++17 -O2 -shared -fPIC $(python3-config --includes) \
  -Itorque/native/stk/include \
  -o torque/_audio$(python3-config --extension-suffix) \
  torque/native/audio.cpp torque/native/stk/src/*.cpp -lportaudio
```

Requires `portaudio19-dev` for live. STK is vendored (no system STK package).
