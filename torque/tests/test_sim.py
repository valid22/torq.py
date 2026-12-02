"""SimClock: fixed dt, step hooks, and replay-stable ordering with shreds."""

import unittest

from torque import SimClock, Time, ms, now, second, spork
from torque.examples import run_two_shreds


def _zero():
    return Time(0)


class SimClockTest(unittest.TestCase):
    def test_dt_and_tick_start(self):
        sim = SimClock(second / 60)
        self.assertEqual(sim.dt, second / 60)
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.now, _zero())
        self.assertEqual(sim.sample_rate, 48000)

    def test_step_lands_on_exact_multiples(self):
        dt = second / 60
        sim = SimClock(dt)
        sim.step(1)
        self.assertEqual(sim.tick, 1)
        self.assertEqual(sim.now, _zero() + dt)
        sim.step(59)
        self.assertEqual(sim.tick, 60)
        self.assertEqual(sim.now, _zero() + second)
        # From origin: no accumulated error vs repeated add.
        self.assertEqual(sim.now, _zero() + 60 * dt)

    def test_run_ticks_alias(self):
        sim = SimClock(10 * ms)
        sim.run_ticks(3)
        self.assertEqual(sim.tick, 3)
        self.assertEqual(sim.now, _zero() + 30 * ms)

    def test_hooks_run_after_shreds_at_boundary(self):
        sim = SimClock(second)
        log = []

        def voice(name):
            log.append((name, sim.now))
            yield second
            log.append((name, sim.now))

        @sim.on_step
        def hook():
            log.append(("hook", sim.now, sim.tick))

        sim.spork(voice("junnu"))
        sim.spork(voice("Laddu"))
        sim.step(1)
        self.assertEqual(
            log,
            [
                ("junnu", _zero()),
                ("Laddu", _zero()),
                ("junnu", _zero() + second),
                ("Laddu", _zero() + second),
                ("hook", _zero() + second, 1),
            ],
        )
        self.assertEqual(sim.tick, 1)
        self.assertEqual(sim.now, _zero() + second)

    def test_hook_registration_order_is_stable(self):
        sim = SimClock(second)
        log = []

        sim.on_step(lambda: log.append("a"))
        sim.on_step(lambda: log.append("b"))

        @sim.on_step
        def c():
            log.append("c")

        sim.step(2)
        self.assertEqual(log, ["a", "b", "c", "a", "b", "c"])

    def test_hooks_bind_current_clock_for_spork_and_now(self):
        sim = SimClock(second)
        log = []

        def child():
            log.append(("child", now()))
            yield 0 * second

        @sim.on_step
        def parent():
            log.append(("hook", now(), sim.tick))
            spork(child)

        with sim:
            sim.step(1)
        # Zero-yield child is scheduled at this now; drain it.
        sim.run(until=sim.now)
        self.assertEqual(
            log,
            [
                ("hook", _zero() + second, 1),
                ("child", _zero() + second),
            ],
        )

    def test_shred_every_dt_interleaves_before_hooks(self):
        sim = SimClock(500 * ms)
        log = []

        def pulse():
            while True:
                log.append(("pulse", sim.now))
                yield sim.dt

        sim.on_step(lambda: log.append(("hook", sim.now, sim.tick)))
        sim.spork(pulse())
        sim.step(2)
        self.assertEqual(
            log,
            [
                ("pulse", _zero()),
                ("pulse", _zero() + 500 * ms),
                ("hook", _zero() + 500 * ms, 1),
                ("pulse", _zero() + second),
                ("hook", _zero() + second, 2),
            ],
        )

    def test_two_runs_match_replay(self):
        def trace():
            sim = SimClock(100 * ms)
            log = []

            def a():
                for _ in range(2):
                    log.append(("a", sim.now))
                    yield 200 * ms

            def b():
                for _ in range(2):
                    log.append(("b", sim.now))
                    yield 200 * ms

            sim.on_step(lambda: log.append(("h", sim.tick)))
            sim.spork(a())
            sim.spork(b())
            sim.step(4)
            return log, sim.now, sim.tick

        self.assertEqual(trace(), trace())

    def test_inherits_shred_creation_order(self):
        self.assertEqual(run_two_shreds(SimClock(second)), run_two_shreds(SimClock(second)))

    def test_illegal_dt_and_step(self):
        with self.assertRaisesRegex(TypeError, "dt"):
            SimClock(1)
        with self.assertRaisesRegex(ValueError, "positive"):
            SimClock(0 * second)
        with self.assertRaisesRegex(ValueError, "positive"):
            SimClock(-second)

        sim = SimClock(second)
        with self.assertRaisesRegex(TypeError, "int"):
            sim.step(1.5)
        with self.assertRaisesRegex(ValueError, "non-negative"):
            sim.step(-1)

        def from_shred():
            sim.step(1)
            if False:
                yield second

        sim.spork(from_shred())
        with self.assertRaisesRegex(TypeError, "step"):
            sim.run()

    def test_step_reentry_from_hook_rejected(self):
        sim = SimClock(second)

        @sim.on_step
        def bad():
            sim.step(1)

        with self.assertRaisesRegex(RuntimeError, "re-entered"):
            sim.step(1)
