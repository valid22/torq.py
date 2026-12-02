"""Async shreds on the logical clock — not asyncio."""

import asyncio
import time
import unittest

from torque import Clock, ShredCall, Time, now, second, shred, spork
from torque.native_clock import NativeClock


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
        self.assertTrue(asyncio.iscoroutine(call.__torque_fn__))
        call.__torque_fn__.close()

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
            await second  # Dur, not Wait

        with clock:
            spork(bad)
        with self.assertRaises(TypeError):
            clock.run()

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
