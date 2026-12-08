"""Offline UGen render: determinism and timed parameter changes."""

import builtins
import tempfile
import unittest
import wave
from array import array
from pathlib import Path
from unittest import mock

import numpy as np

from torq import Clock, Time, ms, second, spork

try:
    from torq.audio import AudioEngine, play_buf, write_wav
except ImportError:  # pragma: no cover - optional native extension
    AudioEngine = None
    play_buf = None
    write_wav = None


_REAL_IMPORT = builtins.__import__


def _import_without_numpy(name, globals=None, locals=None, fromlist=(), level=0):
    if name == "numpy" or name.startswith("numpy."):
        raise ImportError("numpy blocked for test")
    return _REAL_IMPORT(name, globals, locals, fromlist, level)


def _zero():
    return Time(0)


@unittest.skipIf(AudioEngine is None, "torq._audio not built")
class AudioRenderTest(unittest.TestCase):
    def test_sine_beep_deterministic(self):
        def once():
            engine = AudioEngine(48_000)
            osc = engine.SinOsc(440)
            gain = engine.Gain(0.5)
            osc >> gain >> engine.dac
            return engine.render_dur(second)

        a = once()
        b = once()
        self.assertEqual(a.shape, (48_000,))
        np.testing.assert_array_equal(a, b)
        # Non-trivial energy at 440 Hz neighborhood
        self.assertGreater(float(np.max(np.abs(a))), 0.1)
        self.assertLess(float(np.max(np.abs(a))), 0.51)

    def test_rshift_and_to_connect(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(220)
        gain = engine.Gain(0.3)
        self.assertIs(osc.to(gain), gain)
        self.assertIs(gain >> engine.dac, engine.dac)
        buf = engine.render(100)
        self.assertEqual(len(buf), 100)

    def test_timed_freq_change_sample_accurate(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        gain = engine.Gain(0.5)
        osc >> gain >> engine.dac

        clock = Clock(sample_rate=48_000)

        def melody():
            osc.freq = 440
            yield second
            osc.freq = 880
            yield second

        clock.spork(melody())
        buf = engine.render_while(clock, until=_zero() + 2 * second)
        self.assertEqual(buf.shape, (96_000,))
        self.assertEqual(clock.now, _zero() + 2 * second)
        self.assertEqual(engine.now_samples, 96_000)

        first = buf[:48_000]
        second_half = buf[48_000:]
        # Zero-crossing rates roughly double when frequency doubles.
        z1 = int(np.sum((first[:-1] < 0) & (first[1:] >= 0)))
        z2 = int(np.sum((second_half[:-1] < 0) & (second_half[1:] >= 0)))
        self.assertGreater(z2, z1 * 1.5)
        self.assertLess(z2, z1 * 2.5)

        # Same script twice → identical buffer
        engine2 = AudioEngine(48_000)
        osc2 = engine2.SinOsc(440)
        gain2 = engine2.Gain(0.5)
        osc2 >> gain2 >> engine2.dac
        clock2 = Clock(sample_rate=48_000)

        def melody2():
            osc2.freq = 440
            yield second
            osc2.freq = 880
            yield second

        clock2.spork(melody2())
        buf2 = engine2.render_while(clock2, until=_zero() + 2 * second)
        np.testing.assert_array_equal(buf, buf2)

    def test_blackhole_does_not_reach_dac(self):
        engine = AudioEngine(48_000)
        loud = engine.SinOsc(440)
        loud >> engine.Gain(1.0) >> engine.blackhole
        silent = engine.render(1000)
        np.testing.assert_array_equal(silent, np.zeros(1000, dtype=np.float32))

    def test_write_wav_roundtrip_header(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        osc >> engine.Gain(0.1) >> engine.dac
        buf = engine.render(2400)
        with tempfile.TemporaryDirectory() as tmp:
            path = write_wav(Path(tmp) / "beep.wav", buf, 48_000)
            self.assertTrue(path.is_file())
            self.assertGreater(path.stat().st_size, 44)

    def test_write_wav_stdlib_branch_without_numpy(self):
        """Force the no-numpy path (memoryview / list / stereo pairs)."""
        with tempfile.TemporaryDirectory() as tmp:
            mono = array("f", [0.0, 0.5, -0.5, 1.0, -1.0])
            with mock.patch("builtins.__import__", _import_without_numpy):
                path = write_wav(Path(tmp) / "mono.wav", mono, 48_000)
            with wave.open(str(path), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 1)
                self.assertEqual(wf.getsampwidth(), 2)
                self.assertEqual(wf.getframerate(), 48_000)
                self.assertEqual(wf.getnframes(), 5)

            stereo_pairs = [(0.25, -0.25), (0.5, -0.5)]
            with mock.patch("builtins.__import__", _import_without_numpy):
                path2 = write_wav(Path(tmp) / "stereo.wav", stereo_pairs, 24_000)
            with wave.open(str(path2), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 2)
                self.assertEqual(wf.getnframes(), 2)

            # Rendered float32 memoryview must not require a re-cast to "f".
            raw = array("f", [0.1, -0.2, 0.3]).tobytes()
            mv = memoryview(raw).cast("f")
            with mock.patch("builtins.__import__", _import_without_numpy):
                path3 = write_wav(Path(tmp) / "mv.wav", mv, 48_000)
            self.assertGreater(path3.stat().st_size, 44)

    def test_write_wav_render_while_without_numpy(self):
        """Quickstart path: render_while → write_wav with numpy import blocked."""
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        env = engine.ADSR(0.01, 0.1, 0.3, 0.2)
        osc >> env >> engine.Gain(0.35) >> engine.dac
        clock = Clock(sample_rate=48_000)

        def laddu_meow():
            env.keyOn()
            yield 50 * ms
            env.keyOff()
            yield 50 * ms

        with clock:
            spork(laddu_meow)
        with mock.patch("builtins.__import__", _import_without_numpy):
            buf = engine.render_while(clock, until=Time(0) + 100 * ms)
            with tempfile.TemporaryDirectory() as tmp:
                path = write_wav(Path(tmp) / "beep.wav", buf, engine.sample_rate)
                self.assertGreater(path.stat().st_size, 44)

    def test_write_wav_clear_error_on_bad_samples(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(TypeError, "write_wav could not encode"):
                write_wav(Path(tmp) / "bad.wav", object(), 48_000)

    def test_play_buf_api_and_no_device_error(self):
        from torq.audio import has_output_device

        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        osc >> engine.Gain(0.05) >> engine.dac
        buf = engine.render(480)
        available = has_output_device()
        if available:
            play_buf(buf, engine.sample_rate)
            engine.play_buf(buf)
        else:
            # Headless CI may fail Pa_Initialize or report paNoDevice — both map
            # to the same public "no PortAudio output device" message.
            with self.assertRaisesRegex(RuntimeError, "no PortAudio output device"):
                play_buf(buf, engine.sample_rate)
            with self.assertRaisesRegex(RuntimeError, "no PortAudio output device"):
                engine.play_buf(buf)

        with self.assertRaisesRegex(TypeError, "play_buf could not prepare"):
            play_buf(object(), 48_000)

    def test_extension_does_not_call_python_or_sleep(self):
        # Offline fill must not call into Python or sleep wall-clock for musical time.
        # PortAudio (Pa_*) is allowed for live device I/O only.
        source = Path(__file__).resolve().parents[1].joinpath("native", "audio.cpp").read_text()
        for banned in (
            "PyObject_Call",
            "PyEval_",
            "usleep",
            "nanosleep",
            "sleep_for",
            "this_thread",
        ):
            self.assertNotIn(banned, source)
        self.assertIn("Pa_WriteStream", source)

    def test_tri_saw_sqr_and_noise_deterministic(self):
        def render_osc(factory):
            engine = AudioEngine(48_000)
            osc = factory(engine)
            osc >> engine.Gain(0.25) >> engine.dac
            return engine.render(4800)

        for factory in (
            lambda e: e.TriOsc(220),
            lambda e: e.SawOsc(220),
            lambda e: e.SqrOsc(220, width=0.25),
        ):
            a = render_osc(factory)
            b = render_osc(factory)
            np.testing.assert_array_equal(a, b)
            self.assertGreater(float(np.max(np.abs(a))), 0.05)

        def noise_once():
            engine = AudioEngine(48_000)
            engine.Noise() >> engine.Gain(0.2) >> engine.dac
            return engine.render(2000)

        np.testing.assert_array_equal(noise_once(), noise_once())

    def test_adsr_key_on_off_from_shred(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        env = engine.ADSR(0.01, 0.05, 0.4, 0.1)
        gain = engine.Gain(0.5)
        osc >> env >> gain >> engine.dac

        clock = Clock(sample_rate=48_000)

        def note():
            env.keyOn()
            yield 200 * ms
            env.keyOff()
            yield 200 * ms

        clock.spork(note())
        buf = engine.render_while(clock, until=_zero() + 400 * ms)
        self.assertEqual(buf.shape, (19_200,))

        # Silent before keyOn (first sample ~0), peaks during note, fades after keyOff.
        self.assertLess(float(abs(buf[0])), 0.02)
        peak = float(np.max(np.abs(buf[:9600])))
        tail = float(np.max(np.abs(buf[-480:])))
        self.assertGreater(peak, 0.1)
        self.assertLess(tail, peak * 0.5)

        # Deterministic with same script
        engine2 = AudioEngine(48_000)
        osc2 = engine2.SinOsc(440)
        env2 = engine2.ADSR(0.01, 0.05, 0.4, 0.1)
        osc2 >> env2 >> engine2.Gain(0.5) >> engine2.dac
        clock2 = Clock(sample_rate=48_000)

        def note2():
            env2.keyOn()
            yield 200 * ms
            env2.keyOff()
            yield 200 * ms

        clock2.spork(note2())
        buf2 = engine2.render_while(clock2, until=_zero() + 400 * ms)
        np.testing.assert_array_equal(buf, buf2)

    def test_adsr_melody_example_shape(self):
        engine = AudioEngine(48_000)
        osc = engine.SawOsc(220)
        env = engine.ADSR(0.005, 0.05, 0.4, 0.1)
        osc >> env >> engine.Gain(0.2) >> engine.dac
        notes = [220, 277, 330, 440]
        clock = Clock(sample_rate=48_000)

        def melody():
            for f in notes:
                osc.freq = f
                env.keyOn()
                yield 200 * ms
                env.keyOff()
                yield 50 * ms

        clock.spork(melody())
        until = _zero() + len(notes) * 250 * ms
        buf = engine.render_while(clock, until=until)
        self.assertEqual(len(buf), engine._time_samples(until))
        self.assertGreater(float(np.max(np.abs(buf))), 0.05)

    def test_lpf_hpf_and_delay(self):
        def filtered(kind, cutoff):
            engine = AudioEngine(48_000)
            noise = engine.Noise()
            filt = engine.LPF(cutoff) if kind == "lpf" else engine.HPF(cutoff)
            noise >> filt >> engine.Gain(0.3) >> engine.dac
            return engine.render(8000)

        low = filtered("lpf", 300)
        high = filtered("hpf", 3000)
        np.testing.assert_array_equal(low, filtered("lpf", 300))
        # Low-pass of noise should have lower high-frequency energy than HPF.
        # Rough check: LPF max excursion often smaller than raw; both nonzero.
        self.assertGreater(float(np.std(low)), 0.01)
        self.assertGreater(float(np.std(high)), 0.01)

        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        delay = engine.Delay(max_delay=1.0, delay=0.1, mix=1.0, feedback=0.0)
        osc >> delay >> engine.Gain(0.5) >> engine.dac
        buf = engine.render(9600)  # 0.2s
        # With mix=1, early samples are near silence until delay fills.
        self.assertLess(float(np.max(np.abs(buf[:100]))), 0.05)
        self.assertGreater(float(np.max(np.abs(buf[4800:]))), 0.1)
        # Deterministic
        engine2 = AudioEngine(48_000)
        osc2 = engine2.SinOsc(440)
        d2 = engine2.Delay(max_delay=1.0, delay=0.1, mix=1.0, feedback=0.0)
        osc2 >> d2 >> engine2.Gain(0.5) >> engine2.dac
        np.testing.assert_array_equal(buf, engine2.render(9600))

        delay.delay = 0.05
        delay.mix = 0.5
        delay.feedback = 0.2
        self.assertAlmostEqual(delay.delay, 0.05)
        self.assertAlmostEqual(delay.mix, 0.5)
        self.assertAlmostEqual(delay.feedback, 0.2)

    def test_stereo_pan_render_and_wav(self):
        engine = AudioEngine(48_000, channels=2)
        self.assertEqual(engine.channels, 2)
        osc = engine.SinOsc(440)
        pan = engine.Pan(-1.0)
        osc >> pan >> engine.Gain(0.5) >> engine.dac
        buf = engine.render(4800)
        self.assertEqual(buf.shape, (4800, 2))
        # Hard left: left channel has energy, right near silent.
        self.assertGreater(float(np.max(np.abs(buf[:, 0]))), 0.1)
        self.assertLess(float(np.max(np.abs(buf[:, 1]))), 0.05)

        pan.pan = 1.0
        engine2 = AudioEngine(48_000, channels=2)
        osc2 = engine2.SinOsc(440)
        pan2 = engine2.Pan(1.0)
        osc2 >> pan2 >> engine2.Gain(0.5) >> engine2.dac
        right = engine2.render(4800)
        self.assertGreater(float(np.max(np.abs(right[:, 1]))), 0.1)
        self.assertLess(float(np.max(np.abs(right[:, 0]))), 0.05)

        with tempfile.TemporaryDirectory() as tmp:
            path = write_wav(Path(tmp) / "stereo.wav", buf, 48_000)
            self.assertTrue(path.is_file())
            import wave
            with wave.open(str(path), "rb") as wf:
                self.assertEqual(wf.getnchannels(), 2)

        # Timed pan change
        engine3 = AudioEngine(48_000, channels=2)
        osc3 = engine3.SinOsc(440)
        pan3 = engine3.Pan(-1.0)
        osc3 >> pan3 >> engine3.Gain(0.4) >> engine3.dac
        clock = Clock(sample_rate=48_000)

        def sweep():
            pan3.pan = -1.0
            yield 100 * ms
            pan3.pan = 1.0
            yield 100 * ms

        clock.spork(sweep())
        swept = engine3.render_while(clock, until=_zero() + 200 * ms)
        self.assertEqual(swept.shape, (9600, 2))
        left = swept[:4800]
        right = swept[4800:]
        self.assertGreater(float(np.max(np.abs(left[:, 0]))), float(np.max(np.abs(left[:, 1]))))
        self.assertGreater(float(np.max(np.abs(right[:, 1]))), float(np.max(np.abs(right[:, 0]))))

    def test_live_api_skips_without_device(self):
        from torq.audio import has_output_device

        engine = AudioEngine(48_000, channels=2)
        available = engine.has_output_device()
        self.assertEqual(available, has_output_device())
        if available:
            osc = engine.SinOsc(440)
            osc >> engine.Gain(0.05) >> engine.dac
            engine.start()
            try:
                engine.play(480)  # 10 ms
            finally:
                engine.stop()
        else:
            with self.assertRaises(RuntimeError):
                engine.start()

    def test_stk_clarinet_blowbotl_plucked(self):
        def render_inst(factory, freq=220.0):
            engine = AudioEngine(48_000)
            inst = factory(engine, freq)
            inst >> engine.Gain(0.3) >> engine.dac
            clock = Clock(sample_rate=48_000)

            def phrase():
                inst.noteOn(0.6)
                yield 150 * ms
                inst.freq = freq * 1.25
                yield 150 * ms
                inst.noteOff(0.5)
                yield 100 * ms

            clock.spork(phrase())
            return engine.render_while(clock, until=_zero() + 400 * ms)

        for name, factory in (
            ("Clarinet", lambda e, f: e.Clarinet(f)),
            ("BlowBotl", lambda e, f: e.BlowBotl(f)),
            ("Plucked", lambda e, f: e.Plucked(f)),
            ("Brass", lambda e, f: e.Brass(f)),
            ("Saxofony", lambda e, f: e.Saxofony(f)),
            ("Rhodey", lambda e, f: e.Rhodey(f)),
            ("BeeThree", lambda e, f: e.BeeThree(f)),
            ("ModalBar", lambda e, f: e.ModalBar(f)),
        ):
            with self.subTest(name=name):
                a = render_inst(factory)
                b = render_inst(factory)
                self.assertEqual(a.shape, (19200,))
                np.testing.assert_array_equal(a, b)
                self.assertGreater(float(np.max(np.abs(a))), 0.01)

        # SinOsc still works alongside STK
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        clar = engine.Clarinet(220)
        osc >> engine.Gain(0.1) >> engine.dac
        clar >> engine.Gain(0.1) >> engine.dac
        clar.noteOn(0.5)
        buf = engine.render(2400)
        self.assertGreater(float(np.max(np.abs(buf))), 0.05)

    def test_stk_control_change(self):
        def render_bottle(mid_noise=None):
            engine = AudioEngine(48_000)
            bottle = engine.BlowBotl(196)
            bottle >> engine.Gain(0.3) >> engine.dac
            clock = Clock(sample_rate=48_000)

            def phrase():
                # Laddu breathes the bottle; junnu holds pitch while CC shapes noise.
                bottle.noteOn(0.65)
                yield 100 * ms
                if mid_noise is not None:
                    bottle.controlChange(4, mid_noise)
                yield 200 * ms
                bottle.noteOff(0.4)
                yield 50 * ms

            clock.spork(phrase())
            return engine.render_while(clock, until=_zero() + 350 * ms)

        quiet = render_bottle(mid_noise=8.0)
        noisy = render_bottle(mid_noise=100.0)
        again = render_bottle(mid_noise=100.0)
        self.assertEqual(noisy.shape, (16800,))
        np.testing.assert_array_equal(noisy, again)
        self.assertFalse(np.array_equal(quiet, noisy))
        self.assertGreater(float(np.max(np.abs(noisy))), 0.01)

        # Camel + snake aliases on Clarinet reed stiffness
        engine = AudioEngine(48_000)
        clar = engine.Clarinet(220)
        clar >> engine.Gain(0.2) >> engine.dac
        clar.noteOn(0.5)
        clar.controlChange(2, 64)
        clar.control_change(2, 32.0)
        clar.noteOff(0.5)

        # Value / type guards
        with self.assertRaises(ValueError):
            clar.controlChange(2, -1.0)
        with self.assertRaises(ValueError):
            clar.control_change(4, 128.5)
        with self.assertRaises(TypeError):
            clar.controlChange(True, 64)
        with self.assertRaises(TypeError):
            clar.controlChange(2.5, 64)

        # Plucked has no mapped CCs — call is accepted (STK base no-op)
        pluck = engine.Plucked(220)
        pluck.controlChange(4, 64)

        # Rhodey FM modulator index (CC 2) changes the render deterministically
        def render_rhodey(mod_index):
            eng = AudioEngine(48_000)
            rh = eng.Rhodey(261.63)
            rh >> eng.Gain(0.35) >> eng.dac
            clk = Clock(sample_rate=48_000)

            def phrase():
                # junnu taps the Rhodes; Laddu rolls the modulator index mid-hold.
                rh.noteOn(0.7)
                yield 80 * ms
                rh.controlChange(2, mod_index)
                yield 220 * ms
                rh.noteOff(0.4)
                yield 50 * ms

            clk.spork(phrase())
            return eng.render_while(clk, until=_zero() + 350 * ms)

        soft = render_rhodey(10.0)
        bright = render_rhodey(100.0)
        bright_again = render_rhodey(100.0)
        np.testing.assert_array_equal(bright, bright_again)
        self.assertFalse(np.array_equal(soft, bright))
        self.assertGreater(float(np.max(np.abs(bright))), 0.01)

        # BeeThree accepts the shared FM CC map
        organ = engine.BeeThree(196)
        organ.noteOn(0.5)
        organ.controlChange(4, 64)
        organ.noteOff(0.5)

        # ModalBar preset (CC 16) changes the render deterministically
        def render_modal(preset):
            eng = AudioEngine(48_000)
            bar = eng.ModalBar(220)
            bar >> eng.Gain(0.4) >> eng.dac
            clk = Clock(sample_rate=48_000)

            def phrase():
                # junnu strikes the bar; Laddu flips the modal preset mid-decay.
                bar.controlChange(16, preset)
                bar.noteOn(0.7)
                yield 250 * ms
                bar.noteOff(0.5)
                yield 50 * ms

            clk.spork(phrase())
            return eng.render_while(clk, until=_zero() + 300 * ms)

        marimba = render_modal(0.0)
        vibes = render_modal(1.0)
        vibes_again = render_modal(1.0)
        np.testing.assert_array_equal(vibes, vibes_again)
        self.assertFalse(np.array_equal(marimba, vibes))
        self.assertGreater(float(np.max(np.abs(marimba))), 0.01)

        # Stick hardness / position CCs are accepted
        bar = engine.ModalBar(196)
        bar.noteOn(0.6)
        bar.controlChange(2, 80)
        bar.control_change(4, 40)
        bar.noteOff(0.5)

        # Non-instrument rejects controlChange
        osc = engine.SinOsc(440)
        with self.assertRaises(TypeError):
            engine._raw.control_change(osc.id, 1, 64)

    def test_stk_nrev_and_chorus(self):
        def render_fx(factory, stereo=False):
            channels = 2 if stereo else 1
            engine = AudioEngine(48_000, channels=channels)
            osc = engine.SinOsc(440)
            fx = factory(engine)
            osc >> fx >> engine.Gain(0.35) >> engine.dac
            clock = Clock(sample_rate=48_000)

            def phrase():
                # dry-ish start then wetter after a shred wake
                fx.mix = 0.2
                yield 100 * ms
                fx.mix = 0.8
                yield 200 * ms

            clock.spork(phrase())
            return engine.render_while(clock, until=_zero() + 300 * ms)

        for name, factory in (
            ("NRev", lambda e: e.NRev(t60=0.8, mix=0.5)),
            ("JCRev", lambda e: e.JCRev(t60=0.8, mix=0.5)),
            ("PRCRev", lambda e: e.PRCRev(t60=0.8, mix=0.5)),
            ("Chorus", lambda e: e.Chorus(base_delay=2000, depth=0.3, frequency=2.0, mix=0.5)),
        ):
            with self.subTest(name=name):
                a = render_fx(factory)
                b = render_fx(factory)
                self.assertEqual(a.shape, (14400,))
                np.testing.assert_array_equal(a, b)
                self.assertGreater(float(np.max(np.abs(a))), 0.05)

        # Stereo path keeps distinct L/R from STK effects
        engine = AudioEngine(48_000, channels=2)
        osc = engine.SinOsc(330)
        rev = engine.NRev(t60=1.2, mix=1.0)
        osc >> rev >> engine.Gain(0.4) >> engine.dac
        stereo = engine.render(9600)
        self.assertEqual(stereo.shape, (9600, 2))
        self.assertGreater(float(np.max(np.abs(stereo))), 0.02)

        engine_jc = AudioEngine(48_000, channels=2)
        osc_jc = engine_jc.SinOsc(330)
        jcrev = engine_jc.JCRev(t60=1.2, mix=1.0)
        osc_jc >> jcrev >> engine_jc.Gain(0.4) >> engine_jc.dac
        jc_stereo = engine_jc.render(9600)
        self.assertEqual(jc_stereo.shape, (9600, 2))
        self.assertGreater(float(np.max(np.abs(jc_stereo))), 0.02)
        self.assertTrue(bool(np.any(np.abs(jc_stereo[:, 0] - jc_stereo[:, 1]) > 1e-6)))

        engine_prc = AudioEngine(48_000, channels=2)
        osc_prc = engine_prc.SinOsc(330)
        prcrev = engine_prc.PRCRev(t60=1.2, mix=1.0)
        osc_prc >> prcrev >> engine_prc.Gain(0.4) >> engine_prc.dac
        prc_stereo = engine_prc.render(9600)
        self.assertEqual(prc_stereo.shape, (9600, 2))
        self.assertGreater(float(np.max(np.abs(prc_stereo))), 0.02)
        self.assertTrue(bool(np.any(np.abs(prc_stereo[:, 0] - prc_stereo[:, 1]) > 1e-6)))

        engine2 = AudioEngine(48_000, channels=2)
        osc2 = engine2.SinOsc(330)
        chorus = engine2.Chorus(base_delay=1500, depth=0.4, frequency=1.2, mix=1.0)
        osc2 >> chorus >> engine2.Gain(0.4) >> engine2.dac
        chor = engine2.render(9600)
        self.assertEqual(chor.shape, (9600, 2))
        self.assertGreater(float(np.max(np.abs(chor))), 0.02)
        # Modulated delay lines should diverge L vs R at some sample.
        self.assertTrue(bool(np.any(np.abs(chor[:, 0] - chor[:, 1]) > 1e-6)))

        # Parameter setters
        rev.t60 = 0.5
        rev.mix = 0.25
        self.assertAlmostEqual(rev.t60, 0.5)
        self.assertAlmostEqual(rev.mix, 0.25)
        jcrev.t60 = 0.6
        jcrev.mix = 0.3
        self.assertAlmostEqual(jcrev.t60, 0.6)
        self.assertAlmostEqual(jcrev.mix, 0.3)
        prcrev.t60 = 0.7
        prcrev.mix = 0.35
        self.assertAlmostEqual(prcrev.t60, 0.7)
        self.assertAlmostEqual(prcrev.mix, 0.35)
        chorus.depth = 0.1
        chorus.frequency = 3.0
        chorus.mix = 0.4
        self.assertAlmostEqual(chorus.depth, 0.1)
        self.assertAlmostEqual(chorus.frequency, 3.0)
        self.assertAlmostEqual(chorus.mix, 0.4)

        # Dry mix≈0 should track the input closely for a short burst
        for name, factory in (
            ("NRev", lambda e: e.NRev(t60=1.0, mix=0.0)),
            ("JCRev", lambda e: e.JCRev(t60=1.0, mix=0.0)),
            ("PRCRev", lambda e: e.PRCRev(t60=1.0, mix=0.0)),
        ):
            with self.subTest(dry=name):
                engine3 = AudioEngine(48_000)
                osc3 = engine3.SinOsc(440)
                dry = factory(engine3)
                osc3 >> dry >> engine3.Gain(0.5) >> engine3.dac
                dry_buf = engine3.render(2400)
                engine4 = AudioEngine(48_000)
                osc4 = engine4.SinOsc(440)
                osc4 >> engine4.Gain(0.5) >> engine4.dac
                plain = engine4.render(2400)
                np.testing.assert_allclose(dry_buf, plain, atol=1e-5)

    def test_quickstart_laddu_meow_exact(self):
        """Exact docs/quickstart “audio on the same clock” snippet — play + WAV."""
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        env = engine.ADSR(0.01, 0.1, 0.3, 0.2)
        osc >> env >> engine.Gain(0.35) >> engine.dac

        clock = Clock(sample_rate=48_000)

        def laddu_meow():
            env.keyOn()
            yield 300 * ms
            env.keyOff()
            yield 300 * ms

        with clock:
            spork(laddu_meow)
        buf = engine.render_while(clock, until=Time(0) + 600 * ms)
        self.assertEqual(buf.shape, (28_800,))
        peak = float(np.max(np.abs(buf)))
        self.assertGreater(peak, 0.1)
        self.assertLess(float(abs(buf[0])), 0.02)

        try:
            play_buf(buf, engine.sample_rate)
        except RuntimeError:
            pass

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "beep.wav"
            write_wav(path, buf, engine.sample_rate)
            self.assertGreater(path.stat().st_size, 44)

    def test_laddu_meow_yield_and_await_sugar(self):
        """Meow via yield/await spork sugar (including parameterized children)."""

        def render_with(spawn):
            engine = AudioEngine(48_000)
            osc = engine.SinOsc(440)
            env = engine.ADSR(0.01, 0.1, 0.3, 0.2)
            osc >> env >> engine.Gain(0.35) >> engine.dac
            clock = Clock(sample_rate=48_000)
            spawn(engine, env, clock)
            buf = engine.render_while(clock, until=Time(0) + 600 * ms)
            return float(np.max(np.abs(buf)))

        def via_yield_params(_engine, env, clock):
            def meow(hold, release):
                env.keyOn()
                yield hold
                env.keyOff()
                yield release

            def host():
                s = yield meow(300 * ms, 300 * ms)
                yield from s.join()

            clock.spork(host())

        def via_await_params(_engine, env, clock):
            from torq import shred

            @shred
            async def meow(hold, release):
                env.keyOn()
                await (~hold)
                env.keyOff()
                await (~release)

            async def host():
                s = await meow(300 * ms, 300 * ms)
                await s.join()

            with clock:
                spork(host)

        self.assertGreater(render_with(via_yield_params), 0.1)
        self.assertGreater(render_with(via_await_params), 0.1)
