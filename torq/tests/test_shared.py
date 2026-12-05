"""Thin Shared value/event bus on the logical clock."""

import unittest

from torq import Clock, Shared, SharedEvent, SharedValue, Time, ms, second, spork
from torq.shared import SharedWait


class SharedStoreBusTests(unittest.TestCase):
    def test_set_get_stamp_and_declare(self):
        clock = Clock()
        bus = Shared(clock)
        bus.declare("bpm", (int, float))
        entry = bus.set("bpm", 120)
        self.assertIsInstance(entry, SharedValue)
        self.assertEqual(bus.get("bpm"), 120)
        self.assertTrue(bus.has("bpm"))
        self.assertEqual(bus.stamp("bpm"), Time(0))
        self.assertEqual(bus.values(), {"bpm": 120})
        with self.assertRaises(TypeError):
            bus.set("bpm", "allegro")

    def test_wait_returns_immediately_when_set(self):
        clock = Clock()
        bus = clock.shared()
        bus.set("go", True)
        seen = []

        def laddu():
            v = yield from bus.wait("go")
            seen.append((clock.now, v))

        clock.spork(laddu())
        clock.run()
        self.assertEqual(seen, [(Time(0), True)])

    def test_wait_parks_until_set(self):
        clock = Clock()
        bus = Shared(clock)
        trace = []

        def laddu():
            trace.append("laddu-wait")
            v = yield from bus.wait("cue")
            trace.append(("laddu", clock.now, v))

        def junnu():
            trace.append("junnu-start")
            yield 100 * ms
            bus.set("cue", "meow")
            trace.append(("junnu-set", clock.now))

        with clock:
            # laddu parks first; junnu sets later
            spork(laddu)
            spork(junnu)
        clock.run()
        self.assertEqual(
            trace,
            [
                "laddu-wait",
                "junnu-start",
                ("junnu-set", Time(0) + 100 * ms),
                ("laddu", Time(0) + 100 * ms, "meow"),
            ],
        )

    def test_changed_waits_for_next_set(self):
        clock = Clock()
        bus = Shared(clock)
        bus.set("level", 1)
        seen = []

        def watcher():
            v = yield from bus.changed("level")
            seen.append((clock.now, v))

        def writer():
            yield 50 * ms
            bus.set("level", 2)

        clock.spork(watcher())
        clock.spork(writer())
        clock.run()
        self.assertEqual(seen, [(Time(0) + 50 * ms, 2)])

    def test_emit_once_and_history(self):
        clock = Clock()
        bus = Shared(clock)
        got = []

        def laddu():
            ev = yield from bus.once("hit")
            got.append(ev)

        def junnu():
            yield 25 * ms
            bus.emit("hit", 60)

        clock.spork(laddu())
        clock.spork(junnu())
        clock.run()
        self.assertEqual(len(got), 1)
        self.assertIsInstance(got[0], SharedEvent)
        self.assertEqual(got[0].topic, "hit")
        self.assertEqual(got[0].payload, 60)
        self.assertEqual(got[0].time, Time(0) + 25 * ms)
        self.assertEqual(bus.history(), (got[0],))

    def test_async_once(self):
        clock = Clock()
        bus = Shared(clock)
        got = []

        async def laddu():
            ev = await bus.once("ping")
            got.append((clock.now, ev.payload))

        async def junnu():
            await (~(10 * ms))
            bus.emit("ping", "ok")

        clock.spork(laddu())
        clock.spork(junnu())
        clock.run()
        self.assertEqual(got, [(Time(0) + 10 * ms, "ok")])

    def test_async_wait_and_changed(self):
        clock = Clock()
        bus = Shared(clock)
        seen = []

        async def waiter():
            v = await bus.wait("ready")
            seen.append(("wait", clock.now, v))
            v2 = await bus.changed("ready")
            seen.append(("changed", clock.now, v2))

        async def writer():
            await (~(20 * ms))
            bus.set("ready", 1)
            await (~(30 * ms))
            bus.set("ready", 2)

        clock.spork(waiter())
        clock.spork(writer())
        clock.run()
        self.assertEqual(
            seen,
            [
                ("wait", Time(0) + 20 * ms, 1),
                ("changed", Time(0) + 50 * ms, 2),
            ],
        )

    def test_entry_returns_shared_value(self):
        clock = Clock()
        bus = Shared(clock)
        self.assertIsNone(bus.entry("missing"))
        written = bus.set("bpm", 96)
        entry = bus.entry("bpm")
        self.assertIs(entry, written)
        self.assertIsInstance(entry, SharedValue)
        self.assertEqual(entry.key, "bpm")
        self.assertEqual(entry.value, 96)
        self.assertEqual(entry.time, Time(0))

    def test_once_fans_out_registration_order(self):
        clock = Clock()
        bus = Shared(clock)
        order = []

        def make(name):
            def shred():
                ev = yield from bus.once("hit")
                order.append((name, ev.payload))

            return shred

        clock.spork(make("a")())
        clock.spork(make("b")())

        def emitter():
            bus.emit("hit", "meow")
            yield second

        clock.spork(emitter())
        clock.run()
        self.assertEqual(order, [("a", "meow"), ("b", "meow")])

    def test_cancel_unregisters_once_and_changed(self):
        clock = Clock()
        bus = Shared(clock)

        def once_waiter():
            yield from bus.once("boom")
            yield second

        def changed_waiter():
            yield from bus.changed("level")
            yield second

        once_shred = clock.spork(once_waiter())
        changed_shred = clock.spork(changed_waiter())

        def peer():
            yield 10 * ms

        clock.spork(peer())
        clock.advance(0 * ms)
        self.assertIs(once_shred.mode, "shared")
        self.assertIs(changed_shred.mode, "shared")
        clock.unspork(once_shred)
        clock.unspork(changed_shred)
        self.assertEqual(bus._once_waiters.get("boom", []), [])
        self.assertEqual(bus._changed_waiters.get("level", []), [])
        bus.emit("boom", 1)
        bus.set("level", 9)
        clock.run()
        self.assertTrue(once_shred.cancelled)
        self.assertTrue(changed_shred.cancelled)

    def test_same_now_waiter_order(self):
        clock = Clock()
        bus = Shared(clock)
        order = []

        def make(name):
            def shred():
                v = yield from bus.wait("ready")
                order.append(name)
                self.assertEqual(v, True)

            return shred

        clock.spork(make("a")())
        clock.spork(make("b")())

        def setter():
            bus.set("ready", True)
            yield second  # keep alive past the wake

        # setter runs first at t=0, fulfills waiters; they resume at tail of now
        clock.spork(setter())
        clock.run()
        # waiters registered before setter's set; wake order is registration order
        # but setter is sporked third — at t=0 creation order: a, b, setter.
        # a parks, b parks, setter sets and wakes a then b via schedule_zero.
        self.assertEqual(order, ["a", "b"])

    def test_cancel_unregisters_shared_wait(self):
        clock = Clock()
        bus = Shared(clock)

        def waiter():
            yield from bus.wait("x")
            yield second

        shred = clock.spork(waiter())
        # Drive just enough to park (zero-time run of waiter until wait)
        # waiter starts, parks on wait — need a peer so run doesn't hang forever
        def peer():
            yield 10 * ms

        clock.spork(peer())
        clock.advance(0 * ms)  # resume due at 0: waiter parks, peer schedules
        self.assertIs(shred.mode, "shared")
        clock.unspork(shred)
        self.assertTrue(shred.cancelled)
        self.assertEqual(bus._wait_waiters.get("x", []), [])
        bus.set("x", 1)  # must not resurrect the cancelled shred
        clock.run()
        self.assertTrue(shred.cancelled)

    def test_wrong_clock_rejected(self):
        a = Clock()
        b = Clock()
        bus = Shared(a)

        def shred():
            yield from bus.wait("k")

        b.spork(shred())
        with self.assertRaises(TypeError):
            b.run()

    def test_clear_drops_values_not_waiters(self):
        clock = Clock()
        bus = Shared(clock)
        bus.set("a", 1)
        bus.emit("t", 2)
        bus.clear()
        self.assertFalse(bus.has("a"))
        self.assertEqual(bus.history(), ())

        seen = []

        def waiter():
            seen.append((yield from bus.wait("a")))

        def writer():
            yield ms
            bus.set("a", 9)

        clock.spork(waiter())
        clock.spork(writer())
        clock.run()
        self.assertEqual(seen, [9])

    def test_shared_wait_is_not_dur(self):
        clock = Clock()
        bus = Shared(clock)
        w = bus.once("x")
        self.assertIsInstance(w, SharedWait)
        self.assertNotIsInstance(w, type(second))

    def test_ctor_declare_get_default_and_reprs(self):
        with self.assertRaisesRegex(TypeError, "Shared requires a Clock"):
            Shared(object())  # type: ignore[arg-type]
        clock = Clock()
        bus = Shared(clock)
        with self.assertRaisesRegex(TypeError, "declare typ must not be None"):
            bus.declare("x", None)
        self.assertEqual(bus.get("missing", "fallback"), "fallback")
        self.assertIsNone(bus.stamp("missing"))
        entry = bus.set("x", 1)
        self.assertIn("SharedValue", repr(entry))
        ev = bus.emit("t", "p")
        self.assertIn("SharedEvent", repr(ev))
        w = bus.once("z")
        self.assertIn("SharedWait", repr(w))
        self.assertIn("Shared(", repr(bus))

    def test_fulfill_idempotent_and_cancel_idempotent(self):
        clock = Clock()
        bus = Shared(clock)
        w = bus.once("ping")
        w._fulfill(bus.emit("ping", 1))
        w._fulfill("ignored")  # already ready
        self.assertEqual(w._result.payload, 1)
        # cancel with no shred / empty bucket removal
        w2 = SharedWait(bus, "once", "q")
        w2._bucket = []
        w2._cancel(object())
        w2._cancel(object())  # ValueError on second remove → ignored

        # fulfill while shred already cancelled must not reschedule
        def waiter():
            yield from bus.wait("gone")
            yield second

        shred = clock.spork(waiter())

        def peer():
            yield 10 * ms

        clock.spork(peer())
        clock.advance(0 * ms)
        parked = shred._shared_wait
        clock.unspork(shred)
        self.assertTrue(shred.cancelled)
        if parked is not None:
            parked._fulfill(1)  # cancelled branch
        clock.run()



if __name__ == "__main__":
    unittest.main()
