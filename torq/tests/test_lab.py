"""Lab timing: stimuli, DAQ windows, protocols, deterministic timelines."""

import csv
import io
import json
import os
import tempfile
import unittest

from torq import Bound, Clock, Dur, LabEngine, Metric, Sensor, Time, metric, ms, second, sensor
from torq.lab import (
    DAQDevice,
    Protocol,
    SampleRecord,
    Session,
    Stimulus,
    StimulusDriver,
    StubDAQ,
    StubDriver,
    Timeline,
    TimelineEvent,
    TrialResult,
    Window,
    dumps_session_csv,
    dumps_timeline,
    engine,
    loads_timeline,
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
        self.assertEqual(buf["start"], "0")
        self.assertEqual(buf["end"], "1/10")
        self.assertEqual(len(buf["samples"]), 100)
        self.assertEqual(buf["channels"], ["mic"])
        self.assertEqual(buf["by_channel"]["mic"], [0.0] * 100)
        self.assertEqual(
            buf["marks"],
            [["start", "0"], ["end", "1/10"]],
        )
        self.assertTrue(driver.ops[0] == ("arm",))
        self.assertTrue(driver.ops[-1] == ("disarm",))
        self.assertIn(("mark", "start", _zero()), driver.ops)
        self.assertIn(("mark", "start", _zero()), daq.ops)
        self.assertFalse(driver.armed)
        self.assertFalse(daq.armed)
        self.assertEqual(len(daq.records), 1)
        self.assertIsInstance(daq.records[0], SampleRecord)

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
        from torq import Dur

        events = [
            TimelineEvent(_zero(), "window_close", "w"),
            TimelineEvent(_zero(), "stimulus_on", "s"),
            TimelineEvent(_zero(), "inject", "w", payload={"mic": 1.0}),
            TimelineEvent(_zero(), "mark", "m"),
            TimelineEvent(_zero(), "stimulus_off", "s"),
            TimelineEvent(_zero(), "window_open", "w"),
        ]
        timeline = Timeline(events, duration=Dur(0))
        self.assertEqual(
            [e.kind for e in timeline.events],
            [
                "window_open",
                "stimulus_on",
                "mark",
                "inject",
                "stimulus_off",
                "window_close",
            ],
        )


class TimelineJsonTest(unittest.TestCase):
    def test_plan_json_round_trip_equals_timeline(self):
        proto = (
            Protocol("meow-trial")
            .mark("ready")
            .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
            .stimulus(
                "meow",
                duration=20 * ms,
                onset=25 * ms,
                payload={"who": "Laddu"},
                advance=False,
            )
            .inject({"mic": 0.75}, at=30 * ms, window="adc")
            .wait(100 * ms)
            .mark("done")
        )
        planned = proto.plan()
        text = dumps_timeline(planned, sort_keys=True)
        self.assertEqual(json.dumps(planned.as_dict(), sort_keys=True), text)
        restored = loads_timeline(text)
        self.assertEqual(restored, planned)
        self.assertEqual(loads_timeline(planned.as_dict()), planned)
        injects = restored.of_kind("inject")
        self.assertEqual(len(injects), 1)
        self.assertEqual(injects[0].name, "adc")
        self.assertEqual(injects[0].payload, {"mic": 0.75})

    def test_non_json_payload_raises(self):
        event = TimelineEvent(_zero(), "mark", "x", payload=object())
        with self.assertRaises(TypeError):
            event.as_dict()
        with self.assertRaises(TypeError):
            Timeline([event]).as_dict()


class ProtocolInjectTest(unittest.TestCase):
    def test_plan_includes_inject_edge(self):
        proto = (
            Protocol("meow-trial")
            .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
            .stimulus(
                "meow",
                duration=20 * ms,
                onset=25 * ms,
                payload={"who": "Laddu"},
                advance=False,
            )
            .inject({"mic": 0.5}, at=40 * ms, window="adc")
            .wait(100 * ms)
        )
        timeline = proto.plan()
        self.assertEqual(
            [(e.time, e.kind, e.name, e.payload) for e in timeline.events],
            [
                (_zero(), "window_open", "adc", None),
                (_zero() + 25 * ms, "stimulus_on", "meow", {"who": "Laddu"}),
                (_zero() + 40 * ms, "inject", "adc", {"mic": 0.5}),
                (_zero() + 45 * ms, "stimulus_off", "meow", {"who": "Laddu"}),
                (_zero() + 100 * ms, "window_close", "adc", None),
            ],
        )
        self.assertEqual(proto.injects, ((40 * ms, {"mic": 0.5}, "adc"),))
        self.assertEqual(proto.plan(), proto.plan())

    def test_run_applies_inject_like_hand_baseline(self):
        def planned_run():
            proto = (
                Protocol("meow-trial")
                .window(
                    "adc",
                    duration=10 * ms,
                    channels=("mic", "force"),
                    rate=1000,
                    advance=False,
                )
                .inject({"mic": 0.5, "force": -1.0}, at=4 * ms, window="adc")
                .inject([0.25, 2.0], at=5 * ms, window="adc")
                .wait(10 * ms)
            )
            daq = StubDAQ(sample_rate=1000)
            proto.run(Clock(), daq=daq)
            return daq.records[0]

        def hand_baseline():
            daq = StubDAQ(sample_rate=1000)
            win = Window(
                "adc", 0 * ms, 10 * ms, channels=("mic", "force"), rate=1000
            )
            daq.arm()
            daq.window_open(win, _zero())
            daq.inject(_zero() + 4 * ms, {"mic": 0.5, "force": -1.0}, window="adc")
            daq.inject(_zero() + 5 * ms, [0.25, 2.0], window="adc")
            daq.window_close(win, _zero() + 10 * ms)
            daq.disarm()
            return daq.records[0]

        planned = planned_run()
        hand = hand_baseline()
        self.assertEqual(planned.by_channel, hand.by_channel)
        self.assertEqual(planned.samples, hand.samples)
        self.assertEqual(planned.as_dict(), hand.as_dict())

    def test_named_inject_outside_window_raises(self):
        proto = (
            Protocol("late")
            .window("adc", duration=10 * ms, channels=("mic",), advance=False)
            .inject({"mic": 1.0}, at=20 * ms, window="adc")
            .wait(25 * ms)
        )
        with self.assertRaises(KeyError):
            proto.run(Clock(), daq=StubDAQ(sample_rate=1000))

    def test_session_trials_deterministic_with_inject(self):
        proto = (
            Protocol("meow-trial")
            .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
            .stimulus(
                "meow",
                duration=20 * ms,
                onset=25 * ms,
                payload={"who": "Laddu"},
                advance=False,
            )
            .inject({"mic": 0.8}, at=30 * ms, window="adc")
            .wait(100 * ms)
        )

        def once():
            clock = Clock()
            daq = StubDAQ(sample_rate=1000)
            session = Session(proto, isi=25 * ms, name="junnu-inject")
            session.run(clock, trials=3, daq=daq)
            return (
                session.as_dict(),
                [rec.by_channel["mic"][30] for rec in daq.records],
            )

        first, peaks = once()
        self.assertEqual(peaks, [0.8, 0.8, 0.8])
        self.assertEqual(once(), (first, peaks))
        self.assertEqual(
            [e["kind"] for e in first["trials"][0]["timeline"]["events"] if e["kind"] == "inject"],
            ["inject"],
        )

    def test_inject_extend_and_illegal(self):
        base = (
            Protocol("a")
            .window("adc", duration=10 * ms, channels=("mic",), advance=False)
            .inject({"mic": 1.0}, at=5 * ms, window="adc")
            .wait(10 * ms)
        )
        block = base.times(2)
        self.assertEqual(len(block.injects), 2)
        self.assertEqual(block.injects[1][0], 15 * ms)

        with self.assertRaises(TypeError):
            Protocol("x").inject(object())
        with self.assertRaises(TypeError):
            Protocol("x").inject({"mic": 1.0}, at=-ms)
        with self.assertRaises(TypeError):
            Protocol("x").inject({"mic": 1.0}, window="")


class DriverInterfaceTest(unittest.TestCase):
    def test_base_classes_are_noop_safe(self):
        driver = StimulusDriver()
        daq = DAQDevice()
        stim = Stimulus("x", ms, ms)
        win = Window("w", ms, ms, channels="ch0")
        when = _zero()
        driver.arm()
        driver.stimulus_on(stim, when)
        driver.mark("m", when)
        driver.set_line("ttl0", True, when=when)
        driver.pulse("ttl0", when=when)
        driver.stimulus_off(stim, when)
        driver.disarm()
        daq.configure(channels=("ch0",), rate=500)
        daq.arm()
        daq.window_open(win, when)
        daq.inject(when, {"ch0": 1.0})
        daq.mark("m", when)
        daq.window_close(win, when)
        daq.disarm()
        self.assertFalse(driver.armed)
        self.assertFalse(daq.armed)

    def test_stub_driver_lines_and_payload(self):
        driver = StubDriver(lines=("ttl0", "ttl1"))
        self.assertEqual(driver.lines, {"ttl0": False, "ttl1": False})
        stim = Stimulus("flash", 0 * ms, 10 * ms, payload={"line": "ttl0", "v": 5})
        driver.arm()
        driver.stimulus_on(stim, _zero())
        self.assertTrue(driver.get_line("ttl0"))
        self.assertEqual(driver.active, ("flash",))
        driver.stimulus_off(stim, _zero() + 10 * ms)
        self.assertFalse(driver.get_line("ttl0"))
        self.assertEqual(driver.active, ())
        driver.pulse("ttl1", when=_zero() + 20 * ms)
        self.assertFalse(driver.get_line("ttl1"))
        self.assertEqual(
            [op[0] for op in driver.ops if op[0] == "set_line"],
            ["set_line", "set_line", "set_line", "set_line"],
        )
        with self.assertRaises(TypeError):
            driver.set_line("ttl0", 2)

    def test_stub_daq_inject_and_configure(self):
        daq = StubDAQ(sample_rate=1000)
        daq.configure(channels=("mic", "force"), rate=1000)
        win = Window("adc", 0 * ms, 10 * ms, channels=("mic", "force"), rate=1000)
        daq.arm()
        daq.window_open(win, _zero())
        daq.inject(_zero() + 4 * ms, {"mic": 0.5, "force": -1.0})
        daq.inject(_zero() + 5 * ms, [0.25, 2.0], window="adc")
        daq.mark("peak", _zero() + 5 * ms)
        daq.window_close(win, _zero() + 10 * ms)
        rec = daq.records[0]
        self.assertEqual(len(rec.samples), 10)
        self.assertEqual(rec.by_channel["mic"][4], 0.5)
        self.assertEqual(rec.by_channel["force"][4], -1.0)
        self.assertEqual(rec.by_channel["mic"][5], 0.25)
        self.assertEqual(rec.by_channel["force"][5], 2.0)
        self.assertEqual(rec.samples[4], 0.5)  # flat follows first channel
        self.assertEqual(rec.marks, (("peak", _zero() + 5 * ms),))
        self.assertEqual(daq.open_windows, ())
        with self.assertRaises(KeyError):
            daq.inject(_zero(), {"mic": 1.0}, window="adc")

    def test_run_without_arm(self):
        proto = Protocol("x").stimulus("a", duration=ms)
        driver = StubDriver()
        timeline, fired = proto.run(Clock(), driver=driver, arm=False)
        self.assertEqual([e.kind for e in fired], ["stimulus_on", "stimulus_off"])
        self.assertNotIn(("arm",), driver.ops)
        self.assertEqual(len(timeline.events), 2)


def _meow_trial():
    return (
        Protocol("meow-trial")
        .mark("ready")
        .window("adc", duration=100 * ms, channels=("mic",), rate=1000, advance=False)
        .stimulus(
            "meow",
            duration=20 * ms,
            onset=25 * ms,
            payload={"who": "Laddu", "line": "ttl0"},
            advance=False,
        )
        .wait(100 * ms)
        .mark("done")
    )


class SessionTest(unittest.TestCase):
    def test_three_trials_index_records_and_match_plan(self):
        proto = _meow_trial()
        clock = Clock()
        driver = StubDriver(lines=("ttl0",))
        daq = StubDAQ(sample_rate=1000)
        session = Session(proto, isi=50 * ms, name="junnu-block")
        session.run(clock, trials=3, driver=driver, daq=daq)

        self.assertEqual(len(session.trials), 3)
        self.assertEqual(len(daq.records), 3)  # one window × 3 trials
        self.assertEqual(session.name, "junnu-block")
        self.assertEqual(session.isi, 50 * ms)

        for trial in session.trials:
            self.assertIsInstance(trial, TrialResult)
            planned = proto.plan(origin=trial.origin)
            self.assertEqual(trial.timeline, planned)
            self.assertEqual(
                [(e.time, e.kind, e.name) for e in trial.fired],
                [(e.time, e.kind, e.name) for e in planned.events],
            )
            self.assertEqual(len(trial.records), 1)
            self.assertEqual(trial.records[0].name, "adc")
            self.assertEqual(
                trial.driver_log,
                (
                    ("stimulus_on", "meow", trial.origin + 25 * ms, {"who": "Laddu", "line": "ttl0"}),
                    ("stimulus_off", "meow", trial.origin + 45 * ms, {"who": "Laddu", "line": "ttl0"}),
                ),
            )

        # Origins advance by trial duration + isi
        self.assertEqual(session.trials[0].origin, _zero())
        self.assertEqual(session.trials[1].origin, _zero() + 150 * ms)
        self.assertEqual(session.trials[2].origin, _zero() + 300 * ms)
        self.assertEqual(clock.now, _zero() + 400 * ms)

        # TTL cleared between trials via reset; still low after session
        self.assertFalse(driver.get_line("ttl0"))
        self.assertEqual(driver.active, ())
        self.assertEqual(daq.open_windows, ())

        # Arm once around the whole session
        self.assertEqual(driver.ops.count(("arm",)), 1)
        self.assertEqual(driver.ops.count(("disarm",)), 1)
        self.assertEqual(daq.ops.count(("arm",)), 1)
        self.assertEqual(daq.ops.count(("disarm",)), 1)
        self.assertEqual(driver.ops.count(("reset",)), 2)
        self.assertEqual(daq.ops.count(("reset",)), 2)
        self.assertFalse(driver.armed)
        self.assertFalse(daq.armed)

    def test_two_sessions_match_as_dict(self):
        def once():
            proto = _meow_trial()
            clock = Clock()
            driver = StubDriver(lines=("ttl0",))
            daq = StubDAQ(sample_rate=1000)
            session = Session(proto, isi=25 * ms)
            session.run(clock, trials=3, driver=driver, daq=daq)
            return session.as_dict()

        self.assertEqual(once(), once())

    def test_session_json_stable_across_runs(self):
        def once():
            proto = _meow_trial()
            clock = Clock()
            driver = StubDriver(lines=("ttl0",))
            daq = StubDAQ(sample_rate=1000)
            session = Session(proto, isi=25 * ms, name="junnu-json")
            session.run(clock, trials=3, driver=driver, daq=daq)
            payload = session.to_jsonable()
            text = session.to_json(sort_keys=True, separators=(",", ":"))
            # stdlib json accepts the snapshot without a custom encoder
            self.assertEqual(json.dumps(payload, sort_keys=True, separators=(",", ":")), text)
            return text

        self.assertEqual(once(), once())

    def test_arm_false_skips_session_arm(self):
        proto = Protocol("x").stimulus("a", duration=ms)
        driver = StubDriver()
        session = Session(proto)
        session.run(Clock(), trials=2, driver=driver, arm=False)
        self.assertNotIn(("arm",), driver.ops)
        self.assertNotIn(("disarm",), driver.ops)
        self.assertEqual(driver.ops.count(("reset",)), 1)
        self.assertEqual(len(session.trials), 2)

    def test_illegal_trials(self):
        with self.assertRaises(ValueError):
            Session(Protocol("x")).run(Clock(), trials=0)
        with self.assertRaises(TypeError):
            Session("not-a-protocol")
        with self.assertRaises(TypeError):
            Session(Protocol("x"), isi=-ms)

    def test_default_order_and_zero_isi_on_first_trial(self):
        proto = _meow_trial()
        session = Session(proto, isi=50 * ms)
        session.run(Clock(), trials=3, driver=StubDriver(lines=("ttl0",)), daq=StubDAQ())
        self.assertEqual(session.order, (0, 1, 2))
        self.assertFalse(session.shuffle)
        self.assertIsNone(session.seed)
        self.assertIsNone(session.isi_jitter)
        self.assertEqual(
            [t.planned_index for t in session.trials],
            [0, 1, 2],
        )
        self.assertEqual(session.trials[0].isi, Dur(0))
        self.assertEqual(session.trials[1].isi, 50 * ms)
        self.assertEqual(session.trials[2].isi, 50 * ms)
        payload = session.as_dict()
        self.assertEqual(payload["order"], [0, 1, 2])
        self.assertEqual(payload["shuffle"], False)
        self.assertIsNone(payload["seed"])
        self.assertIsNone(payload["isi_jitter"])
        self.assertEqual(payload["trials"][0]["isi"], "0")
        self.assertEqual(payload["trials"][0]["planned_index"], 0)

    def test_shuffle_same_seed_same_order(self):
        def once(seed):
            proto = _meow_trial()
            session = Session(proto, isi=10 * ms)
            session.run(
                Clock(),
                trials=5,
                driver=StubDriver(lines=("ttl0",)),
                daq=StubDAQ(),
                shuffle=True,
                seed=seed,
            )
            return session.order, [t.planned_index for t in session.trials], session.to_json(
                sort_keys=True, separators=(",", ":")
            )

        a_order, a_planned, a_json = once(7)
        b_order, b_planned, b_json = once(7)
        c_order, _, _ = once(8)
        self.assertEqual(a_order, b_order)
        self.assertEqual(a_planned, b_planned)
        self.assertEqual(a_json, b_json)
        self.assertEqual(sorted(a_order), [0, 1, 2, 3, 4])
        self.assertNotEqual(a_order, (0, 1, 2, 3, 4))
        self.assertNotEqual(a_order, c_order)

    def test_shuffle_default_seed_zero(self):
        session = Session(_meow_trial(), isi=ms)
        session.run(
            Clock(),
            trials=4,
            driver=StubDriver(lines=("ttl0",)),
            daq=StubDAQ(),
            shuffle=True,
        )
        explicit = Session(_meow_trial(), isi=ms)
        explicit.run(
            Clock(),
            trials=4,
            driver=StubDriver(lines=("ttl0",)),
            daq=StubDAQ(),
            shuffle=True,
            seed=0,
        )
        self.assertEqual(session.seed, 0)
        self.assertEqual(session.order, explicit.order)

    def test_fixed_isi_jitter(self):
        proto = _meow_trial()
        session = Session(proto, isi=50 * ms)
        session.run(
            Clock(),
            trials=3,
            driver=StubDriver(lines=("ttl0",)),
            daq=StubDAQ(),
            isi_jitter=10 * ms,
        )
        self.assertEqual(session.isi_jitter, 10 * ms)
        self.assertIsNone(session.seed)  # fixed Dur needs no RNG
        self.assertEqual(session.trials[0].isi, Dur(0))
        self.assertEqual(session.trials[1].isi, 60 * ms)
        self.assertEqual(session.trials[2].isi, 60 * ms)
        # origin advances by trial duration (100ms) + effective isi
        self.assertEqual(session.trials[0].origin, _zero())
        self.assertEqual(session.trials[1].origin, _zero() + 160 * ms)
        self.assertEqual(session.trials[2].origin, _zero() + 320 * ms)
        self.assertEqual(session.as_dict()["isi_jitter"], "1/100")

    def test_range_isi_jitter_deterministic(self):
        def once(seed):
            session = Session(_meow_trial(), isi=40 * ms)
            session.run(
                Clock(),
                trials=4,
                driver=StubDriver(lines=("ttl0",)),
                daq=StubDAQ(),
                isi_jitter=(5 * ms, 15 * ms),
                seed=seed,
            )
            return (
                [t.isi for t in session.trials],
                [t.origin for t in session.trials],
                session.as_dict(),
            )

        a_isis, a_origins, a_dict = once(3)
        b_isis, b_origins, b_dict = once(3)
        c_isis, _, _ = once(4)
        self.assertEqual(a_isis, b_isis)
        self.assertEqual(a_origins, b_origins)
        self.assertEqual(a_dict, b_dict)
        self.assertEqual(a_isis[0].seconds, 0)
        for isi in a_isis[1:]:
            self.assertGreaterEqual(isi, 45 * ms)  # 40 + 5
            self.assertLessEqual(isi, 55 * ms)  # 40 + 15
        self.assertNotEqual(a_isis, c_isis)
        self.assertEqual(a_dict["isi_jitter"], ["1/200", "3/200"])
        self.assertEqual(a_dict["seed"], 3)

    def test_shuffle_and_jitter_share_seed_stream(self):
        def once(seed):
            session = Session(_meow_trial(), isi=20 * ms)
            session.run(
                Clock(),
                trials=5,
                driver=StubDriver(lines=("ttl0",)),
                daq=StubDAQ(),
                shuffle=True,
                isi_jitter=(ms, 10 * ms),
                seed=seed,
            )
            return session.order, [t.isi for t in session.trials], session.to_json(
                sort_keys=True
            )

        self.assertEqual(once(11), once(11))
        order_a, isis_a, _ = once(11)
        order_b, isis_b, _ = once(12)
        self.assertTrue(order_a != order_b or isis_a != isis_b)

    def test_illegal_shuffle_jitter_args(self):
        session = Session(Protocol("x").stimulus("a", duration=ms))
        with self.assertRaises(TypeError):
            session.run(Clock(), trials=2, shuffle="yes")
        with self.assertRaises(TypeError):
            session.run(Clock(), trials=2, seed=1.5)
        with self.assertRaises(TypeError):
            session.run(Clock(), trials=2, isi_jitter=-ms)
        with self.assertRaises(ValueError):
            session.run(Clock(), trials=2, isi_jitter=(10 * ms, ms))
        with self.assertRaises(TypeError):
            session.run(Clock(), trials=2, isi_jitter=(ms, "nope"))

    def test_session_csv_stable_and_recovers_shuffle(self):
        def once():
            session = Session(_meow_trial(), isi=25 * ms, name="junnu-csv")
            session.run(
                Clock(),
                trials=5,
                driver=StubDriver(lines=("ttl0",)),
                daq=StubDAQ(),
                shuffle=True,
                seed=7,
                isi_jitter=(5 * ms, 15 * ms),
            )
            text = dumps_session_csv(session)
            buf = io.StringIO()
            self.assertIsNone(session.to_csv(buf))
            self.assertEqual(buf.getvalue(), text)
            return session, text

        session_a, text_a = once()
        session_b, text_b = once()
        self.assertEqual(text_a, text_b)
        self.assertTrue(text_a.startswith(
            "name,session_isi,shuffle,seed,isi_jitter,order,index,planned_index,origin,isi\n"
        ))
        rows = list(csv.DictReader(io.StringIO(text_a)))
        self.assertEqual(len(rows), 5)
        order = [int(part) for part in rows[0]["order"].split(";")]
        planned = [int(row["planned_index"]) for row in rows]
        indices = [int(row["index"]) for row in rows]
        self.assertEqual(order, list(session_a.order))
        self.assertEqual(planned, [t.planned_index for t in session_a.trials])
        self.assertEqual(planned, order)
        self.assertEqual(indices, list(range(5)))
        self.assertEqual(rows[0]["name"], "junnu-csv")
        self.assertEqual(rows[0]["shuffle"], "true")
        self.assertEqual(rows[0]["seed"], "7")
        self.assertEqual(rows[0]["session_isi"], "1/40")  # 25 ms
        self.assertIn(";", rows[0]["isi_jitter"])
        self.assertEqual(rows[0]["isi"], "0")
        for row, trial in zip(rows, session_a.trials):
            self.assertEqual(row["isi"], trial.as_dict()["isi"])
            self.assertEqual(row["origin"], trial.as_dict()["origin"])
        self.assertEqual(session_a.order, session_b.order)

    def test_session_csv_empty_and_path(self):
        empty = Session(Protocol("x").stimulus("a", duration=ms), name="idle")
        text = dumps_session_csv(empty)
        self.assertEqual(
            text,
            "name,session_isi,shuffle,seed,isi_jitter,order,index,planned_index,origin,isi\n",
        )
        rows = list(csv.DictReader(io.StringIO(text)))
        self.assertEqual(rows, [])

        session = Session(_meow_trial(), isi=50 * ms, name="junnu-sheet")
        session.run(
            Clock(),
            trials=3,
            driver=StubDriver(lines=("ttl0",)),
            daq=StubDAQ(),
            shuffle=True,
            seed=3,
        )
        expected = dumps_session_csv(session)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "junnu.csv")
            session.to_csv(path)
            with open(path, encoding="utf-8", newline="") as handle:
                self.assertEqual(handle.read(), expected)

        with self.assertRaises(TypeError):
            dumps_session_csv("not-a-session")


class ProbeMarkTest(unittest.TestCase):
    def test_sensor_probe_mark_and_bind(self):
        clock = Clock()
        temp = sensor("temp_c").probe()
        self.assertIsInstance(temp, Sensor)
        self.assertTrue(temp.probed)
        self.assertIs(temp.mark("baseline"), temp)
        self.assertIs(temp.mark("peak", when=100 * ms, payload={"who": "junnu"}), temp)
        self.assertEqual(
            temp.marks,
            (("baseline", None, None), ("peak", 100 * ms, {"who": "junnu"})),
        )
        bound = temp.on(clock)
        self.assertIsInstance(bound, Bound)
        self.assertIs(bound.binding, clock)
        self.assertIs(bound.source, temp)
        bound.mark("after-bind")
        self.assertEqual(temp.marks[-1], ("after-bind", None, None))

    def test_metric_probe_engine_bind_and_flow(self):
        rpm = metric("rpm").probe()
        self.assertIsInstance(rpm, Metric)
        eng = engine("daq-1")
        self.assertIsInstance(eng, LabEngine)
        bound = rpm @ eng
        self.assertIs(bound.binding, eng)
        dest = sensor("cutoff")
        self.assertIs(bound.to(dest), dest)
        lights = Metric("wash")
        self.assertIs(rpm.send(lights), rpm)
        self.assertEqual(rpm.outs, (dest, lights))

    def test_factories_and_validation(self):
        self.assertEqual(Sensor("mic").name, "mic")
        self.assertEqual(metric("stress").name, "stress")
        self.assertEqual(LabEngine("front"), engine("front"))
        with self.assertRaises(TypeError):
            sensor("")
        with self.assertRaises(TypeError):
            metric(None)
        with self.assertRaises(TypeError):
            engine("")
        handle = sensor("x").probe()
        with self.assertRaises(TypeError):
            handle.mark("")
        with self.assertRaises(TypeError):
            handle.mark("ok", when=1.5)
        with self.assertRaises(TypeError):
            handle.to(None)

    def test_no_percent_on_lab_handles(self):
        # Lab rejects % sample-window sugar; use Window rate / clock bind instead.
        handle = sensor("temp_c").probe()
        with self.assertRaises(TypeError):
            handle % 50

    def test_protocol_mark_still_independent(self):
        # Protocol.mark remains timeline sugar; Sensor.mark is handle annotation.
        proto = Protocol("trial").mark("ready")
        self.assertEqual(proto.marks, ((Dur(0), "ready"),))
        temp = sensor("temp_c").probe().mark("baseline")
        self.assertEqual(temp.marks, (("baseline", None, None),))
        self.assertEqual(proto.marks, ((Dur(0), "ready"),))


class LabPublicErrorsTest(unittest.TestCase):
    """Public lab constructors, JSON helpers, and typed error messages."""

    def test_stimulus_window_engine_repr_errors(self):
        with self.assertRaisesRegex(TypeError, "stimulus duration cannot be negative"):
            Stimulus("x", Dur(0), Dur(-1))
        with self.assertRaisesRegex(TypeError, "stimulus onset cannot be negative"):
            Stimulus("x", Dur(-1), Dur(1))
        with self.assertRaisesRegex(TypeError, "window name must be a non-empty string"):
            Window("", Dur(0), Dur(1))
        with self.assertRaisesRegex(TypeError, "window start cannot be negative"):
            Window("adc", Dur(-1), Dur(1))
        eng = LabEngine("front")
        self.assertEqual(repr(eng), "LabEngine('front')")
        self.assertEqual({eng, LabEngine("front")}, {eng})
        handle = sensor("mic").probe()
        handle.to(metric("out"))
        handle.clear()
        self.assertEqual(handle.outs, ())
        self.assertEqual(handle.marks, ())
        self.assertIn("Sensor('mic'", repr(handle))
        self.assertEqual(Stimulus("a", Dur(0), Dur(1)), Stimulus("a", Dur(0), Dur(1)))
        self.assertEqual(Window("w", Dur(0), Dur(1)), Window("w", Dur(0), Dur(1)))

    def test_timeline_json_helpers_errors(self):
        with self.assertRaisesRegex(TypeError, "dumps_timeline expects a Timeline"):
            dumps_timeline("nope")
        with self.assertRaisesRegex(TypeError, "loads_timeline expects a JSON object or dict"):
            loads_timeline([])
        with self.assertRaisesRegex(TypeError, "timeline events must be a list"):
            loads_timeline({"events": {}})
        with self.assertRaisesRegex(TypeError, "timeline event must be an object"):
            loads_timeline({"events": [1]})
        proto = Protocol("p").mark("ready").wait(10 * ms)
        tl = proto.plan()
        self.assertEqual(len(tl), len(list(tl)))
        self.assertEqual(tl.times(), tuple(e.time for e in tl.events))
        self.assertIn("TimelineEvent", repr(tl.events[0]))
        roundtrip = loads_timeline(tl.to_json())
        self.assertEqual(roundtrip.as_dict(), tl.as_dict())

    def test_protocol_session_validation_messages(self):
        with self.assertRaisesRegex(TypeError, "protocol name must be a string"):
            Protocol(1)  # type: ignore[arg-type]
        proto = Protocol("p").wait(10 * ms)
        with self.assertRaisesRegex(TypeError, "session protocol must be a Protocol"):
            Session("nope")  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "session name must be a string"):
            Session(proto, name=1)  # type: ignore[arg-type]
        with self.assertRaisesRegex(TypeError, "cannot wait a negative duration"):
            Protocol("q").wait(Dur(-1))
        with self.assertRaisesRegex(TypeError, "mark name must be a non-empty string"):
            Protocol("q").mark("")
        with self.assertRaisesRegex(TypeError, "can only extend with a Protocol"):
            proto.extend("x")  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "repeat count must be a positive integer"):
            proto.times(0)

        clock = Clock()
        session = Session(proto, name="s")
        with self.assertRaisesRegex(TypeError, "isi_jitter must be a Dur"):
            session.run(clock, trials=1, isi_jitter="nope")
        with self.assertRaisesRegex(TypeError, "isi_jitter bounds cannot be negative"):
            session.run(clock, trials=1, isi_jitter=(Dur(-1), Dur(1)))

        tl = proto.plan()
        trial = TrialResult(0, Time(0), tl, tl.events, planned_index=0, isi=Dur(0))
        self.assertEqual(trial.to_jsonable(), trial.as_dict())
        self.assertIn("TrialResult", repr(trial))
        self.assertEqual(
            trial,
            TrialResult(0, Time(0), tl, tl.events, planned_index=0, isi=Dur(0)),
        )

        with self.assertRaisesRegex(ValueError, "trial index must be a non-negative integer"):
            TrialResult(-1, Time(0), tl, ())
        with self.assertRaisesRegex(ValueError, "planned_index must be a non-negative integer"):
            TrialResult(0, Time(0), tl, (), planned_index=-1)
        with self.assertRaisesRegex(TypeError, "trial isi cannot be negative"):
            TrialResult(0, Time(0), tl, (), isi=Dur(-1))

    def test_stub_driver_daq_line_errors(self):
        driver = StubDriver()
        with self.assertRaisesRegex(TypeError, "line name must be a non-empty string"):
            driver.set_line("", 1.0)
        with self.assertRaisesRegex(TypeError, "line name must be a non-empty string"):
            driver.get_line("")
        driver.clear()
        daq = StubDAQ()
        daq.clear()
        base = StimulusDriver()
        self.assertFalse(base.get_line("x"))
        self.assertIsNone(base.pulse("x"))
        self.assertEqual(base.active, ())
        self.assertIsNone(DAQDevice().inject(Time(0), {}))


if __name__ == "__main__":
    unittest.main()