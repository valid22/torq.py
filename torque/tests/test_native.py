"""Native sample-counter queue, driven from Python with no callback."""

import unittest
from pathlib import Path

from torque import Time, ms, second
from torque.examples import run_metronome, run_two_shreds
from torque.native_clock import NativeClock


def _zero():
    return Time(0)


class NativeClockTest(unittest.TestCase):
    def test_metronome_and_two_shreds_match_python(self):
        native = NativeClock()
        hits = run_metronome(native)
        self.assertEqual(
            hits,
            [
                _zero(),
                _zero() + 500 * ms,
                _zero() + second,
                _zero() + 1500 * ms,
            ],
        )
        self.assertEqual(native.now - hits[0], 2 * second)

        log = run_two_shreds(NativeClock())
        self.assertEqual(
            log,
            [
                ("junnu", _zero()),
                ("Laddu", _zero()),
                ("junnu", _zero() + second),
                ("Laddu", _zero() + second),
            ],
        )

    def test_same_wake_creation_order(self):
        clock = NativeClock()
        log = []

        def a():
            yield 2 * second
            log.append("a")

        def b():
            yield second
            yield second
            log.append("b")

        def c():
            yield 2 * second
            log.append("c")

        clock.spork(a())
        clock.spork(b())
        clock.spork(c())
        clock.run(until=_zero() + 2 * second)
        self.assertEqual(log, ["a", "b", "c"])
        self.assertEqual(clock.now, _zero() + 2 * second)

    def test_zero_yield_does_not_cut_in_front(self):
        clock = NativeClock()
        log = []

        def a():
            log.append("a1")
            yield 0 * second
            log.append("a2")

        def b():
            log.append("b")
            yield second

        clock.spork(a())
        clock.spork(b())
        clock.run(until=_zero())
        self.assertEqual(log, ["a1", "b", "a2"])
        self.assertEqual(clock.now, _zero())

    def test_rejects_fractional_sample_and_negative_advance(self):
        clock = NativeClock(sample_rate=44100)
        self.assertEqual(44100 * clock.samp, second)
        with self.assertRaisesRegex(TypeError, "integer number of samples"):
            clock.advance(ms)
        plain = NativeClock()
        with self.assertRaisesRegex(TypeError, "advance"):
            plain.advance(ms - second)

    def test_extension_source_does_not_call_python_or_sleep(self):
        source = Path(__file__).resolve().parents[1].joinpath("native", "vm.cpp").read_text()
        for banned in (
            "PyObject_Call",
            "PyEval_",
            "usleep",
            "nanosleep",
            "sleep_for",
            "this_thread",
            "time.sleep",
        ):
            self.assertNotIn(banned, source)
