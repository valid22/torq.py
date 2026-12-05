"""Logical clock: type of advance, metronome, and deterministic shred order."""

import sys
import time
import unittest
from pathlib import Path

from torq import Clock, Join, ShredGroup, Time, minute, ms, now, samp, second, shreds, spork
from torq.examples import run_metronome, run_two_shreds


def _zero():
    return Time(0)


class ClockTest(unittest.TestCase):
    def test_now_starts_at_zero_and_samp_is_exact(self):
        clock = Clock()
        self.assertEqual(clock.now, _zero())
        self.assertEqual(clock.sample_rate, 48000)
        self.assertEqual(clock.samp, samp)
        self.assertEqual(clock.second, second)
        self.assertEqual(clock.ms, ms)
        self.assertEqual(clock.minute, minute)
        self.assertEqual(48000 * clock.samp, second)
        odd = Clock(sample_rate=44100)
        self.assertEqual(44100 * odd.samp, second)
        self.assertEqual(ms / odd.samp, __import__("fractions").Fraction(441, 10))
        odd.advance(ms)
        self.assertEqual(odd.now, _zero() + ms)
        odd.advance(1000 * odd.samp)
        self.assertEqual(odd.now, _zero() + ms + 1000 * odd.samp)

    def test_metronome_example(self):
        clock = Clock()
        hits = run_metronome(clock)
        self.assertEqual(
            hits,
            [
                _zero(),
                _zero() + 500 * ms,
                _zero() + second,
                _zero() + 1500 * ms,
            ],
        )
        self.assertEqual(clock.now - hits[0], 2 * second)

    def test_two_shreds_wake_together_in_creation_order(self):
        clock = Clock()
        log = run_two_shreds(clock)
        self.assertEqual(
            log,
            [
                ("junnu", _zero()),
                ("Laddu", _zero()),
                ("junnu", _zero() + second),
                ("Laddu", _zero() + second),
            ],
        )
        self.assertEqual(clock.now, _zero() + 2 * second)

    def test_same_wake_keeps_creation_order_when_scheduled_later(self):
        clock = Clock()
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

        first = clock.spork(a())
        second_shred = clock.spork(b())
        third = clock.spork(c())
        self.assertEqual((first.index, second_shred.index, third.index), (0, 1, 2))
        clock.run(until=_zero() + 2 * second)
        self.assertEqual(log, ["a", "b", "c"])
        self.assertEqual(clock.now, _zero() + 2 * second)

    def test_zero_yield_does_not_cut_in_front(self):
        clock = Clock()
        log = []

        def a():
            log.append("a1")
            yield 0 * second
            log.append("a2")
            yield 0 * second
            log.append("a3")

        def b():
            log.append("b1")
            yield 0 * second
            log.append("b2")

        clock.spork(a())
        clock.spork(b())
        clock.run()
        self.assertEqual(log, ["a1", "b1", "a2", "b2", "a3"])
        self.assertEqual(clock.now, _zero())

    def test_advance_from_shred_matches_yield(self):
        clock = Clock()
        log = []

        def low():
            log.append(("low", clock.now))
            clock.advance(second)
            log.append(("low", clock.now))
            if False:
                yield second

        def high():
            log.append(("high", clock.now))
            clock.advance(second)
            log.append(("high", clock.now))
            if False:
                yield second

        clock.spork(low())
        clock.spork(high())
        clock.run()
        self.assertEqual(
            log,
            [
                ("low", _zero()),
                ("high", _zero()),
                ("low", _zero() + second),
                ("high", _zero() + second),
            ],
        )

    def test_zero_advance_waits_behind_shreds_already_waiting(self):
        clock = Clock()
        log = []

        def a():
            log.append("a1")
            clock.advance(0 * second)
            log.append("a2")
            if False:
                yield second

        def b():
            log.append("b")
            yield second

        clock.spork(a())
        clock.spork(b())
        clock.run(until=_zero())
        self.assertEqual(log, ["a1", "b", "a2"])
        self.assertEqual(clock.now, _zero())

    def test_run_until_includes_the_boundary_and_advance_matches(self):
        def collect(drive):
            clock = Clock()
            seen = []

            def beat():
                while True:
                    seen.append(clock.now)
                    yield second

            clock.spork(beat())
            drive(clock)
            return seen, clock.now

        until_seen, until_now = collect(lambda clock: clock.run(until=_zero() + 2 * second))
        advance_seen, advance_now = collect(lambda clock: clock.advance(2 * second))
        expected = [_zero(), _zero() + second, _zero() + 2 * second]
        self.assertEqual(until_seen, expected)
        self.assertEqual(advance_seen, expected)
        self.assertEqual(until_now, _zero() + 2 * second)
        self.assertEqual(advance_now, _zero() + 2 * second)

    def test_illegal_control(self):
        clock = Clock()

        def bad_yield():
            yield 1

        bad = clock.spork(bad_yield())
        with self.assertRaisesRegex(TypeError, "yield"):
            clock.run()
        self.assertFalse(bad.failed)
        self.assertIsNone(bad.exception)
        self.assertFalse(bad.done)

        clock = Clock()

        def bad_negative():
            yield ms - second

        clock.spork(bad_negative())
        with self.assertRaisesRegex(TypeError, "advance"):
            clock.run()

        clock = Clock()
        with self.assertRaisesRegex(TypeError, "advance"):
            clock.advance(-second)
        with self.assertRaisesRegex(TypeError, "advance"):
            clock.advance(1)
        with self.assertRaisesRegex(TypeError, "spork"):
            clock.spork(lambda: None)
        with self.assertRaisesRegex(TypeError, "run"):
            clock.run(until=second)

    def test_shred_body_exception_is_recorded_fail_fast(self):
        clock = Clock()
        log = []

        def good():
            log.append("g0")
            yield second
            log.append("g1")
            yield second
            log.append("g2")

        def bad():
            log.append("b0")
            yield second
            raise ValueError("laddu tripped")

        good_shred = clock.spork(good())
        bad_shred = clock.spork(bad())
        with self.assertRaisesRegex(ValueError, "laddu tripped"):
            clock.run()

        self.assertEqual(log, ["g0", "b0", "g1"])
        self.assertTrue(bad_shred.failed)
        self.assertTrue(bad_shred.done)
        self.assertEqual(bad_shred.mode, "error")
        self.assertIsInstance(bad_shred.exception, ValueError)
        self.assertEqual(str(bad_shred.exception), "laddu tripped")
        self.assertFalse(good_shred.done)
        self.assertFalse(good_shred.failed)
        self.assertEqual([(s.index, s.mode) for s in clock._queue], [(0, "yield")])

    def test_shred_normal_finish_is_done_not_failed(self):
        clock = Clock()

        def one():
            yield second

        shred = clock.spork(one())
        clock.run()
        self.assertTrue(shred.done)
        self.assertFalse(shred.failed)
        self.assertIsNone(shred.exception)
        self.assertEqual(shred.mode, "done")

    def test_gen_join_waits_for_peer(self):
        clock = Clock()
        log = []

        def worker():
            log.append(("w", clock.now))
            yield second
            log.append(("w", clock.now))

        def boss(peer):
            log.append(("b", clock.now))
            yield from peer.join()
            log.append(("b", clock.now))

        worker_shred = clock.spork(worker())
        self.assertIsInstance(worker_shred.join(), Join)
        clock.spork(boss(worker_shred))
        clock.run()
        self.assertEqual(
            log,
            [
                ("w", _zero()),
                ("b", _zero()),
                ("w", _zero() + second),
                ("b", _zero() + second),
            ],
        )
        self.assertTrue(worker_shred.done)
        self.assertEqual(clock.now, _zero() + second)

    def test_gen_join_already_done_is_immediate(self):
        clock = Clock()
        log = []

        def quick():
            log.append("q")
            return
            yield  # make generator

        def boss(peer):
            yield second
            log.append("before")
            yield from peer.join()
            log.append("after")

        peer = clock.spork(quick())
        clock.spork(boss(peer))
        clock.run()
        self.assertEqual(log, ["q", "before", "after"])
        self.assertEqual(clock.now, _zero() + second)

    def test_gen_join_failed_peer_reraises(self):
        clock = Clock()
        log = []

        def bad():
            yield second
            raise ValueError("laddu fell")

        def boss(peer):
            log.append("wait")
            yield from peer.join()
            log.append("never")

        peer = clock.spork(bad())
        clock.spork(boss(peer))
        with self.assertRaisesRegex(ValueError, "laddu fell"):
            clock.run()
        # Fail-fast from the bad shred; joiner is woken into the queue.
        self.assertEqual(log, ["wait"])
        self.assertTrue(peer.failed)
        self.assertEqual(len(clock._queue), 1)
        self.assertEqual(clock._queue[0].mode, "join")
        with self.assertRaisesRegex(ValueError, "laddu fell"):
            clock.run()
        self.assertEqual(log, ["wait"])

    def test_gen_cannot_join_self(self):
        clock = Clock()

        def loop():
            yield from here.join()

        here = clock.spork(loop())
        with self.assertRaisesRegex(TypeError, "join the running shred"):
            clock.run()

    def test_gen_join_async_peer(self):
        clock = Clock()
        log = []

        async def worker():
            log.append(("w", clock.now))
            await (~second)
            log.append(("w", clock.now))

        def boss(peer):
            log.append(("b", clock.now))
            yield from peer.join()
            log.append(("b", clock.now))

        with clock:
            peer = spork(worker)
            clock.spork(boss(peer))
        clock.run()
        self.assertEqual(
            log,
            [
                ("w", _zero()),
                ("b", _zero()),
                ("w", _zero() + second),
                ("b", _zero() + second),
            ],
        )

    def test_unspork_removes_pending_gen_shred(self):
        clock = Clock()
        log = []

        def forever():
            while True:
                log.append(clock.now)
                yield second

        shred = clock.spork(forever())
        clock.advance(second)
        self.assertEqual(log, [_zero(), _zero() + second])
        clock.unspork(shred)
        self.assertTrue(shred.cancelled)
        self.assertTrue(shred.done)
        self.assertFalse(shred.failed)
        self.assertIsNone(clock.next_wake)
        self.assertEqual(clock._live, {})
        thread = shred.thread
        thread.join(timeout=1.0)
        self.assertFalse(thread.is_alive())
        clock.advance(2 * second)
        self.assertEqual(log, [_zero(), _zero() + second])

    def test_cancel_alias_and_idempotent(self):
        clock = Clock()

        def one():
            yield second
            yield second

        shred = clock.spork(one())
        shred.cancel()
        self.assertTrue(shred.cancelled)
        shred.cancel()
        clock.unspork(shred)
        self.assertIsNone(clock.next_wake)

    def test_unspork_wakes_joiners_without_failure(self):
        clock = Clock()
        log = []

        def worker():
            yield 10 * second

        def boss(peer):
            log.append("wait")
            yield from peer.join()
            log.append("after")
            log.append(peer.cancelled)

        peer = clock.spork(worker())
        clock.spork(boss(peer))
        clock.advance(0 * second)  # run both at t=0: worker yields, boss parks
        self.assertEqual(log, ["wait"])
        clock.unspork(peer)
        clock.run()
        self.assertEqual(log, ["wait", "after", True])

    def test_unspork_async_pending(self):
        clock = Clock()
        log = []

        async def forever():
            while True:
                log.append(now())
                await (~second)

        with clock:
            shred = spork(forever)
        clock.advance(second)
        self.assertEqual(log, [_zero(), _zero() + second])
        clock.unspork(shred)
        self.assertTrue(shred.cancelled)
        self.assertIsNone(clock.next_wake)
        clock.advance(2 * second)
        self.assertEqual(log, [_zero(), _zero() + second])

    def test_shred_group_join_waits_for_children(self):
        clock = Clock()
        log = []

        def child(name, steps):
            for i in range(steps):
                log.append((name, clock.now))
                yield second

        def parent():
            with clock.shreds() as g:
                self.assertIsInstance(g, ShredGroup)
                g.spork(child("a", 1))
                g.spork(child("b", 2))
                yield from g.join()
                log.append(("done", clock.now))

        clock.spork(parent())
        clock.run()
        # a: one iteration (log@0, yield); b: two (log@0, yield, log@1, yield).
        self.assertEqual(
            log,
            [
                ("a", _zero()),
                ("b", _zero()),
                ("b", _zero() + second),
                ("done", _zero() + 2 * second),
            ],
        )

    def test_shred_group_fail_fast_cancels_siblings(self):
        clock = Clock()
        log = []

        def bad():
            yield second
            raise ValueError("group boom")

        def long():
            log.append("long0")
            yield 10 * second
            log.append("long1")

        def parent():
            with clock.shreds() as g:
                g.spork(bad())
                slow = g.spork(long())
                try:
                    yield from g.join()
                except ValueError:
                    log.append(("slow_cancelled", slow.cancelled))
                    raise

        clock.spork(parent())
        with self.assertRaisesRegex(ValueError, "group boom"):
            clock.run()
        # Fail-fast from bad; joiner woken. Second run finishes join fail-fast.
        with self.assertRaisesRegex(ValueError, "group boom"):
            clock.run()
        self.assertIn(("slow_cancelled", True), log)
        self.assertNotIn("long1", log)

    def test_async_shred_group_context(self):
        clock = Clock()
        log = []

        async def child(name):
            log.append((name, now()))
            await (~second)
            log.append((name, now()))

        async def parent():
            async with shreds() as g:
                g.spork(child("junnu"))
                g.spork(child("laddu"))
            log.append(("parent", now()))

        with clock:
            spork(parent)
        clock.run()
        self.assertEqual(
            log,
            [
                ("junnu", _zero()),
                ("laddu", _zero()),
                ("junnu", _zero() + second),
                ("laddu", _zero() + second),
                ("parent", _zero() + second),
            ],
        )

    def test_shred_group_sync_with_cancels_on_error(self):
        clock = Clock()

        def forever():
            while True:
                yield second

        with self.assertRaises(RuntimeError):
            with clock.shreds() as g:
                child = g.spork(forever())
                raise RuntimeError("leave")
        self.assertTrue(child.cancelled)

    def test_shred_group_rejects_spork_after_close(self):
        clock = Clock()

        def one():
            yield second

        with clock.shreds() as g:
            g.spork(one())
        with self.assertRaisesRegex(RuntimeError, "cannot spork into a closed ShredGroup"):
            g.spork(one())

    def test_join_group_ctor_errors_and_reprs(self):
        with self.assertRaisesRegex(TypeError, "join target must be a Shred"):
            Join(object())  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "group join requires a ShredGroup"):
            from torq import GroupJoin

            GroupJoin(object())  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "ShredGroup requires a Clock"):
            ShredGroup(object())  # type: ignore[arg-type]

        clock = Clock()
        with self.assertRaisesRegex(ValueError, "sample rate must be a positive integer"):
            Clock(sample_rate=0)

        def one():
            yield second

        shred = clock.spork(one())
        self.assertIn("join Shred", repr(shred.join()))
        self.assertIn("Shred(index=", repr(shred))
        g = clock.shreds()
        self.assertIn("ShredGroup", repr(g))
        self.assertIn("group-join", repr(g.join()))
        clock.unspork(shred)

        with self.assertRaisesRegex(TypeError, "unspork requires a Shred"):
            clock.unspork(object())  # type: ignore[arg-type]
        other = Clock()
        peer = other.spork(one())
        with self.assertRaisesRegex(TypeError, "cannot unspork a shred from another clock"):
            clock.unspork(peer)
        other.unspork(peer)

        # Plain Clock rejects group-owned sim hooks
        with clock.shreds() as group:
            with self.assertRaisesRegex(TypeError, "step hooks require a SimClock"):
                group.on_step(lambda: None)
            with self.assertRaisesRegex(TypeError, "render hooks require a SimClock"):
                group.on_render(lambda: None)

        # Decorator forms on SimClock group
        from torq import SimClock

        sim = SimClock(second)
        hits = []
        with sim.shreds() as g:

            @g.on_step
            def step_hook():
                hits.append("s")

            @g.on_update(priority=1)
            def update_hook():
                hits.append("u")

            @g.on_render
            def render_hook():
                hits.append("r")

            g.spork(one())
            sim.frame(second)
        self.assertEqual(hits, ["s", "u", "r"])

        # cancel without clock
        from torq.clock import Shred

        orphan = Shred(0, kind="gen", handle=iter(()), clock=None)
        with self.assertRaisesRegex(RuntimeError, "shred has no clock"):
            orphan.cancel()

    def test_clock_drive_public_errors(self):
        clock = Clock()

        def from_shred():
            clock.run()
            yield second

        clock.spork(from_shred())
        with self.assertRaisesRegex(TypeError, "cannot run the clock from a shred"):
            clock.run()

        clock2 = Clock()
        clock2.advance(second)
        with self.assertRaisesRegex(TypeError, "cannot run until a time before now"):
            clock2.run(until=_zero())

        clock3 = Clock()

        async def async_advance():
            clock3.advance(second)

        with clock3:
            spork(async_advance)
        with self.assertRaisesRegex(TypeError, "cannot advance from an async shred"):
            clock3.run()

        self.assertIn("Clock(now=", repr(Clock()))

    def test_two_runs_match(self):
        self.assertEqual(run_two_shreds(Clock()), run_two_shreds(Clock()))

    def test_no_wall_clock(self):
        root = Path(__file__).resolve().parents[1]
        source = "\n".join(
            path.read_text() for path in root.glob("*.py")
        )
        self.assertNotIn("import time", source)
        self.assertNotIn("time.sleep", source)
        self.assertNotIn("time.time", source)

        def called_from_library():
            frame = sys._getframe()
            while frame is not None:
                filename = frame.f_code.co_filename.replace("\\", "/")
                if "/torq/" in filename and "/tests/" not in filename:
                    return filename
                frame = frame.f_back
            return None

        def guard(real):
            def wrapped(*args, **kwargs):
                filename = called_from_library()
                if filename is not None:
                    raise AssertionError(f"wall clock used from {filename}")
                return real(*args, **kwargs)

            return wrapped

        real_sleep, real_time = time.sleep, time.time
        time.sleep = guard(real_sleep)
        time.time = guard(real_time)
        try:
            clock = Clock()
            run_metronome(clock)
            clock.advance(second)
        finally:
            time.sleep = real_sleep
            time.time = real_time
