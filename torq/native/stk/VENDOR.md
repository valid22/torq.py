vendored from https://github.com/thestk/stk (subset for Clarinet/BlowBotl/Plucked/Brass/Saxofony/Rhodey/BeeThree/ModalBar + Modal + NRev/JCRev/PRCRev/Chorus/Delay/Effect + FM/FileLoop/FileWvIn)

## Rawwaves

FM instruments (`Rhodey`, `BeeThree`) load looping tables via STK `FileLoop`:

- `rawwaves/sinewave.raw`
- `rawwaves/fwavblnk.raw`

`ModalBar` loads the stick excitation via STK `FileWvIn`:

- `rawwaves/marmstk1.raw`

`torq._audio` calls `Stk::setRawwavePath` to `torq/native/stk/rawwaves/` (resolved from the `torq` package `__file__`) before constructing those instruments.
