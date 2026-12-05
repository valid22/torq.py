"""SimClock: fixed dt, step hooks, frame accumulator, and replay-stable order."""

import unittest
from fractions import Fraction

from torq import Dur, SimClock, Time, lerp, ms, now, second, spork
from torq.examples import run_two_shreds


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

    def test_accumulator_and_alpha_start_at_zero(self):
        sim = SimClock(second / 60)
        self.assertEqual(sim.accumulator, Dur(0))
        self.assertEqual(sim.alpha, Fraction(0))

    def test_frame_partial_then_full_updates_and_renders(self):
        sim = SimClock(second)
        log = []

        @sim.on_update
        def physics():
            log.append(("update", sim.tick, sim.now))

        @sim.on_render
        def draw():
            log.append(("render", sim.alpha, sim.accumulator, sim.tick))

        self.assertEqual(sim.frame(500 * ms), 0)
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.now, _zero())
        self.assertEqual(sim.alpha, Fraction(1, 2))
        self.assertEqual(sim.accumulator, 500 * ms)

        self.assertEqual(sim.frame(500 * ms), 1)
        self.assertEqual(sim.tick, 1)
        self.assertEqual(sim.now, _zero() + second)
        self.assertEqual(sim.alpha, Fraction(0))
        self.assertEqual(sim.accumulator, Dur(0))

        self.assertEqual(
            log,
            [
                ("render", Fraction(1, 2), 500 * ms, 0),
                ("update", 1, _zero() + second),
                ("render", Fraction(0), Dur(0), 1),
            ],
        )

    def test_frame_drains_multiple_substeps_then_leftover_alpha(self):
        sim = SimClock(100 * ms)
        updates = []
        renders = []

        sim.on_step(lambda: updates.append((sim.tick, sim.now)))
        sim.on_render(lambda: renders.append((sim.alpha, sim.accumulator, sim.tick)))

        # 250 ms → two updates (200 ms), leftover 50 ms → alpha 1/2.
        self.assertEqual(sim.frame(250 * ms), 2)
        self.assertEqual(sim.tick, 2)
        self.assertEqual(sim.now, _zero() + 200 * ms)
        self.assertEqual(sim.alpha, Fraction(1, 2))
        self.assertEqual(
            updates,
            [
                (1, _zero() + 100 * ms),
                (2, _zero() + 200 * ms),
            ],
        )
        self.assertEqual(renders, [(Fraction(1, 2), 50 * ms, 2)])

    def test_frame_max_steps_leaves_remainder_in_accumulator(self):
        sim = SimClock(second)
        self.assertEqual(sim.frame(5 * second, max_steps=2), 2)
        self.assertEqual(sim.tick, 2)
        self.assertEqual(sim.accumulator, 3 * second)
        # Next frame with room drains the backlog.
        self.assertEqual(sim.frame(0 * second, max_steps=10), 3)
        self.assertEqual(sim.tick, 5)
        self.assertEqual(sim.accumulator, Dur(0))

    def test_on_update_aliases_on_step_registration(self):
        sim = SimClock(second)
        log = []
        sim.on_update(lambda: log.append("u"))
        sim.on_step(lambda: log.append("s"))
        sim.step(1)
        self.assertEqual(log, ["u", "s"])

    def test_render_hooks_registration_order_and_not_on_step(self):
        sim = SimClock(second)
        log = []
        sim.on_render(lambda: log.append("r1"))
        sim.on_render(lambda: log.append("r2"))
        sim.step(1)
        self.assertEqual(log, [])
        sim.frame(0 * second)
        self.assertEqual(log, ["r1", "r2"])

    def test_frame_binds_clock_for_render_hooks(self):
        sim = SimClock(second)
        seen = []

        @sim.on_render
        def draw():
            seen.append(now())

        with sim:
            sim.frame(0 * second)
        self.assertEqual(seen, [_zero()])

    def test_frame_shreds_before_update_hooks(self):
        sim = SimClock(second)
        log = []

        def voice():
            log.append(("shred", sim.now))
            yield second
            log.append(("shred", sim.now))

        sim.on_update(lambda: log.append(("update", sim.tick)))
        sim.on_render(lambda: log.append(("render", sim.tick, sim.alpha)))
        sim.spork(voice())
        sim.frame(second)
        self.assertEqual(
            log,
            [
                ("shred", _zero()),
                ("shred", _zero() + second),
                ("update", 1),
                ("render", 1, Fraction(0)),
            ],
        )

    def test_frame_replay_stable(self):
        def trace():
            sim = SimClock(50 * ms)
            log = []
            sim.on_update(lambda: log.append(("u", sim.tick)))
            sim.on_render(lambda: log.append(("r", sim.alpha, sim.tick)))
            sim.frame(75 * ms)
            sim.frame(100 * ms)
            return log, sim.now, sim.tick, sim.accumulator

        self.assertEqual(trace(), trace())

    def test_illegal_frame(self):
        sim = SimClock(second)
        with self.assertRaisesRegex(TypeError, "elapsed"):
            sim.frame(1)
        with self.assertRaisesRegex(TypeError, "negative"):
            sim.frame(-second)
        with self.assertRaisesRegex(TypeError, "max_steps"):
            sim.frame(second, max_steps=1.5)
        with self.assertRaisesRegex(ValueError, "max_steps"):
            sim.frame(second, max_steps=-1)

        def from_shred():
            sim.frame(second)
            if False:
                yield second

        sim.spork(from_shred())
        with self.assertRaisesRegex(TypeError, "frame"):
            sim.run()

    def test_frame_reentry_from_render_rejected(self):
        sim = SimClock(second)

        @sim.on_render
        def bad():
            sim.frame(0 * second)

        with self.assertRaisesRegex(RuntimeError, "re-entered"):
            sim.frame(0 * second)

    def test_step_from_render_rejected(self):
        sim = SimClock(second)

        @sim.on_render
        def bad():
            sim.step(1)

        with self.assertRaisesRegex(RuntimeError, "re-entered"):
            sim.frame(0 * second)

    def test_reset_restores_origin_after_frame_progress(self):
        sim = SimClock(second)
        sim.frame(sim.dt + sim.dt / 2)
        self.assertEqual(sim.tick, 1)
        self.assertEqual(sim.now, _zero() + second)
        self.assertEqual(sim.accumulator, 500 * ms)
        self.assertEqual(sim.alpha, Fraction(1, 2))

        sim.reset()
        self.assertEqual(sim.now, Time(0))
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.accumulator, Dur(0))
        self.assertEqual(sim.alpha, Fraction(0))

    def test_reset_keeps_hooks_and_replays_identical_frames(self):
        sim = SimClock(100 * ms)
        log = []

        @sim.on_update
        def junnu_physics():
            log.append(("update", sim.tick, sim.now))

        @sim.on_render
        def laddu_draw():
            log.append(("render", sim.alpha, sim.accumulator, sim.tick))

        def run_frames():
            log.clear()
            sim.frame(150 * ms)
            sim.frame(75 * ms)
            return list(log), sim.now, sim.tick, sim.accumulator, sim.alpha

        first = run_frames()
        sim.reset()
        second_run = run_frames()
        self.assertEqual(first, second_run)
        self.assertEqual(first[0][0], ("update", 1, _zero() + 100 * ms))

    def test_reset_drops_pending_shreds(self):
        sim = SimClock(second)
        log = []

        def junnu():
            log.append(("junnu", sim.now))
            yield second
            log.append(("after-yield", sim.now))
            yield second
            log.append(("should-not-run", sim.now))

        shred = sim.spork(junnu())
        sim.step(1)
        self.assertEqual(
            log,
            [("junnu", _zero()), ("after-yield", _zero() + second)],
        )
        # junnu is pending for a later wake; reset cancels via unspork path.
        sim.reset()
        self.assertEqual(sim.now, Time(0))
        self.assertEqual(sim.tick, 0)
        self.assertIsNone(sim.next_wake)
        self.assertTrue(shred.cancelled)
        self.assertEqual(sim._live, {})
        thread = shred.thread
        thread.join(timeout=1.0)
        self.assertFalse(thread.is_alive())
        log.clear()
        sim.step(2)
        self.assertEqual(log, [])

    def test_unspork_keeps_sim_hooks(self):
        sim = SimClock(second)
        hits = []

        @sim.on_step
        def laddu_hook():
            hits.append(sim.tick)

        def forever():
            while True:
                yield second

        shred = sim.spork(forever())
        sim.step(1)
        self.assertEqual(hits, [1])
        sim.unspork(shred)
        self.assertTrue(shred.cancelled)
        sim.step(2)
        self.assertEqual(hits, [1, 2, 3])

    def test_shred_group_owned_hooks_cleared_on_exit(self):
        sim = SimClock(second)
        hits = []

        with sim.shreds() as g:

            @g.on_step
            def laddu_owned():
                hits.append(sim.tick)

            def one():
                yield second

            g.spork(one())
            sim.step(1)
            self.assertEqual(hits, [1])

        sim.step(2)
        self.assertEqual(hits, [1])

    def test_shred_group_owned_render_hooks_cleared_on_exit(self):
        sim = SimClock(second)
        renders = []

        with sim.shreds() as g:

            @g.on_render
            def laddu_draw():
                renders.append(sim.tick)

            def one():
                yield second

            g.spork(one())
            sim.frame(second)
            self.assertEqual(renders, [1])

        sim.frame(second)
        self.assertEqual(renders, [1])

    def test_lerp_uses_alpha_when_t_omitted(self):
        sim = SimClock(second)
        seen = []

        @sim.on_render
        def laddu_draw():
            seen.append(lerp(0, 10))
            seen.append(sim.lerp(100, 200))

        with sim:
            sim.frame(500 * ms)
        self.assertEqual(seen, [Fraction(5), Fraction(150)])
        self.assertEqual(lerp(0, 10, Fraction(1, 4)), Fraction(5, 2))
        self.assertEqual(sim.lerp(0, 8, 0.5), 4.0)

    def test_lerp_without_t_needs_sim_clock(self):
        with self.assertRaisesRegex(RuntimeError, "no current clock"):
            lerp(0, 1)
        from torq import Clock

        with Clock():
            with self.assertRaisesRegex(TypeError, "SimClock"):
                lerp(0, 1)

    def test_reset_illegal_from_shred_or_reentry(self):
        sim = SimClock(second)

        def from_shred():
            sim.reset()
            if False:
                yield second

        sim.spork(from_shred())
        with self.assertRaisesRegex(TypeError, "reset"):
            sim.run()

        @sim.on_update
        def bad():
            sim.reset()

        with self.assertRaisesRegex(RuntimeError, "reset"):
            sim.step(1)

    def test_clear_hooks_stops_update_and_render(self):
        sim = SimClock(100 * ms)
        log = []

        @sim.on_update
        def junnu_physics():
            log.append(("update", sim.tick))

        @sim.on_render
        def laddu_draw():
            log.append(("render", sim.alpha))

        def wake():
            while True:
                log.append(("shred", sim.now))
                yield 100 * ms

        sim.spork(wake())
        sim.frame(150 * ms)
        self.assertEqual(
            log,
            [
                ("shred", _zero()),
                ("shred", _zero() + 100 * ms),
                ("update", 1),
                ("render", Fraction(1, 2)),
            ],
        )

        sim.clear_hooks()
        log.clear()
        sim.frame(100 * ms)
        # shreds still run; hooks do not (leftover acc 50ms + 100ms → one tick)
        self.assertEqual(log, [("shred", _zero() + 200 * ms)])

    def test_off_render_leaves_update_hooks(self):
        sim = SimClock(second)
        log = []

        @sim.on_update
        def junnu_physics():
            log.append("u")

        @sim.on_render
        def laddu_draw():
            log.append("r")

        @sim.on_render
        def other_draw():
            log.append("r2")

        sim.frame(sim.dt)
        self.assertEqual(log, ["u", "r", "r2"])

        # Laddu unsubscribes draw before a second scene.
        sim.off_render(laddu_draw)
        log.clear()
        sim.frame(sim.dt)
        self.assertEqual(log, ["u", "r2"])

        sim.off_update(junnu_physics)
        log.clear()
        sim.frame(sim.dt)
        self.assertEqual(log, ["r2"])

    def test_off_step_silent_when_absent(self):
        sim = SimClock(second)

        def missing():
            pass

        # proposal: silent no-op if absent
        self.assertIs(sim.off_step(missing), missing)
        self.assertIs(sim.off_render(missing), missing)
        sim.step(1)  # still fine with empty hook lists

    def test_reset_preserves_hooks_clear_then_reset_empties(self):
        sim = SimClock(100 * ms)
        log = []

        @sim.on_update
        def junnu_physics():
            log.append(("u", sim.tick))

        @sim.on_render
        def laddu_draw():
            log.append(("r", sim.alpha))

        sim.frame(150 * ms)
        self.assertEqual(log, [("u", 1), ("r", Fraction(1, 2))])

        sim.reset()
        log.clear()
        sim.frame(150 * ms)
        self.assertEqual(log, [("u", 1), ("r", Fraction(1, 2))])

        sim.clear_hooks()
        sim.reset()
        self.assertEqual(sim.now, Time(0))
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.accumulator, Dur(0))
        log.clear()
        sim.frame(150 * ms)
        self.assertEqual(log, [])

    def test_clear_hooks_selective_flags(self):
        sim = SimClock(second)
        log = []
        sim.on_update(lambda: log.append("u"))
        sim.on_render(lambda: log.append("r"))

        sim.clear_hooks(update=True, render=False)
        sim.frame(sim.dt)
        self.assertEqual(log, ["r"])

        log.clear()
        sim.on_update(lambda: log.append("u2"))
        sim.clear_hooks(update=False, render=True)
        sim.frame(sim.dt)
        self.assertEqual(log, ["u2"])

    def test_clear_hooks_illegal_from_shred_or_reentry(self):
        sim = SimClock(second)

        def from_shred():
            sim.clear_hooks()
            if False:
                yield second

        sim.spork(from_shred())
        with self.assertRaisesRegex(TypeError, "clear hooks"):
            sim.run()

        @sim.on_update
        def bad_clear():
            sim.clear_hooks()

        with self.assertRaisesRegex(RuntimeError, "clear hooks"):
            sim.step(1)

        sim2 = SimClock(second)

        @sim2.on_render
        def bad_off():
            sim2.off_render(bad_off)

        with self.assertRaisesRegex(RuntimeError, "unregister a render hook"):
            sim2.frame(0 * second)

    def test_pause_freezes_step_and_frame(self):
        sim = SimClock(100 * ms)
        log = []

        def junnu_chase():
            while True:
                log.append(("chase", sim.now, sim.tick))
                yield 100 * ms

        @sim.on_update
        def junnu_physics():
            log.append(("update", sim.tick))

        @sim.on_render
        def laddu_draw():
            log.append(("render", sim.alpha, sim.accumulator))

        sim.spork(junnu_chase())
        self.assertEqual(sim.frame(150 * ms), 1)
        self.assertEqual(sim.tick, 1)
        self.assertEqual(sim.accumulator, 50 * ms)
        self.assertEqual(sim.alpha, Fraction(1, 2))
        before = (sim.now, sim.tick, sim.accumulator, sim.alpha, list(log))

        # junnu freezes the chase while Laddu inspects alpha.
        sim.pause()
        self.assertTrue(sim.paused)
        self.assertEqual(sim.frame(200 * ms), 0)
        self.assertEqual(sim.step(5), 0)
        self.assertEqual(sim.run_ticks(3), 0)
        self.assertEqual(
            (sim.now, sim.tick, sim.accumulator, sim.alpha, log),
            before,
        )
        self.assertEqual(before[3], Fraction(1, 2))

        sim.resume()
        self.assertFalse(sim.paused)
        self.assertEqual(sim.frame(50 * ms), 1)
        self.assertEqual(sim.tick, 2)
        self.assertEqual(sim.now, _zero() + 200 * ms)
        self.assertEqual(sim.accumulator, Dur(0))
        self.assertIn(("update", 2), log)
        self.assertIn(("render", Fraction(0), Dur(0)), log)

    def test_paused_property_setter(self):
        sim = SimClock(second)
        sim.paused = True
        self.assertEqual(sim.step(2), 0)
        self.assertEqual(sim.tick, 0)
        sim.paused = False
        self.assertEqual(sim.step(1), 1)
        self.assertEqual(sim.tick, 1)
        with self.assertRaisesRegex(TypeError, "paused"):
            sim.paused = 1

    def test_timescale_scales_frame_not_step(self):
        sim = SimClock(100 * ms)
        updates = []
        sim.on_update(lambda: updates.append(sim.tick))

        sim.timescale = 2.0
        # wall/logical elapsed of one dt → two fixed ticks
        self.assertEqual(sim.frame(100 * ms), 2)
        self.assertEqual(sim.tick, 2)
        self.assertEqual(sim.accumulator, Dur(0))
        self.assertEqual(updates, [1, 2])

        updates.clear()
        sim.timescale = 0.5
        # 200 ms * 0.5 → one tick
        self.assertEqual(sim.frame(200 * ms), 1)
        self.assertEqual(sim.tick, 3)
        self.assertEqual(updates, [3])

        # step ignores timescale
        sim.timescale = 4.0
        self.assertEqual(sim.step(1), 1)
        self.assertEqual(sim.tick, 4)

    def test_timescale_zero_freezes_frame_only(self):
        sim = SimClock(second)
        log = []
        sim.on_update(lambda: log.append("u"))
        sim.on_render(lambda: log.append("r"))

        sim.timescale = 0
        snap = (sim.now, sim.tick, sim.accumulator)
        self.assertEqual(sim.frame(5 * second), 0)
        self.assertEqual((sim.now, sim.tick, sim.accumulator), snap)
        self.assertEqual(log, [])

        # step still advances when timescale is 0
        self.assertEqual(sim.step(1), 1)
        self.assertEqual(sim.tick, 1)
        self.assertEqual(log, ["u"])

    def test_paused_wins_over_timescale(self):
        sim = SimClock(100 * ms)
        sim.timescale = 2.0
        sim.pause()
        self.assertEqual(sim.frame(100 * ms), 0)
        self.assertEqual(sim.step(1), 0)
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.accumulator, Dur(0))

    def test_reset_preserves_pause_and_timescale(self):
        sim = SimClock(100 * ms)
        sim.timescale = 2.0
        sim.frame(100 * ms)
        self.assertEqual(sim.tick, 2)
        sim.pause()
        sim.reset()
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.now, Time(0))
        self.assertTrue(sim.paused)
        self.assertEqual(sim.timescale, 2.0)
        self.assertEqual(sim.frame(100 * ms), 0)
        sim.resume()
        self.assertEqual(sim.frame(100 * ms), 2)

    def test_illegal_timescale(self):
        sim = SimClock(second)
        with self.assertRaisesRegex(TypeError, "timescale"):
            sim.timescale = True
        with self.assertRaisesRegex(TypeError, "timescale"):
            sim.timescale = "fast"
        with self.assertRaisesRegex(ValueError, "non-negative"):
            sim.timescale = -1

    def test_pause_timescale_illegal_from_shred_or_reentry(self):
        sim = SimClock(second)

        def from_shred():
            sim.pause()
            if False:
                yield second

        sim.spork(from_shred())
        with self.assertRaisesRegex(TypeError, "pause"):
            sim.run()

        sim2 = SimClock(second)

        def from_shred_ts():
            sim2.timescale = 2.0
            if False:
                yield second

        sim2.spork(from_shred_ts())
        with self.assertRaisesRegex(TypeError, "set timescale"):
            sim2.run()

        sim3 = SimClock(second)

        @sim3.on_update
        def bad_pause():
            sim3.pause()

        with self.assertRaisesRegex(RuntimeError, "pause"):
            sim3.step(1)

        sim4 = SimClock(second)

        @sim4.on_render
        def bad_ts():
            sim4.timescale = 0.5

        with self.assertRaisesRegex(RuntimeError, "set timescale"):
            sim4.frame(0 * second)

        sim5 = SimClock(second)

        @sim5.on_update
        def bad_resume():
            sim5.resume()

        with self.assertRaisesRegex(RuntimeError, "resume"):
            sim5.step(1)

    def test_set_dt_retunes_step_advance(self):
        # junnu retunes tick size mid-chase; Laddu's hook count matches new dt.
        sim = SimClock(100 * ms)
        updates = []

        @sim.on_update
        def laddu_count():
            updates.append((sim.tick, sim.now, sim.dt))

        sim.step(1)
        self.assertEqual(sim.now, _zero() + 100 * ms)
        self.assertEqual(sim.tick, 1)

        sim.set_dt(50 * ms)
        self.assertEqual(sim.dt, 50 * ms)
        sim.step(1)
        self.assertEqual(sim.now, _zero() + 150 * ms)
        self.assertEqual(sim.tick, 2)
        self.assertEqual(
            updates,
            [
                (1, _zero() + 100 * ms, 100 * ms),
                (2, _zero() + 150 * ms, 50 * ms),
            ],
        )

    def test_dt_setter_alias_and_frame_uses_new_quantum(self):
        sim = SimClock(100 * ms)
        updates = []

        @sim.on_update
        def laddu_count():
            updates.append(sim.tick)

        sim.frame(150 * ms)  # one tick @ 100ms, residual 50ms
        self.assertEqual(sim.tick, 1)
        self.assertEqual(sim.accumulator, 50 * ms)
        self.assertEqual(sim.alpha, Fraction(1, 2))

        sim.dt = 25 * ms  # keep residual; next frame can drain it
        self.assertEqual(sim.dt, 25 * ms)
        self.assertEqual(sim.accumulator, 50 * ms)
        self.assertEqual(sim.alpha, Fraction(2, 1))  # residual >= new dt

        steps = sim.frame(0 * ms)  # drain leftover under new quantum
        self.assertEqual(steps, 2)
        self.assertEqual(sim.tick, 3)
        self.assertEqual(sim.now, _zero() + 100 * ms + 50 * ms)
        self.assertEqual(sim.accumulator, Dur(0))
        self.assertEqual(updates, [1, 2, 3])

    def test_set_dt_keeps_residual_across_shrink_and_grow(self):
        sim = SimClock(100 * ms)
        sim.frame(75 * ms)
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.accumulator, 75 * ms)

        sim.set_dt(200 * ms)  # residual stays; not enough for a tick yet
        self.assertEqual(sim.accumulator, 75 * ms)
        self.assertEqual(sim.frame(0 * ms), 0)
        self.assertEqual(sim.tick, 0)

        sim.set_dt(50 * ms)  # residual now covers one tick
        self.assertEqual(sim.frame(0 * ms), 1)
        self.assertEqual(sim.tick, 1)
        self.assertEqual(sim.accumulator, 25 * ms)
        self.assertEqual(sim.now, _zero() + 50 * ms)

    def test_reset_preserves_dt(self):
        sim = SimClock(100 * ms)
        sim.set_dt(40 * ms)
        sim.step(2)
        sim.reset()
        self.assertEqual(sim.dt, 40 * ms)
        self.assertEqual(sim.tick, 0)
        self.assertEqual(sim.now, Time(0))
        sim.step(1)
        self.assertEqual(sim.now, _zero() + 40 * ms)

    def test_illegal_set_dt(self):
        sim = SimClock(second)
        with self.assertRaisesRegex(TypeError, "dt"):
            sim.set_dt(1)
        with self.assertRaisesRegex(ValueError, "positive"):
            sim.set_dt(0 * second)
        with self.assertRaisesRegex(ValueError, "positive"):
            sim.dt = -second

    def test_set_dt_illegal_from_shred_or_reentry(self):
        sim = SimClock(second)

        def from_shred():
            sim.set_dt(50 * ms)
            if False:
                yield second

        sim.spork(from_shred())
        with self.assertRaisesRegex(TypeError, "set dt"):
            sim.run()

        sim2 = SimClock(second)

        def from_shred_assign():
            sim2.dt = 50 * ms
            if False:
                yield second

        sim2.spork(from_shred_assign())
        with self.assertRaisesRegex(TypeError, "set dt"):
            sim2.run()

        sim3 = SimClock(second)

        @sim3.on_update
        def bad_set_dt():
            sim3.set_dt(10 * ms)

        with self.assertRaisesRegex(RuntimeError, "set dt"):
            sim3.step(1)

        sim4 = SimClock(second)

        @sim4.on_render
        def bad_assign():
            sim4.dt = 10 * ms

        with self.assertRaisesRegex(RuntimeError, "set dt"):
            sim4.frame(0 * second)

    def test_default_priority_preserves_registration_order(self):
        sim = SimClock(second)
        log = []

        sim.on_step(lambda: log.append("a"))
        sim.on_update(lambda: log.append("b"))

        @sim.on_step
        def c():
            log.append("c")

        sim.step(1)
        self.assertEqual(log, ["a", "b", "c"])

    def test_update_hooks_ascending_priority_then_registration(self):
        # junnu physics at default 0; Laddu prep at higher priority.
        sim = SimClock(second)
        log = []

        @sim.on_update(priority=10)
        def laddu_prep():
            log.append("laddu")

        @sim.on_update
        def junnu_physics():
            log.append("junnu")

        sim.on_step(lambda: log.append("mid"), priority=5)
        sim.on_update(lambda: log.append("early"), priority=-1)
        # Same priority: registration order (tie after junnu's default 0).
        sim.on_step(lambda: log.append("junnu2"))

        sim.step(1)
        self.assertEqual(log, ["early", "junnu", "junnu2", "mid", "laddu"])

    def test_render_hooks_ascending_priority_then_registration(self):
        sim = SimClock(second)
        log = []

        @sim.on_render(priority=2)
        def hud():
            log.append("hud")

        sim.on_render(lambda: log.append("world"))
        sim.on_render(lambda: log.append("fx"), priority=1)
        sim.on_render(lambda: log.append("world2"))

        sim.frame(0 * second)
        self.assertEqual(log, ["world", "world2", "fx", "hud"])

    def test_hook_priority_replay_stable_across_reset(self):
        sim = SimClock(second)
        log = []

        @sim.on_update(priority=1)
        def laddu():
            log.append(("u", "laddu", sim.tick))

        @sim.on_update(priority=0)
        def junnu():
            log.append(("u", "junnu", sim.tick))

        @sim.on_render(priority=5)
        def hud():
            log.append(("r", "hud", sim.alpha))

        @sim.on_render
        def scene():
            log.append(("r", "scene", sim.alpha))

        sim.frame(sim.dt / 2)
        first = list(log)
        sim.reset()
        log.clear()
        sim.frame(sim.dt / 2)
        self.assertEqual(log, first)
        self.assertEqual(
            first,
            [
                ("r", "scene", Fraction(1, 2)),
                ("r", "hud", Fraction(1, 2)),
            ],
        )

        sim.reset()
        log.clear()
        sim.frame(sim.dt)
        self.assertEqual(
            log,
            [
                ("u", "junnu", 1),
                ("u", "laddu", 1),
                ("r", "scene", Fraction(0)),
                ("r", "hud", Fraction(0)),
            ],
        )

    def test_off_step_matches_identity_with_priority(self):
        sim = SimClock(second)
        log = []

        def keep():
            log.append("keep")

        def drop():
            log.append("drop")

        sim.on_step(keep, priority=2)
        sim.on_step(drop, priority=0)
        self.assertIs(sim.off_step(drop), drop)
        sim.step(1)
        self.assertEqual(log, ["keep"])

        sim.off_render(lambda: None)  # silent no-op path still ok
        missing = lambda: None
        self.assertIs(sim.off_step(missing), missing)

    def test_illegal_hook_priority_type(self):
        sim = SimClock(second)
        with self.assertRaisesRegex(TypeError, "priority"):
            sim.on_step(lambda: None, priority=1.5)
        with self.assertRaisesRegex(TypeError, "priority"):
            sim.on_render(lambda: None, priority=True)
        with self.assertRaisesRegex(TypeError, "priority"):
            sim.on_update(priority="high")(lambda: None)

    def test_timescale_and_hook_callable_errors(self):
        import math

        sim = SimClock(second)
        with self.assertRaisesRegex(ValueError, "timescale must be finite"):
            sim.timescale = math.inf
        with self.assertRaisesRegex(TypeError, "step hook must be callable"):
            sim.on_step(1)  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "render hook must be callable"):
            sim.on_render("nope")  # type: ignore[arg-type]
        self.assertIn("SimClock(", repr(sim))
