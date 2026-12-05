"""Examples module matches the documented flows."""

import unittest
from fractions import Fraction

from torq import Clock, Dur, SimClock, Time, ms, second
from torq.examples import (
    demo_wake_time,
    run_cue_midi_export,
    run_cue_phrase,
    run_lab_protocol,
    run_lab_session,
    run_metronome,
    run_metronome_await,
    run_pattern,
    run_plus_shred,
    run_shared_patching,
    run_sim_frames,
    run_sim_grid,
    run_sim_ticks,
    run_spork_from_anywhere,
    run_two_async_shreds,
    run_two_shreds,
)


def _zero():
    return Time(0)


class ExamplesTest(unittest.TestCase):
    def test_shared_patching_example(self):
        from torq import Node

        kick_outs, drums_outs, wakes = run_shared_patching(Clock())
        self.assertEqual(len(kick_outs), 4)  # send×2 + to + >>
        self.assertEqual(kick_outs[0].name, "midi.note36")
        self.assertEqual(kick_outs[1].name, "lab.kick")
        self.assertEqual(kick_outs[2].name, "drums")
        self.assertEqual(kick_outs[3].name, "drums")
        self.assertEqual(drums_outs, ())
        self.assertEqual(wakes, [_zero(), _zero() + second / 4])
        # Nodes in outs are real Flow targets
        self.assertTrue(all(isinstance(n, Node) for n in kick_outs))

    def test_generator_and_async_metronome_match(self):
        g = run_metronome(Clock())
        a = run_metronome_await(Clock())
        self.assertEqual(g, a)
        self.assertEqual(len(g), 4)

    def test_two_shreds_gen_and_async(self):
        self.assertEqual(run_two_shreds(Clock()), run_two_async_shreds(Clock()))

    def test_plus_pattern_spork_wake(self):
        self.assertEqual(
            run_plus_shred(Clock()),
            [("a", _zero()), ("a", _zero() + second)],
        )
        self.assertEqual(
            run_pattern(Clock()),
            [_zero(), _zero() + second],
        )
        self.assertEqual(
            run_spork_from_anywhere(Clock()),
            [
                ("junnu", _zero()),
                ("Laddu", _zero()),
                ("junnu", _zero() + second),
            ],
        )
        self.assertEqual(demo_wake_time(), _zero() + 2 * second)

    def test_cue_phrase_example(self):
        events = run_cue_phrase(Clock())
        self.assertEqual(
            [(e.kind, e.time) for e in events],
            [
                ("program_change", _zero()),
                ("pitch_bend", _zero()),
                ("note_on", _zero()),
                ("pitch_bend", _zero() + 250 * ms),
                ("aftertouch", _zero() + 250 * ms),
                ("poly_aftertouch", _zero() + 250 * ms),
                ("sysex", _zero() + 250 * ms),
                ("note_off", _zero() + 500 * ms),
                ("cc", _zero() + 500 * ms),
                ("dmx", _zero() + 750 * ms),
            ],
        )
        self.assertEqual(events[6].data, bytes([0x43, 0x12, 0x00]))

    def test_cue_midi_export_example(self):
        from torq.cues import has_mido

        events, mid, skipped = run_cue_midi_export(Clock())
        self.assertEqual(len(events), 10)
        self.assertEqual(events[-1].kind, "dmx")
        self.assertEqual(events[4].kind, "aftertouch")
        self.assertEqual(events[4].value, 72)
        self.assertEqual(events[5].kind, "poly_aftertouch")
        self.assertEqual(events[5].note, 60)
        self.assertEqual(events[5].value, 88)
        self.assertEqual(events[6].kind, "sysex")
        self.assertEqual(events[6].data, bytes([0x43, 0x12, 0x00]))
        if not has_mido():
            self.assertIsNone(mid)
            self.assertIsNone(skipped)
            return
        self.assertEqual(skipped, 1)
        kinds = [m.type for m in mid.tracks[0] if not m.is_meta]
        self.assertEqual(
            kinds,
            [
                "program_change",
                "pitchwheel",
                "note_on",
                "pitchwheel",
                "aftertouch",
                "polytouch",
                "sysex",
                "note_off",
                "control_change",
            ],
        )

    def test_sim_ticks_example(self):
        dt = second / 60
        log = run_sim_ticks(SimClock(dt))
        self.assertEqual(
            log,
            [
                ("junnu", _zero()),
                ("junnu", _zero() + dt),
                ("Laddu", _zero() + dt, 1),
                ("junnu", _zero() + 2 * dt),
                ("Laddu", _zero() + 2 * dt, 2),
                ("junnu", _zero() + 3 * dt),
                ("Laddu", _zero() + 3 * dt, 3),
            ],
        )

    def test_sim_grid_example(self):
        self.assertEqual(run_sim_grid(SimClock(second / 60)), [4, 8, 12])

    def test_sim_frames_example(self):
        dt = second / 60
        log = run_sim_frames(SimClock(dt))
        half = dt / 2
        self.assertEqual(
            log,
            [
                ("render", Fraction(1, 2), half, 0),
                ("update", 1, _zero() + dt),
                ("render", Fraction(0), Dur(0), 1),
                ("update", 2, _zero() + 2 * dt),
                ("render", Fraction(1, 2), half, 2),
            ],
        )

    def test_lab_protocol_example(self):
        result = run_lab_protocol(Clock())
        self.assertEqual(result["timeline"], result["fired"])
        self.assertEqual(result["now"], _zero() + 100 * ms)
        self.assertEqual(result["samples"], 100)
        self.assertFalse(result["ttl0"])
        self.assertEqual(result["mic_peak"], 0.75)
        self.assertEqual(
            result["marks"],
            [("ready", _zero()), ("done", _zero() + 100 * ms)],
        )
        self.assertEqual(
            result["timeline"][2],
            (_zero() + 25 * ms, "stimulus_on", "meow"),
        )
        self.assertEqual(
            result["timeline"][3],
            (_zero() + 30 * ms, "inject", "adc"),
        )

    def test_lab_session_example(self):
        result = run_lab_session(Clock())
        self.assertEqual(result["n_trials"], 3)
        self.assertEqual(result["records"], 3)
        self.assertFalse(result["ttl0"])
        self.assertEqual(
            result["origins"],
            [_zero(), _zero() + 150 * ms, _zero() + 300 * ms],
        )
        self.assertEqual(result["now"], _zero() + 400 * ms)
        self.assertEqual(len(result["as_dict"]["trials"]), 3)
        import json

        self.assertEqual(json.loads(result["to_json"])["name"], "junnu-block")
        self.assertEqual(
            result["to_json"],
            run_lab_session(Clock())["to_json"],
        )
