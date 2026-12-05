"""Async shreds on the logical clock — not asyncio."""

import asyncio
import time
import unittest

from torq import Clock, Join, ShredCall, Time, now, second, shred, spork
from torq.native_clock import NativeClock


def _zero():
    return Time(0)


class AsyncShredTest(unittest.TestCase):
    def test_await_tilde_without_shred_decorator(self):
        clock = Clock()
        hits = []

        async def one():
            hits.append(now())
            await (~second)
            hits.append(now())

        with clock:
            spork(one)  # async def, no @shred
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])
        self.assertEqual(clock.now, _zero() + second)

    def test_two_async_shreds_same_wake_creation_order(self):
        clock = Clock()
        log = []

        async def voice(name):
            for _ in range(2):
                log.append((name, now()))
                await (~second)

        with clock:
            spork(voice("low"))
            spork(voice("high"))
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

    def test_unary_plus_via_shred_decorator(self):
        clock = Clock()
        hits = []

        @shred
        async def tick():
            hits.append(now())
            await (~second)
            hits.append(now())

        with clock:
            +tick
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])

        # Calling the wrapper returns a ShredCall holding the coroutine.
        call = tick()
        self.assertIsInstance(call, ShredCall)
        self.assertTrue(asyncio.iscoroutine(call.__torq_fn__))
        call.__torq_fn__.close()

    def test_unary_plus_shred_call_with_args(self):
        clock = Clock()
        log = []

        @shred
        async def metro(period, name):
            log.append((name, now()))
            await (~(period * second))
            log.append((name, now()))

        with clock:
            +metro(1, "a")
        clock.run()
        self.assertEqual(log, [("a", _zero()), ("a", _zero() + second)])

    def test_generator_yield_tilde_still_works(self):
        clock = Clock()
        hits = []

        def one():
            hits.append(now())
            yield ~second
            hits.append(now())

        with clock:
            spork(one)
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])

    def test_no_asyncio_run_or_wall_sleep(self):
        real_run = asyncio.run
        real_sleep = time.sleep

        def boom_run(*_a, **_k):
            raise AssertionError("asyncio.run used")

        def boom_sleep(*_a, **_k):
            raise AssertionError("time.sleep used")

        asyncio.run = boom_run
        time.sleep = boom_sleep
        try:
            clock = Clock()
            log = []

            async def a():
                log.append("a")
                await (~second)

            async def b():
                log.append("b")
                await (~second)

            with clock:
                spork(a)
                spork(b)
            clock.run()
            self.assertEqual(log, ["a", "b"])
        finally:
            asyncio.run = real_run
            time.sleep = real_sleep

    def test_plain_dur_is_not_awaitable(self):
        clock = Clock()

        async def bad():
            await second  # Dur, not Wait — TypeError inside the body

        with clock:
            shred = spork(bad)
        with self.assertRaises(TypeError):
            clock.run()
        self.assertTrue(shred.failed)
        self.assertIsInstance(shred.exception, TypeError)
        self.assertTrue(shred.done)

    def test_async_scheduler_rejects_non_dur_await_without_body_fail(self):
        clock = Clock()

        class NotDur:
            def __await__(self):
                yield object()
                return None

        async def bad():
            await NotDur()

        with clock:
            shred = spork(bad)
        with self.assertRaisesRegex(TypeError, "await"):
            clock.run()
        # Scheduler reject after send: not recorded as a shred body failure.
        self.assertFalse(shred.failed)
        self.assertIsNone(shred.exception)
        self.assertFalse(shred.done)

    def test_async_body_exception_is_recorded_fail_fast(self):
        clock = Clock()
        log = []

        async def good():
            log.append("g0")
            await (~second)
            log.append("g1")
            await (~second)
            log.append("g2")

        async def bad():
            log.append("b0")
            await (~second)
            raise RuntimeError("junnu slipped")

        with clock:
            good_shred = spork(good)
            bad_shred = spork(bad)
        with self.assertRaisesRegex(RuntimeError, "junnu slipped"):
            clock.run()

        self.assertEqual(log, ["g0", "b0", "g1"])
        self.assertTrue(bad_shred.failed)
        self.assertTrue(bad_shred.done)
        self.assertEqual(bad_shred.mode, "error")
        self.assertIsInstance(bad_shred.exception, RuntimeError)
        self.assertFalse(good_shred.done)
        self.assertFalse(good_shred.failed)
        self.assertEqual([(s.index, s.mode) for s in clock._queue], [(0, "async")])

    def test_async_join_waits_for_peer(self):
        clock = Clock()
        log = []

        async def worker():
            log.append(("w", now()))
            await (~second)
            log.append(("w", now()))

        async def boss(peer):
            log.append(("b", now()))
            self.assertIsInstance(peer.join(), Join)
            await peer.join()
            log.append(("b", now()))

        with clock:
            peer = spork(worker)
            spork(boss(peer))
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

    def test_async_join_failed_peer_reraises(self):
        clock = Clock()
        log = []

        async def bad():
            await (~second)
            raise RuntimeError("junnu fell")

        async def boss(peer):
            log.append("wait")
            await peer.join()
            log.append("never")

        with clock:
            peer = spork(bad)
            spork(boss(peer))
        with self.assertRaisesRegex(RuntimeError, "junnu fell"):
            clock.run()
        self.assertEqual(log, ["wait"])
        self.assertTrue(peer.failed)
        self.assertEqual(len(clock._queue), 1)
        with self.assertRaisesRegex(RuntimeError, "junnu fell"):
            clock.run()
        self.assertEqual(log, ["wait"])

    def test_async_join_gen_peer(self):
        clock = Clock()
        log = []

        def worker():
            log.append(("w", clock.now))
            yield second
            log.append(("w", clock.now))

        async def boss(peer):
            log.append(("b", now()))
            await peer.join()
            log.append(("b", now()))

        with clock:
            peer = clock.spork(worker())
            spork(boss(peer))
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

    def test_native_async_await_tilde(self):
        clock = NativeClock()
        hits = []

        async def one():
            hits.append(now())
            await (~second)
            hits.append(now())

        with clock:
            spork(one)
        clock.run()
        self.assertEqual(hits, [_zero(), _zero() + second])
