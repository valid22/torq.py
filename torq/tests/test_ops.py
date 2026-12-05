"""Shared domain operators: @ / .on / .to / .send / >> (+ audio * / <<)."""

import unittest

from torq import (
    Bound,
    Clock,
    Dur,
    Flow,
    Node,
    SimClock,
    Wait,
    as_bind_target,
    is_bind_target,
    ms,
    second,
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


if __name__ == "__main__":
    unittest.main()
