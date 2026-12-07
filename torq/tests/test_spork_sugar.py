"""yield / await spork sugar: launch siblings like ``spork``, return the handle."""

import unittest

from torq import Clock, Shred, Time, ms, now, second, shred, spork

try:
    from torq.native_clock import NativeClock
except ImportError:  # pragma: no cover - extension optional in some checkouts
    NativeClock = None


def _zero():
    return Time(0)


class YieldSporkSugarTest(unittest.TestCase):
    def test_yield_gen_fn_returns_shred_and_runs_child(self):
        clock = Clock()
        log = []

        def child():
            log.append(("child", clock.now))
            yield 100 * ms
            log.append(("child-done", clock.now))

        def parent():
            log.append(("parent", clock.now))
            s = yield child
            self.assertIsInstance(s, Shred)
            self.assertEqual(s.kind, "gen")
            log.append(("got", s.index, clock.now))
            yield 200 * ms
            log.append(("parent-done", clock.now))

        clock.spork(parent())
        clock.run()
        self.assertEqual(
            log,
            [
                ("parent", _zero()),
                ("got", 1, _zero()),
                ("child", _zero()),
                ("child-done", _zero() + 100 * ms),
                ("parent-done", _zero() + 200 * ms),
            ],
        )
        self.assertEqual(clock.now, _zero() + 200 * ms)

    def test_yield_generator_object_and_async_child(self):
        clock = Clock()
        log = []

        def gen_child():
            log.append("g")
            yield 50 * ms

        async def async_child():
            log.append("a")
            await (~(50 * ms))

        def parent():
            g = yield gen_child()
            a = yield async_child
            self.assertEqual(g.kind, "gen")
            self.assertEqual(a.kind, "async")
            yield 100 * ms
            log.append("p")

        clock.spork(parent())
        clock.run()
        self.assertEqual(log, ["g", "a", "p"])

    def test_yield_child_with_parameters(self):
        """Docs form: ``s = yield child(period, name)``."""
        clock = Clock()
        log = []

        def laddu(period, name):
            log.append((name, clock.now))
            yield period
            log.append((name + "-done", clock.now))

        def junnu():
            s = yield laddu(100 * ms, "Laddu")
            self.assertIsInstance(s, Shred)
            self.assertEqual(s.kind, "gen")
            yield from s.join()
            log.append(("junnu", clock.now))

        clock.spork(junnu())
        clock.run()
        self.assertEqual(
            log,
            [
                ("Laddu", _zero()),
                ("Laddu-done", _zero() + 100 * ms),
                ("junnu", _zero() + 100 * ms),
            ],
        )

    def test_yield_shred_wrapper_matches_explicit_spork(self):
        clock = Clock()
        log = []

        @shred
        def laddu():
            log.append(("laddu", now()))
            yield 100 * ms

        def junnu():
            explicit = spork(laddu)
            sugar = yield laddu
            self.assertIsInstance(explicit, Shred)
            self.assertIsInstance(sugar, Shred)
            self.assertEqual(explicit.index + 1, sugar.index)
            yield 100 * ms
            log.append(("junnu", now()))

        with clock:
            spork(junnu)
        clock.run()
        self.assertEqual(
            log,
            [
                ("laddu", _zero()),
                ("laddu", _zero()),
                ("junnu", _zero() + 100 * ms),
            ],
        )

    def test_yield_wait_still_waits_not_spork(self):
        clock = Clock()
        hits = []

        def one():
            hits.append(clock.now)
            yield ~second
            hits.append(clock.now)

        clock.spork(one())
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])

    def test_yield_unsupported_message(self):
        clock = Clock()

        def bad():
            yield 1

        shred = clock.spork(bad())
        with self.assertRaisesRegex(TypeError, r"non-dur|sporkable"):
            clock.run()
        self.assertFalse(shred.failed)
        self.assertFalse(shred.done)

    def test_yield_spork_then_join(self):
        clock = Clock()
        log = []

        def worker():
            yield 100 * ms
            log.append("w")

        def boss():
            s = yield worker
            yield from s.join()
            log.append("joined")

        clock.spork(boss())
        clock.run()
        self.assertEqual(log, ["w", "joined"])


class AwaitSporkSugarTest(unittest.TestCase):
    def test_await_shred_wrapper_returns_shred(self):
        clock = Clock()
        log = []

        @shred
        async def child():
            log.append(("child", now()))
            await (~(100 * ms))
            log.append(("child-done", now()))

        async def parent():
            log.append(("parent", now()))
            s = await child
            self.assertIsInstance(s, Shred)
            self.assertEqual(s.kind, "async")
            log.append(("got", s.index, now()))
            await (~(200 * ms))
            log.append(("parent-done", now()))

        with clock:
            spork(parent)
        clock.run()
        self.assertEqual(
            log,
            [
                ("parent", _zero()),
                ("got", 1, _zero()),
                ("child", _zero()),
                ("child-done", _zero() + 100 * ms),
                ("parent-done", _zero() + 200 * ms),
            ],
        )

    def test_await_shred_call_with_args(self):
        """Docs form: ``s = await blink(50 * ms)`` / ``await voice("Laddu")``."""
        clock = Clock()
        log = []

        @shred
        async def voice(name):
            log.append(name)
            await (~(50 * ms))

        @shred
        async def blink(period):
            log.append(("blink", now()))
            await (~period)

        async def parent():
            s = await voice("Laddu")
            self.assertIsInstance(s, Shred)
            await s.join()
            b = await blink(50 * ms)
            self.assertIsInstance(b, Shred)
            await b.join()
            log.append("done")

        with clock:
            spork(parent)
        clock.run()
        self.assertEqual(
            log,
            ["Laddu", ("blink", _zero() + 50 * ms), "done"],
        )

    def test_nested_await_coro_still_inline_not_spork(self):
        """Plain ``await inner()`` composes in one shred — not spork sugar."""
        clock = Clock()
        log = []

        async def inner():
            log.append("inner")
            await (~(50 * ms))
            log.append("inner-done")

        async def outer():
            log.append("outer")
            await inner()
            log.append("outer-done")

        with clock:
            s = spork(outer)
        clock.run()
        self.assertEqual(log, ["outer", "inner", "inner-done", "outer-done"])
        # Only one shred was started.
        self.assertEqual(s.index, 0)
        self.assertTrue(s.done)

    def test_await_wait_unchanged(self):
        clock = Clock()
        hits = []

        async def one():
            hits.append(now())
            await (~second)
            hits.append(now())

        with clock:
            spork(one)
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])

    def test_await_unsupported_message(self):
        clock = Clock()

        class NotDur:
            def __await__(self):
                yield object()
                return None

        async def bad():
            await NotDur()

        with clock:
            shred = spork(bad)
        with self.assertRaisesRegex(TypeError, r"await|sporkable"):
            clock.run()
        self.assertFalse(shred.failed)
        self.assertFalse(shred.done)

    def test_explicit_spork_and_unary_plus_still_work(self):
        clock = Clock()
        log = []

        @shred
        def tap(name):
            log.append(name)
            yield 10 * ms

        with clock:
            a = spork(tap("spork"))
            b = +tap("plus")
        clock.run()
        self.assertIsInstance(a, Shred)
        self.assertIsInstance(b, Shred)
        self.assertEqual(log, ["spork", "plus"])


@unittest.skipIf(NativeClock is None, "torq._vm not built")
class NativeSporkSugarTest(unittest.TestCase):
    def test_yield_sporkable_returns_int_id(self):
        clock = NativeClock()
        log = []

        def child():
            log.append("c")
            yield 50 * ms

        def parent():
            sid = yield child
            self.assertIsInstance(sid, int)
            yield 100 * ms
            log.append(("p", sid))

        parent_id = clock.spork(parent())
        clock.run()
        self.assertEqual(log[0], "c")
        self.assertEqual(log[1][0], "p")
        self.assertNotEqual(log[1][1], parent_id)

    def test_await_shred_wrapper_on_native(self):
        clock = NativeClock()
        log = []

        @shred
        async def child():
            log.append("c")
            await (~(50 * ms))

        async def parent():
            sid = await child
            self.assertIsInstance(sid, int)
            await (~(50 * ms))
            log.append(("p", sid))

        with clock:
            spork(parent)
        clock.run()
        self.assertEqual(log[0], "c")
        self.assertEqual(log[1][0], "p")

    def test_yield_non_dur_message(self):
        clock = NativeClock()

        def bad():
            yield object()

        clock.spork(bad())
        with self.assertRaisesRegex(TypeError, r"non-dur|sporkable"):
            clock.run()


if __name__ == "__main__":
    unittest.main()
