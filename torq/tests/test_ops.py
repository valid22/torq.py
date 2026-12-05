"""Shared domain operators: @ / .on / .to / .send / >> (+ audio * / <<, sim %)."""

import unittest

from torq import (
    Bound,
    Clock,
    Dur,
    Flow,
    Node,
    Quantized,
    SimClock,
    TickGrid,
    Time,
    Wait,
    as_bind_target,
    as_tick_grid,
    is_bind_target,
    is_tick_grid,
    ms,
    second,
    tick,
)
from torq.ops import Flow as OpsFlow


class BindTargetTest(unittest.TestCase):
    def test_clock_and_simclock_are_bind_targets(self):
        clock = Clock()
        sim = SimClock(second / 60)
        self.assertTrue(is_bind_target(clock))
        self.assertTrue(is_bind_target(sim))
        self.assertIs(as_bind_target(clock), clock)
        self.assertIs(as_bind_target(sim), sim)

    def test_rejects_non_targets(self):
        self.assertFalse(is_bind_target(None))
        self.assertFalse(is_bind_target(1))
        self.assertFalse(is_bind_target("main"))
        with self.assertRaises(TypeError):
            as_bind_target(None)
        with self.assertRaises(TypeError):
            as_bind_target(object())


class NodeFlowTest(unittest.TestCase):
    def test_to_and_rshift_record_handoff(self):
        kick = Node("kick")
        bus = Node("drums")
        dac = Node("dac")
        self.assertIs(kick.to(bus), bus)
        self.assertIs(bus >> dac, dac)
        self.assertEqual(kick.outs, (bus,))
        self.assertEqual(bus.outs, (dac,))

    def test_send_fans_out_and_returns_source(self):
        kick = Node("kick")
        midi = Node("midi")
        lab = Node("lab")
        self.assertIs(kick.send(midi, lab), kick)
        self.assertEqual(kick.outs, (midi, lab))

    def test_send_requires_targets(self):
        with self.assertRaises(TypeError):
            Node("kick").send()

    def test_matmul_and_on_bind_to_clock(self):
        kick = Node("kick")
        clock = Clock()
        bound = kick @ clock
        self.assertIsInstance(bound, Bound)
        self.assertIs(bound.source, kick)
        self.assertIs(bound.binding, clock)
        again = kick.on(clock)
        self.assertIsInstance(again, Bound)
        self.assertIs(again.source, kick)
        self.assertIs(again.binding, clock)

    def test_bound_rebind_and_handoff(self):
        kick = Node("kick")
        midi = Node("midi")
        lab = Node("lab")
        clock = Clock()
        sim = SimClock(10 * ms)
        bound = (kick @ clock).on(sim)
        self.assertIs(bound.binding, sim)
        self.assertIs(bound.source, kick)
        self.assertIs((kick @ clock).to(midi), midi)
        (kick @ sim).send(midi, lab)
        self.assertEqual(kick.outs, (midi, midi, lab))

    def test_bound_rshift_and_send_return_shapes(self):
        kick = Node("kick")
        bus = Node("bus")
        mark = Node("mark")
        clock = Clock()
        bound = kick @ clock
        self.assertIs(bound >> bus, bus)
        self.assertIs(bound.send(mark), bound)
        self.assertEqual(kick.outs, (bus, mark))

    def test_bound_proxies_source_attrs(self):
        kick = Node("kick")
        clock = Clock()
        bound = kick @ clock
        self.assertEqual(bound.name, "kick")
        self.assertEqual(bound.outs, ())

    def test_chain_bind_then_route(self):
        # Style rule from the draft: bind first, then route.
        src = Node("temp")
        dst = Node("ambient")
        clock = Clock()
        src = src @ clock
        self.assertIsInstance(src, Bound)
        src.to(dst)
        self.assertEqual(src.source.outs, (dst,))

    def test_existing_timing_idioms_untouched(self):
        clock = Clock()
        hits = []

        def junnu():
            hits.append(clock.now)
            yield 100 * ms
            hits.append(clock.now)

        clock.spork(junnu())
        clock.run()
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[1] - hits[0], 100 * ms)


class FlowBaseTest(unittest.TestCase):
    def test_bare_flow_to_raises(self):
        class Bare(Flow):
            pass

        with self.assertRaises(TypeError):
            Bare().to(Node("x"))

    def test_flow_exported_from_torq_matches_ops(self):
        self.assertIs(Flow, OpsFlow)

    def test_custom_bind_target_marker(self):
        class Eng:
            __torq_engine__ = True

        eng = Eng()
        node = Node("lead")
        bound = node @ eng
        self.assertIs(bound.binding, eng)


try:
    from torq.audio import AudioEngine
except ImportError:
    AudioEngine = None


@unittest.skipIf(AudioEngine is None, "torq._audio not built")
class AudioFlowTest(unittest.TestCase):
    def test_ugen_to_rshift_send_and_bind(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        gain = engine.Gain(0.2)
        sink = engine.Gain(0.0)
        self.assertIs(osc.to(gain), gain)
        self.assertIs(osc.send(sink), osc)
        bound = osc @ engine
        self.assertIsInstance(bound, Bound)
        self.assertIs(bound.binding, engine)
        self.assertIs(bound.source, osc)
        clock = Clock(sample_rate=48_000)
        self.assertIs((osc @ clock).binding, clock)
        buf = engine.render(100)
        self.assertEqual(len(buf), 100)

    def test_ugen_rejects_other_engine_bind(self):
        a = AudioEngine(48_000)
        b = AudioEngine(48_000)
        osc = a.SinOsc(220)
        with self.assertRaises(TypeError):
            osc @ b


@unittest.skipIf(AudioEngine is None, "torq._audio not built")
class AudioDomainSugarTest(unittest.TestCase):
    """Audio extras only: ``*`` gain on AudioNode; ``<<`` on AudioSink; keep ``~``."""

    def test_mul_inserts_gain_and_scales_render(self):
        from torq.audio import AudioNode, Gain, UGen

        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        self.assertIs(AudioNode, UGen)
        self.assertIsInstance(osc, AudioNode)
        scaled = osc * 0.25
        self.assertIsInstance(scaled, Gain)
        self.assertAlmostEqual(scaled.gain, 0.25)
        self.assertIs(scaled >> engine.dac, engine.dac)
        quiet = engine.render(4800)

        engine2 = AudioEngine(48_000)
        osc2 = engine2.SinOsc(440)
        loud = (osc2 * 0.8) >> engine2.dac
        self.assertIs(loud, engine2.dac)
        louder = engine2.render(4800)

        import numpy as np

        self.assertGreater(float(np.max(np.abs(louder))), float(np.max(np.abs(quiet))) * 2)

    def test_mul_rejects_non_number_and_leaves_dur_math(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(220)
        with self.assertRaises(TypeError):
            osc * "soft"
        with self.assertRaises(TypeError):
            osc * True
        # Dur × number stays duration math (type-disjoint from AudioNode gain).
        self.assertEqual((100 * ms) * 2, 200 * ms)
        self.assertIsInstance(~(50 * ms), Wait)
        self.assertIsInstance(~(Dur(1) / 10), Wait)

    def test_bound_mul_delegates_gain(self):
        from torq.audio import Gain

        engine = AudioEngine(48_000)
        osc = engine.SinOsc(330)
        scaled = (osc @ engine) * 0.4
        self.assertIsInstance(scaled, Gain)
        self.assertAlmostEqual(scaled.gain, 0.4)

    def test_sink_lshift_equals_rshift(self):
        from torq.audio import AudioSink

        engine = AudioEngine(48_000)
        self.assertIsInstance(engine.dac, AudioSink)
        self.assertIsInstance(engine.blackhole, AudioSink)
        osc = engine.SinOsc(440)
        self.assertIs(engine.dac << (osc * 0.2), engine.dac)
        buf = engine.render(2400)
        import numpy as np

        self.assertGreater(float(np.max(np.abs(buf))), 0.05)

        # blackhole << source is silent at dac
        engine2 = AudioEngine(48_000)
        loud = engine2.SinOsc(440)
        self.assertIs(engine2.blackhole << (loud * 1.0), engine2.blackhole)
        silent = engine2.render(1000)
        np.testing.assert_array_equal(silent, np.zeros(1000, dtype=np.float32))

    def test_lshift_only_on_sink_not_mid_chain_gain(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(110)
        mid = engine.Gain(0.5)
        with self.assertRaises(TypeError):
            mid << osc

    def test_core_ops_unchanged_alongside_sugar(self):
        engine = AudioEngine(48_000)
        osc = engine.SinOsc(440)
        bus = engine.Gain(0.3)
        self.assertIs(osc.to(bus), bus)
        self.assertIs(osc.send(engine.blackhole), osc)
        bound = osc @ engine
        self.assertIsInstance(bound, Bound)
        self.assertIs((osc * 0.1) >> engine.dac, engine.dac)


class SimGridQuantizeTest(unittest.TestCase):
    """Sim-domain ``%`` only: tick/step grids — not lab windows / plain int modulo."""

    def test_tick_factory_and_sim_grid(self):
        grid = tick(4)
        self.assertIsInstance(grid, TickGrid)
        self.assertEqual(grid.n, 4)
        self.assertEqual(grid.period, 4)
        self.assertTrue(is_tick_grid(grid))
        self.assertIs(as_tick_grid(grid), grid)
        sim = SimClock(second / 60)
        self.assertEqual(sim.grid(4), tick(4))
        self.assertEqual(sim.tick, 0)  # property stays the counter
        with self.assertRaises(TypeError):
            tick(True)
        with self.assertRaises(TypeError):
            tick(1.5)
        with self.assertRaises(ValueError):
            tick(0)
        with self.assertRaises(ValueError):
            tick(-2)
        with self.assertRaises(TypeError):
            as_tick_grid(4)
        with self.assertRaises(TypeError):
            as_tick_grid(100 * ms)

    def test_mod_returns_quantized_and_rejects_non_grid(self):
        impulse = Node("bot.impulse")
        q = impulse % tick(2)
        self.assertIsInstance(q, Quantized)
        self.assertIs(q.source, impulse)
        self.assertEqual(q.period, 2)
        self.assertEqual(q.grid, tick(2))
        # Plain int / Dur in patching position must not silently mean quantize.
        with self.assertRaises(TypeError):
            impulse % 4
        with self.assertRaises(TypeError):
            impulse % (2 * second)
        with self.assertRaises(TypeError):
            impulse % Dur(1)

    def test_due_every_nth_tick_and_snap(self):
        sim = SimClock(10 * ms)
        collision = Node("collision")
        gated = collision % sim.grid(4)
        hits = []

        @sim.on_step
        def laddu():
            if gated.due(sim):
                hits.append(sim.tick)

        self.assertFalse(gated.due(sim))  # tick 0
        sim.step(12)
        self.assertEqual(hits, [4, 8, 12])
        self.assertEqual(gated.snap_tick(sim), 12)
        self.assertEqual(gated.snap_time(sim), Time(0) + (10 * ms) * 12)
        sim.step(1)  # tick 13
        self.assertFalse(gated.due(sim))
        self.assertEqual(gated.snap_tick(sim), 12)
        self.assertEqual(gated.snap_time(sim), Time(0) + 120 * ms)

    def test_bound_mod_and_fire_handoff(self):
        sim = SimClock(second / 60)
        impulse = Node("impulse")
        sfx = Node("sfx")
        gated = (impulse @ sim) % tick(3)
        self.assertIsInstance(gated, Quantized)
        self.assertIs(gated.source, impulse)
        self.assertIsNone(gated.fire(sfx, sim))  # tick 0
        self.assertEqual(impulse.outs, ())
        sim.step(3)
        self.assertIs(gated.fire(sfx, sim), sfx)
        self.assertEqual(impulse.outs, (sfx,))
        # Structural >> still records even off-grid (gate via due/fire).
        sim.step(1)
        off = Node("off")
        self.assertIs(gated >> off, off)
        self.assertEqual(impulse.outs, (sfx, off))

    def test_requantize_and_parenthesize_style(self):
        sim = SimClock(5 * ms)
        src = Node("a")
        dst = Node("b")
        q2 = src % tick(2)
        q4 = q2 % tick(4)  # new grid on underlying source
        self.assertEqual(q4.period, 4)
        self.assertIs(q4.source, src)
        # Style: bind first / parenthesize mixes with @.
        bound = (src @ sim) % tick(2)
        hits = []

        @sim.on_update
        def junnu():
            if bound.due(sim):
                bound.to(dst)
                hits.append(sim.tick)

        sim.step(6)
        self.assertEqual(hits, [2, 4, 6])
        self.assertEqual(src.outs, (dst, dst, dst))


class OpsPublicErrorsTest(unittest.TestCase):
    """Remaining public ops constructors, repr/hash, and typed error messages."""

    def test_tick_grid_eq_hash_repr(self):
        a = tick(4)
        b = tick(4)
        c = tick(8)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)
        self.assertIs(a.__eq__(4), NotImplemented)
        self.assertEqual({a, b}, {a})
        self.assertEqual(repr(a), "tick(4)")

    def test_bound_and_quantized_ctor_errors(self):
        clock = Clock()
        with self.assertRaisesRegex(TypeError, "Bound source must be a Flow"):
            Bound(object(), clock)  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "Quantized source must be a Flow"):
            Quantized(object(), tick(2))  # type: ignore[arg-type]
        self.assertIn("Bound(", repr(Node("x") @ clock))
        self.assertIn("%", repr(Node("y") % tick(2)))

    def test_node_name_clear_and_none_handoff(self):
        with self.assertRaisesRegex(TypeError, "node name must be str"):
            Node(1)  # type: ignore[arg-type]
        named = Node("kick")
        bare = Node()
        self.assertEqual(repr(named), "Node('kick')")
        self.assertEqual(repr(bare), "Node()")
        named.to(bare)
        self.assertEqual(named.outs, (bare,))
        named.clear()
        self.assertEqual(named.outs, ())
        with self.assertRaisesRegex(TypeError, "cannot hand off to None"):
            named.to(None)

    def test_quantized_due_snap_errors_and_send(self):
        q = Node("hit") % tick(2)
        with self.assertRaisesRegex(TypeError, "cannot test grid due"):
            q.due(object())
        with self.assertRaisesRegex(TypeError, "cannot snap grid"):
            q.snap_tick(object())

        class NegTick:
            tick = -1
            dt = second

        with self.assertRaisesRegex(ValueError, "sim tick must be non-negative"):
            q.snap_tick(NegTick())

        class NoDt:
            tick = 4

        with self.assertRaisesRegex(TypeError, "cannot snap time"):
            q.snap_time(NoDt())

        sim = SimClock(10 * ms)
        bound_q = q.on(sim)
        self.assertIsInstance(bound_q, Bound)
        a, b = Node("a"), Node("b")
        self.assertIs(q.send(a, b), q)
        self.assertEqual(q.source.outs, (a, b))
        # __getattr__ proxies to source
        self.assertEqual(q.name, "hit")

    def test_send_notimplemented_target(self):
        class Stubborn(Flow):
            def to(self, target):
                return NotImplemented

        with self.assertRaisesRegex(TypeError, "cannot send from Stubborn"):
            Stubborn().send(Node("x"))

    def test_flow_rshift_notimplemented(self):
        class Stubborn(Flow):
            def to(self, target):
                return NotImplemented

        self.assertIs(Stubborn().__rshift__(Node("x")), NotImplemented)


if __name__ == "__main__":
    unittest.main()
