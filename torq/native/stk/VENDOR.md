vendored from https://github.com/thestk/stk (subset for Clarinet/BlowBotl/Plucked/Brass/Saxofony/Rhodey/BeeThree + NRev/JCRev/PRCRev/Chorus/Delay/Effect + FM/FileLoop)

## Rawwaves

FM instruments (`Rhodey`, `BeeThree`) load looping tables via STK `FileLoop`:

- `rawwaves/sinewave.raw`
- `rawwaves/fwavblnk.raw`

`torq._audio` calls `Stk::setRawwavePath` to `torq/native/stk/rawwaves/` (resolved from the `torq` package `__file__`) before constructing those instruments.
