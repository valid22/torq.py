"""Lab timing: stimuli, DAQ windows, protocols, deterministic timelines."""

import unittest

from torque import Clock, Time, ms, second
from torque.lab import (
    Protocol,
    Stimulus,
    StubDAQ,
    StubDriver,
    Timeline,
    TimelineEvent,
    Window,
)


def _zero():
    return Time(0)


class LabTypesTest(unittest.TestCase):
    def test_stimulus_and_window_ends(self):
        stim = Stimulus("click", 100 * ms, 20 * ms, payload={"db": -6})
        self.assertEqual(stim.end, 120 * ms)
        self.assertEqual(stim.payload, {"db": -6})
        win = Window("mic", 50 * ms, 200 * ms, channels=["ch0", "ch1"], rate=2000)
        self.assertEqual(win.end, 250 * ms)
        self.assertEqual(win.channels, ("ch0", "ch1"))
        self.assertEqual(win.rate, 2000)

    def test_illegal_values(self):
        with self.assertRaises(TypeError):
            Stimulus("", second, second)
        with self.assertRaises(TypeError):
            Stimulus("x", -ms, second)
        with self.assertRaises(TypeError):
            Window("w", second, -ms)
        with self.assertRaises(ValueError):
            Window("w", second, second, rate=0)
        with self.assertRaises(TypeError):
            Stimulus("x", Time(0), second)


class ProtocolPlanTest(unittest.TestCase):
    def test_sequential_builder_cursor(self):
        proto = (
            Protocol("habituation")
            .window("adc", duration=100 * ms, channels="mic")
            .stimulus("click", duration=10 * ms, onset=20 * ms, advance=False)
            .mark("peak")
            .isi(50 * ms)
            .stimulus("click", duration=10 * ms)
        )
        # window 0→100; mark at 100; isi → 150; second click 150→160
        self.assertEqual(proto.duration, 160 * ms)
        self.assertEqual(proto.cursor, 160 * ms)
        self.assertEqual(
            [(e.time, e.kind, e.name) for e in proto.plan().events],
            [
                (_zero(), "window_open", "adc"),
                (_zero() + 20 * ms, "stimulus_on", "click"),
                (_zero() + 30 * ms, "stimulus_off", "click"),
                (_zero() + 100 * ms, "mark", "peak"),
                (_zero() + 100 * ms, "window_close", "adc"),
                (_zero() + 150 * ms, "stimulus_on", "click"),
                (_zero() + 160 * ms, "stimulus_off", "click"),
            ],
        )

    def test_plan_is_deterministic_and_brackets_stimulus(self):
        proto = Protocol("trial")
        proto.window("adc", duration=80 * ms, start=0 * ms, channels=("ch0",), advance=False)
        proto.stimulus("tone", duration=20 * ms, onset=30 * ms, payload="A4", advance=False)
        proto.wait(80 * ms)
        timeline = proto.plan()
        self.assertEqual(timeline.duration, 80 * ms)
        self.assertEqual(
            [(e.kind, e.name, e.time) for e in timeline.events],
            [
                ("window_open", "adc", _zero()),
                ("stimulus_on", "tone", _zero() + 30 * ms),
                ("stimulus_off", "tone", _zero() + 50 * ms),
                ("window_close", "adc", _zero() + 80 * ms),
            ],
        )
        self.assertEqual(proto.plan(), proto.plan())
        self.assertEqual(timeline.of_kind("stimulus_on")[0].payload, "A4")

    def test_times_and_extend(self):
        trial = (
            Protocol("trial")
            .stimulus("flash", duration=10 * ms)
            .isi(40 * ms)
        )
        block = trial.times(3)
        self.assertEqual(block.duration, 150 * ms)
        self.assertEqual(len(block.stimuli), 3)
        self.assertEqual(block.stimuli[2].onset, 100 * ms)

        other = Protocol("tail").mark("done")
        block.extend(other)
        self.assertEqual(block.marks[-1], (150 * ms, "done"))


class ProtocolRunTest(unittest.TestCase):
    def test_run_matches_plan_and_stubs(self):
        proto = (
            Protocol("session")
            .mark("start")
            .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
            .stimulus("meow", duration=20 * ms, onset=25 * ms, payload={"who": "Laddu"}, advance=False)
            .wait(100 * ms)
            .mark("end")
        )
        clock = Clock()
        driver = StubDriver()
        daq = StubDAQ(sample_rate=1000)
        timeline, fired = proto.run(clock, driver=driver, daq=daq)

        self.assertEqual(timeline, proto.plan())
        self.assertEqual([e.kind for e in fired], [e.kind for e in timeline.events])
        self.assertEqual(clock.now, _zero() + 100 * ms)
        self.assertEqual(
            driver.log,
            [
                ("stimulus_on", "meow", _zero() + 25 * ms, {"who": "Laddu"}),
                ("stimulus_off", "meow", _zero() + 45 * ms, {"who": "Laddu"}),
            ],
        )
        self.assertEqual(
            [entry[0] for entry in daq.log],
            ["window_open", "window_close"],
        )
        buf = daq.buffers["adc"][0]
        self.assertEqual(buf["start"], _zero())
        self.assertEqual(buf["end"], _zero() + 100 * ms)
        self.assertEqual(len(buf["samples"]), 100)
        self.assertEqual(buf["channels"], ("mic",))

    def test_two_runs_match(self):
        def once():
            proto = (
                Protocol("ab")
                .stimulus("a", duration=10 * ms)
                .isi(10 * ms)
                .stimulus("b", duration=10 * ms)
            )
            clock = Clock()
            timeline, fired = proto.run(clock)
            return [(e.time, e.kind, e.name) for e in fired], clock.now

        self.assertEqual(once(), once())

    def test_play_requires_dur_waits_only(self):
        proto = Protocol("x").stimulus("a", duration=second)
        clock = Clock()
        with clock:
            clock.spork(proto.play())
        clock.run()
        self.assertEqual(clock.now, _zero() + second)

    def test_origin_shift(self):
        proto = Protocol("late").stimulus("tick", duration=ms)
        timeline = proto.plan(origin=_zero() + second)
        self.assertEqual(timeline.events[0].time, _zero() + second)
        self.assertEqual(timeline.events[1].time, _zero() + second + ms)


class TimelineTest(unittest.TestCase):
    def test_event_ordering_at_same_instant(self):
        from torque import Dur

        events = [
            TimelineEvent(_zero(), "window_close", "w"),
            TimelineEvent(_zero(), "stimulus_on", "s"),
            TimelineEvent(_zero(), "mark", "m"),
            TimelineEvent(_zero(), "stimulus_off", "s"),
            TimelineEvent(_zero(), "window_open", "w"),
        ]
        timeline = Timeline(events, duration=Dur(0))
        self.assertEqual(
            [e.kind for e in timeline.events],
            ["window_open", "stimulus_on", "mark", "stimulus_off", "window_close"],
        )


if __name__ == "__main__":
    unittest.main()
