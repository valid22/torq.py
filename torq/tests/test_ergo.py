"""Ergonomics: context-local clock, wait tokens, operators, helpers."""

import unittest

from torq import (
    Clock,
    Dur,
    Pat,
    ShredCall,
    Time,
    Wait,
    at,
    current_clock,
    every,
    ms,
    now,
    p,
    second,
    shred,
    spork,
    until,
    wait,
)
from torq.native_clock import NativeClock


def _zero():
    return Time(0)


class ContextLocalTest(unittest.TestCase):
    def test_with_clock_binds_spork_and_now(self):
        clock = Clock()
        hits = []

        def tick():
            hits.append(now())
            yield from wait(second)
            hits.append(now())

        with clock:
            self.assertIs(current_clock(), clock)
            spork(tick())
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])
        self.assertEqual(clock.now, _zero() + second)

    def test_run_binds_current_clock_for_module_spork_from_shred(self):
        clock = Clock()
        log = []

        def child():
            log.append(("child", now()))
            yield from wait(0 * second)

        def parent():
            log.append(("parent", now()))
            spork(child())
            yield from wait(second)
            log.append(("parent", now()))

        clock.spork(parent())
        clock.run()
        self.assertEqual(
            log,
            [
                ("parent", _zero()),
                ("child", _zero()),
                ("parent", _zero() + second),
            ],
        )

    def test_nested_clocks_push_and_pop(self):
        outer = Clock()
        inner = Clock()
        with outer:
            self.assertIs(current_clock(), outer)
            with inner:
                self.assertIs(current_clock(), inner)
            self.assertIs(current_clock(), outer)
        with self.assertRaises(RuntimeError):
            current_clock()


class OperatorsTest(unittest.TestCase):
    def test_invert_is_wait_token_not_a_suspend(self):
        token = ~second
        self.assertIsInstance(token, Wait)
        self.assertIsInstance(token, Dur)
        self.assertEqual(token, second)
        # Alone, ~d does not advance a clock.
        clock = Clock()
        ~second
        self.assertEqual(clock.now, _zero())

    def test_yield_invert_waits(self):
        clock = Clock()
        hits = []

        def one_shot():
            hits.append(clock.now)
            yield ~second
            hits.append(clock.now)

        clock.spork(one_shot())
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])

    def test_time_xor_dur(self):
        t = Time(0) ^ (2 * second)
        self.assertEqual(t, Time(0) + 2 * second)
        with self.assertRaisesRegex(TypeError, "xor"):
            Time(0) ^ Time(1)

    def test_unary_plus_on_generator_is_impossible(self):
        def gen():
            yield second

        g = gen()
        with self.assertRaises(TypeError):
            +g

    def test_unary_plus_shred_call_with_args(self):
        clock = Clock()
        log = []

        @shred
        def metro(period, name):
            log.append((name, now()))
            yield ~(period * second)
            log.append((name, now()))

        with clock:
            +metro(1, "a")
        clock.run()
        self.assertEqual(log, [("a", _zero()), ("a", _zero() + second)])
        self.assertEqual(clock.now, _zero() + second)

    def test_spork_shred_call_with_args(self):
        clock = Clock()
        log = []

        @shred
        def metro(period, name):
            log.append((name, now()))
            yield ~(period * second)
            log.append((name, now()))

        with clock:
            call = metro(1, "a")
            self.assertIsInstance(call, ShredCall)
            spork(call)
        clock.run()
        self.assertEqual(log, [("a", _zero()), ("a", _zero() + second)])

    def test_unary_plus_shred_without_call_still_works(self):
        clock = Clock()
        hits = []

        @shred
        def tick():
            hits.append(now())
            yield ~second
            hits.append(now())

        with clock:
            +tick
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])


class HelpersTest(unittest.TestCase):
    def test_wait_and_until(self):
        clock = Clock()
        hits = []

        def body():
            hits.append(now())
            yield from wait(500 * ms)
            hits.append(now())
            yield from until(_zero() + 2 * second)
            hits.append(now())

        with clock:
            spork(body)
        clock.run()
        self.assertEqual(
            hits,
            [_zero(), _zero() + 500 * ms, _zero() + 2 * second],
        )

    def test_every_wraps_loop(self):
        clock = Clock()
        hits = []

        @every(second)
        def tick():
            hits.append(now())

        with clock:
            spork(tick)
        clock.run(until=_zero() + 2 * second)
        self.assertEqual(hits, [_zero(), _zero() + second, _zero() + 2 * second])

    def test_at_runs_once(self):
        clock = Clock()
        hits = []

        @at(_zero() + second)
        def bang():
            hits.append(now())

        with clock:
            spork(bang)
        clock.run()
        self.assertEqual(hits, [_zero() + second])
        self.assertEqual(clock.now, _zero() + second)

    def test_pat_and_p_index(self):
        clock = Clock()
        hits = []
        pattern = p["x-x-", 500 * ms]
        self.assertIsInstance(pattern, Pat)
        self.assertEqual(list(Pat("x-", step=ms)), [(True, ms), (False, ms)])

        def play():
            for hit, step in pattern:
                if hit:
                    hits.append(now())
                yield step

        with clock:
            spork(play())
        clock.run()
        self.assertEqual(
            hits,
            [_zero(), _zero() + second],
        )
        self.assertEqual(clock.now - hits[0], 2 * second)

    def test_pat_play_sets_last_hit(self):
        clock = Clock()
        seen = []
        pat = Pat("x-", step=second)

        def play():
            for dur in pat.play():
                seen.append((pat.last_hit, now()))
                yield dur

        with clock:
            spork(play())
        clock.run()
        self.assertEqual(seen, [(True, _zero()), (False, _zero() + second)])


class NativeErgoTest(unittest.TestCase):
    def test_native_context_and_tilde(self):
        clock = NativeClock()
        hits = []

        @every(second)
        def tick():
            hits.append(now())

        with clock:
            spork(tick)
        clock.run(until=_zero() + second)
        self.assertEqual(hits, [_zero(), _zero() + second])

        clock2 = NativeClock()
        log = []

        def one():
            log.append(now())
            yield ~second
            log.append(now())

        with clock2:
            spork(one())
        clock2.run()
        self.assertEqual(log, [_zero(), _zero() + second])


class ErgoPublicErrorsTest(unittest.TestCase):
    def test_wait_until_reject_non_dur_time(self):
        clock = Clock()

        def bad_wait():
            yield from wait(1)  # type: ignore[arg-type]

        def bad_until():
            yield from until(1)  # type: ignore[arg-type]

        with clock:
            spork(bad_wait)
        with self.assertRaisesRegex(TypeError, "cannot wait a non-dur"):
            clock.run()

        clock2 = Clock()
        with clock2:
            spork(bad_until)
        with self.assertRaisesRegex(TypeError, "cannot use a non-time"):
            clock2.run()

    def test_until_past_is_zero_and_every_at_forms(self):
        clock = Clock()
        hits = []

        def body():
            yield second
            yield from until(_zero())  # already past → zero wait
            hits.append(now())

        with clock:
            spork(body)
        clock.run()
        self.assertEqual(hits, [_zero() + second])

        # @every on generator function
        clock2 = Clock()
        gen_hits = []

        @every(second)
        def gen_loop():
            gen_hits.append(now())
            yield 0 * second

        with clock2:
            spork(gen_loop)
        clock2.run(until=_zero() + second)
        self.assertEqual(gen_hits[:2], [_zero(), _zero() + second])

        # async every + async at
        clock3 = Clock()
        async_hits = []

        @every(second)
        async def async_tick():
            async_hits.append(now())

        @at(_zero() + 2 * second)
        async def async_bang():
            async_hits.append(("bang", now()))

        with clock3:
            spork(async_tick)
            spork(async_bang)
        clock3.run(until=_zero() + 2 * second)
        self.assertIn(_zero(), async_hits)
        self.assertIn(("bang", _zero() + 2 * second), async_hits)

        # async at when target already past → zero remaining
        clock3b = Clock()
        past_hits = []
        clock3b.advance(second)

        @at(_zero())
        async def late_bang():
            past_hits.append(now())

        with clock3b:
            spork(late_bang)
        clock3b.run()
        self.assertEqual(past_hits, [_zero() + second])

        # generator at
        clock4 = Clock()
        ghits = []

        @at(_zero() + second)
        def gen_bang():
            ghits.append(now())
            yield 0 * second

        with clock4:
            spork(gen_bang)
        clock4.run()
        self.assertEqual(ghits, [_zero() + second])

    def test_pat_and_shred_repr_errors(self):
        with self.assertRaisesRegex(TypeError, "pattern spec must be a string"):
            Pat(123)  # type: ignore[arg-type]
        pat = Pat("x - . _", step=None)  # default step; whitespace skipped
        self.assertEqual(
            list(pat),
            [
                (True, second / 4),
                (False, second / 4),
                (False, second / 4),
                (False, second / 4),
            ],
        )
        self.assertIn("Pat(", repr(pat))
        with self.assertRaisesRegex(TypeError, "p\\[spec, step\\] expects two items"):
            _ = p["a", "b", "c"]  # type: ignore[index]
        self.assertIsInstance(p["x-"], Pat)

        @shred
        def metro():
            yield second

        self.assertIn("<shred metro>", repr(metro))
        call = metro()
        self.assertIn("<shred-call", repr(call))
