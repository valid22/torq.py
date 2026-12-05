"""MIDI/DMX cue schedule: deterministic offline list and live backends."""

import unittest
from unittest import mock

from torq import Clock, Time, ms, second
from torq.cues import (
    CompositeBackend,
    CueBackend,
    CueEvent,
    CueSchedule,
    DmxCue,
    MidiCue,
    MidoBackend,
    StubBackend,
    ch,
    dmx,
    has_mido,
    midi,
    note,
    u,
)


def _zero():
    return Time(0)


class CueScheduleTest(unittest.TestCase):
    def test_offline_phrase_is_deterministic(self):
        clock = Clock()
        cues = CueSchedule(clock)

        def junnu_phrase():
            cues.program_change(0, 12)
            cues.pitch_bend(0, 8192)
            cues.note_on(0, 60, 100)
            yield 250 * ms
            cues.pitch_bend(0, 9000)
            yield 250 * ms
            cues.note_off(0, 60)
            cues.cc(0, 1, 64)
            yield 250 * ms
            cues.dmx(1, {1: 255, 2: 128})
            yield second

        clock.spork(junnu_phrase())
        clock.run()

        events = cues.events()
        self.assertEqual(
            [e.as_tuple() for e in events],
            [
                (_zero().seconds, "program_change", 0, None, None, None, 12, None, None, None, 0),
                (_zero().seconds, "pitch_bend", 0, None, None, None, 8192, None, None, None, 1),
                (_zero().seconds, "note_on", 0, 60, 100, None, None, None, None, None, 2),
                ((_zero() + 250 * ms).seconds, "pitch_bend", 0, None, None, None, 9000, None, None, None, 3),
                ((_zero() + 500 * ms).seconds, "note_off", 0, 60, 0, None, None, None, None, None, 4),
                ((_zero() + 500 * ms).seconds, "cc", 0, None, None, 1, 64, None, None, None, 5),
                (
                    (_zero() + 750 * ms).seconds,
                    "dmx",
                    None,
                    None,
                    None,
                    None,
                    None,
                    1,
                    ((1, 255), (2, 128)),
                    None,
                    6,
                ),
            ],
        )
        self.assertEqual(clock.now, _zero() + 1750 * ms)

    def test_two_shreds_stamp_in_creation_order_at_same_wake(self):
        clock = Clock()
        cues = CueSchedule(clock)

        def junnu():
            cues.note_on(0, 60)
            yield second
            cues.note_off(0, 60)

        def laddu():
            cues.note_on(0, 64)
            yield second
            cues.note_off(0, 64)

        clock.spork(junnu())
        clock.spork(laddu())
        clock.run()

        kinds_notes = [(e.kind, e.note, e.time) for e in cues.events()]
        self.assertEqual(
            kinds_notes,
            [
                ("note_on", 60, _zero()),
                ("note_on", 64, _zero()),
                ("note_off", 60, _zero() + second),
                ("note_off", 64, _zero() + second),
            ],
        )

    def test_stub_backend_receives_live_dispatch(self):
        clock = Clock()
        stub = StubBackend()
        cues = CueSchedule(clock, backend=stub)

        def play():
            cues.program_change(1, 40)
            cues.pitch_bend(1, 8192)
            cues.note_on(1, 72, 90)
            yield 100 * ms
            cues.cc(1, 7, 100)
            cues.pitch_bend(1, 10000)
            cues.aftertouch(1, 88)
            cues.dmx(0, [(3, 10), (1, 20)])
            yield 100 * ms
            cues.note_off(1, 72)

        clock.spork(play())
        clock.run()

        self.assertEqual(
            stub.sent,
            [
                ("program_change", 1, 40),
                ("pitch_bend", 1, 8192),
                ("note_on", 1, 72, 90),
                ("cc", 1, 7, 100),
                ("pitch_bend", 1, 10000),
                ("aftertouch", 1, 88),
                ("dmx", 0, ((1, 20), (3, 10))),
                ("note_off", 1, 72, 0),
            ],
        )
        self.assertEqual(stub.last_program(1), 40)
        self.assertEqual(stub.last_bend(1), 10000)
        self.assertEqual(stub.last_aftertouch(1), 88)
        self.assertIsNone(stub.last_program(0))
        self.assertIsNone(stub.last_aftertouch(0))
        self.assertEqual(len(cues), 8)

    def test_aftertouch_and_channel_pressure_alias(self):
        clock = Clock()
        stub = StubBackend()
        cues = CueSchedule(clock, backend=stub)

        def junnu_presses():
            cues.note_on(0, 60, 100)
            yield 100 * ms
            cues.aftertouch(0, 40)
            yield 100 * ms
            # Laddu leans harder — alias stamps the same kind.
            cues.channel_pressure(0, 96)
            yield 100 * ms
            cues.note_off(0, 60)

        clock.spork(junnu_presses())
        clock.run()

        events = cues.events()
        self.assertEqual(
            [(e.kind, e.channel, e.value, e.time) for e in events],
            [
                ("note_on", 0, None, _zero()),
                ("aftertouch", 0, 40, _zero() + 100 * ms),
                ("aftertouch", 0, 96, _zero() + 200 * ms),
                ("note_off", 0, None, _zero() + 300 * ms),
            ],
        )
        # note_on/off put velocity in velocity, not value
        self.assertEqual(events[0].velocity, 100)
        self.assertEqual(events[3].velocity, 0)
        self.assertEqual(stub.last_aftertouch(0), 96)
        self.assertEqual(
            stub.sent,
            [
                ("note_on", 0, 60, 100),
                ("aftertouch", 0, 40),
                ("aftertouch", 0, 96),
                ("note_off", 0, 60, 0),
            ],
        )

    def test_poly_aftertouch_and_alias(self):
        clock = Clock()
        stub = StubBackend()
        cues = CueSchedule(clock, backend=stub)

        def junnu_presses_one_key():
            cues.note_on(0, 60, 100)
            cues.note_on(0, 64, 90)
            yield 100 * ms
            # junnu presses a single key after note_on
            cues.poly_aftertouch(0, 60, 50)
            yield 100 * ms
            cues.polyphonic_aftertouch(0, 60, 110)  # alias, same kind
            cues.poly_aftertouch(0, 64, 40)  # other key stays independent
            yield 100 * ms
            cues.note_off(0, 60)
            cues.note_off(0, 64)

        clock.spork(junnu_presses_one_key())
        clock.run()

        events = cues.events()
        self.assertEqual(
            [(e.kind, e.channel, e.note, e.value, e.time) for e in events],
            [
                ("note_on", 0, 60, None, _zero()),
                ("note_on", 0, 64, None, _zero()),
                ("poly_aftertouch", 0, 60, 50, _zero() + 100 * ms),
                ("poly_aftertouch", 0, 60, 110, _zero() + 200 * ms),
                ("poly_aftertouch", 0, 64, 40, _zero() + 200 * ms),
                ("note_off", 0, 60, None, _zero() + 300 * ms),
                ("note_off", 0, 64, None, _zero() + 300 * ms),
            ],
        )
        self.assertEqual(stub.last_poly_aftertouch(0, 60), 110)
        self.assertEqual(stub.last_poly_aftertouch(0, 64), 40)
        self.assertIsNone(stub.last_poly_aftertouch(0, 67))
        self.assertEqual(
            stub.sent,
            [
                ("note_on", 0, 60, 100),
                ("note_on", 0, 64, 90),
                ("poly_aftertouch", 0, 60, 50),
                ("poly_aftertouch", 0, 60, 110),
                ("poly_aftertouch", 0, 64, 40),
                ("note_off", 0, 60, 0),
                ("note_off", 0, 64, 0),
            ],
        )

    def test_sysex_bytes_and_stub(self):
        clock = Clock()
        stub = StubBackend()
        cues = CueSchedule(clock, backend=stub)
        dump = bytes([0x43, 0x12, 0x00])

        def junnu_dumps_after_note():
            cues.note_on(0, 60, 100)
            yield 100 * ms
            # after a note, junnu dumps a tiny manufacturer block; Laddu’s stub sees it
            cues.sysex(dump)
            yield 100 * ms
            cues.sysex([0x43, 0x12, 0x01])  # sequence-of-ints form
            yield 100 * ms
            cues.note_off(0, 60)

        clock.spork(junnu_dumps_after_note())
        clock.run()

        events = cues.events()
        self.assertEqual(
            [(e.kind, e.data, e.time) for e in events],
            [
                ("note_on", None, _zero()),
                ("sysex", dump, _zero() + 100 * ms),
                ("sysex", bytes([0x43, 0x12, 0x01]), _zero() + 200 * ms),
                ("note_off", None, _zero() + 300 * ms),
            ],
        )
        self.assertEqual(stub.last_sysex(), bytes([0x43, 0x12, 0x01]))
        self.assertEqual(
            stub.sent,
            [
                ("note_on", 0, 60, 100),
                ("sysex", dump),
                ("sysex", bytes([0x43, 0x12, 0x01])),
                ("note_off", 0, 60, 0),
            ],
        )
        stub.clear()
        self.assertIsNone(stub.last_sysex())

    def test_sysex_rejects_empty_and_bad_bytes(self):
        clock = Clock()
        cues = CueSchedule(clock)
        with self.assertRaises(ValueError):
            cues.sysex(b"")
        with self.assertRaises(ValueError):
            cues.sysex([])
        with self.assertRaises(ValueError):
            cues.sysex([0x43, 256])
        with self.assertRaises(ValueError):
            cues.sysex([-1])
        with self.assertRaises(TypeError):
            cues.sysex("not-bytes")  # type: ignore[arg-type]
        with self.assertRaises(TypeError):
            cues.sysex(None)  # type: ignore[arg-type]

    def test_uses_current_clock_when_unbound(self):
        clock = Clock()
        cues = CueSchedule()

        def tap():
            cues.note_on(0, 48)
            yield 50 * ms
            cues.note_off(0, 48)

        with clock:
            clock.spork(tap())
            clock.run()

        self.assertEqual(cues.events()[0].time, _zero())
        self.assertEqual(cues.events()[1].time, _zero() + 50 * ms)

    def test_dmx_rejects_bad_channel_and_duplicate(self):
        clock = Clock()
        cues = CueSchedule(clock)
        with self.assertRaises(ValueError):
            cues.dmx(0, {0: 1})
        with self.assertRaises(ValueError):
            cues.dmx(0, {1: 256})
        with self.assertRaises(ValueError):
            cues.dmx(0, [(1, 1), (1, 2)])

    def test_midi_range_checks(self):
        clock = Clock()
        cues = CueSchedule(clock)
        with self.assertRaises(ValueError):
            cues.note_on(16, 60)
        with self.assertRaises(ValueError):
            cues.note_on(0, 128)
        with self.assertRaises(ValueError):
            cues.cc(0, 1, 200)
        with self.assertRaises(ValueError):
            cues.program_change(0, 128)
        with self.assertRaises(ValueError):
            cues.program_change(16, 0)
        with self.assertRaises(ValueError):
            cues.pitch_bend(0, 16384)
        with self.assertRaises(ValueError):
            cues.pitch_bend(0, -1)
        with self.assertRaises(ValueError):
            cues.aftertouch(0, 128)
        with self.assertRaises(ValueError):
            cues.aftertouch(16, 0)
        with self.assertRaises(ValueError):
            cues.channel_pressure(0, -1)
        with self.assertRaises(ValueError):
            cues.poly_aftertouch(0, 60, 128)
        with self.assertRaises(ValueError):
            cues.poly_aftertouch(0, 128, 0)
        with self.assertRaises(ValueError):
            cues.poly_aftertouch(16, 60, 0)
        with self.assertRaises(ValueError):
            cues.polyphonic_aftertouch(0, 60, -1)
        with self.assertRaises(TypeError):
            cues.note_off("ch", 60)

    def test_clear_resets_list_and_index(self):
        clock = Clock()
        cues = CueSchedule(clock)
        cues.note_on(0, 60)
        cues.clear()
        self.assertEqual(cues.events(), [])
        again = cues.note_on(0, 61)
        self.assertEqual(again.index, 0)

    def test_noop_backend_default(self):
        clock = Clock()
        cues = CueSchedule(clock)
        self.assertIsInstance(cues.backend, CueBackend)
        cues.note_on(0, 60)
        self.assertEqual(len(cues.events()), 1)

    def test_async_shred_stamps_cues(self):
        clock = Clock()
        cues = CueSchedule(clock)

        async def laddu_blink():
            cues.dmx(2, {5: 255})
            await (~(200 * ms))
            cues.dmx(2, {5: 0})

        with clock:
            from torq import spork

            spork(laddu_blink)
        clock.run()
        self.assertEqual(
            [(e.kind, e.channels, e.time) for e in cues.events()],
            [
                ("dmx", ((5, 255),), _zero()),
                ("dmx", ((5, 0),), _zero() + 200 * ms),
            ],
        )

    def test_has_mido_and_mido_backend_import_guard(self):
        self.assertIsInstance(has_mido(), bool)
        if has_mido():
            return
        with self.assertRaises(ImportError):
            MidoBackend()

    def test_mido_backend_sends_when_available(self):
        if not has_mido():
            self.skipTest("mido not installed")
        import mido

        port = mock.Mock()
        backend = MidoBackend(port=port, record=True)
        backend.note_on(0, 60, 100)
        backend.note_off(0, 60, 0)
        backend.cc(0, 11, 40)
        backend.program_change(0, 5)
        backend.pitch_bend(0, 8192)
        backend.pitch_bend(0, 0)
        backend.pitch_bend(0, 16383)
        backend.aftertouch(0, 77)
        backend.poly_aftertouch(0, 60, 55)
        backend.sysex(bytes([0x43, 0x12, 0x00]))
        backend.dmx(0, ((1, 10),))
        self.assertEqual(len(port.send.call_args_list), 10)
        msgs = [call.args[0] for call in port.send.call_args_list]
        self.assertEqual(msgs[0].type, "note_on")
        self.assertEqual(msgs[1].type, "note_off")
        self.assertEqual(msgs[2].type, "control_change")
        self.assertEqual(msgs[3].type, "program_change")
        self.assertEqual(msgs[3].program, 5)
        self.assertEqual(msgs[4].type, "pitchwheel")
        self.assertEqual(msgs[4].pitch, 0)  # center 8192 → mido 0
        self.assertEqual(msgs[5].pitch, -8192)
        self.assertEqual(msgs[6].pitch, 8191)
        self.assertEqual(msgs[7].type, "aftertouch")
        self.assertEqual(msgs[7].value, 77)
        self.assertEqual(msgs[8].type, "polytouch")
        self.assertEqual(msgs[8].note, 60)
        self.assertEqual(msgs[8].value, 55)
        self.assertEqual(msgs[9].type, "sysex")
        self.assertEqual(list(msgs[9].data), [0x43, 0x12, 0x00])
        self.assertIsInstance(msgs[0], mido.Message)
        self.assertEqual(len(backend.sent), 10)

    def test_stub_dmx_frame_merges_partial_updates(self):
        stub = StubBackend()
        stub.dmx(1, ((1, 255), (3, 10)))
        stub.dmx(1, ((3, 40), (5, 7)))
        frame = stub.frame(1)
        self.assertEqual(len(frame), 512)
        self.assertEqual(frame[0], 255)  # channel 1 kept
        self.assertEqual(frame[2], 40)  # channel 3 overwritten
        self.assertEqual(frame[4], 7)  # channel 5 set
        self.assertEqual(stub.level(1, 1), 255)
        self.assertEqual(stub.level(1, 2), 0)
        self.assertEqual(stub.universes(), (1,))
        stub.blackout(1)
        self.assertEqual(stub.frame(1), bytes(512))
        self.assertEqual(stub.sent[-1], ("blackout", 1))

    def test_stub_tracks_active_notes_and_all_notes_off(self):
        stub = StubBackend()
        stub.note_on(0, 60, 100)
        stub.note_on(0, 64, 80)
        stub.note_on(1, 72, 90)
        self.assertEqual(stub.active_notes(), frozenset({(0, 60), (0, 64), (1, 72)}))
        stub.note_off(0, 60)
        self.assertEqual(stub.active_notes(), frozenset({(0, 64), (1, 72)}))
        stub.note_on(0, 64, 0)  # velocity 0 clears
        self.assertEqual(stub.active_notes(), frozenset({(1, 72)}))
        stub.cc(1, 123, 0)
        self.assertEqual(stub.active_notes(), frozenset())

    def test_composite_backend_fans_out(self):
        a = StubBackend()
        b = StubBackend()
        composite = CompositeBackend(a, b)
        cues = CueSchedule(Clock(), backend=composite)
        cues.note_on(0, 60, 100)
        cues.program_change(0, 3)
        cues.pitch_bend(0, 7000)
        cues.aftertouch(0, 55)
        cues.poly_aftertouch(0, 60, 44)
        cues.sysex(bytes([0x43, 0x12, 0x00]))
        cues.dmx(0, {1: 128})
        self.assertEqual(a.sent, b.sent)
        self.assertEqual(a.sent[0], ("note_on", 0, 60, 100))
        self.assertEqual(a.last_program(0), 3)
        self.assertEqual(b.last_bend(0), 7000)
        self.assertEqual(a.last_aftertouch(0), 55)
        self.assertEqual(b.last_aftertouch(0), 55)
        self.assertEqual(a.last_poly_aftertouch(0, 60), 44)
        self.assertEqual(b.last_poly_aftertouch(0, 60), 44)
        self.assertEqual(a.last_sysex(), bytes([0x43, 0x12, 0x00]))
        self.assertEqual(b.last_sysex(), bytes([0x43, 0x12, 0x00]))
        self.assertEqual(a.level(0, 1), 128)
        self.assertEqual(b.level(0, 1), 128)
        with self.assertRaises(ValueError):
            CompositeBackend()
        with self.assertRaises(TypeError):
            CompositeBackend(object())  # type: ignore[arg-type]

    def test_mido_backend_context_panic_and_list_outputs(self):
        if not has_mido():
            self.skipTest("mido not installed")
        port = mock.Mock()
        with MidoBackend(port=port, record=True) as backend:
            backend.note_on(2, 61, 90)
            self.assertEqual(backend.active_notes(), frozenset({(2, 61)}))
            backend.panic()
            self.assertEqual(backend.active_notes(), frozenset())
            # 1 note_on + 16× CC123 + 1 note_off for the tracked note
            self.assertEqual(len(backend.sent), 1 + 16 + 1)
            self.assertEqual(backend.sent[-1].type, "note_off")
        names = MidoBackend.list_outputs()
        self.assertIsInstance(names, list)
        with self.assertRaises(ValueError):
            MidoBackend(port=port, port_name="x")
        with self.assertRaises(ValueError):
            MidoBackend(port=port, virtual=True)

    def test_mido_backend_open_failure_is_oserror(self):
        if not has_mido():
            self.skipTest("mido not installed")
        with mock.patch("mido.open_output", side_effect=RuntimeError("no ports")):
            with self.assertRaises(OSError):
                MidoBackend()

    def test_cue_event_equality(self):
        a = CueEvent(_zero(), "note_on", channel=0, note=60, velocity=1, index=0)
        b = CueEvent(_zero(), "note_on", channel=0, note=60, velocity=1, index=0)
        c = CueEvent(_zero(), "note_off", channel=0, note=60, velocity=0, index=1)
        self.assertEqual(a, b)
        self.assertNotEqual(a, c)

    def test_to_midi_requires_mido(self):
        cues = CueSchedule(Clock())
        cues.note_on(0, 60)
        # Always exercise the guard (even when mido is installed in the env).
        with mock.patch(
            "torq.cues._require_mido",
            side_effect=ImportError(
                "mido is not installed. Install the optional dependency:\n"
                "  pip install mido\n"
            ),
        ):
            with self.assertRaises(ImportError) as ctx:
                cues.to_midi()
        self.assertIn("mido is not installed", str(ctx.exception))
        if not has_mido():
            with self.assertRaises(ImportError) as ctx2:
                cues.save_midi("/tmp/torq-should-not-write.mid")
            self.assertIn("mido is not installed", str(ctx2.exception))

    def test_to_midi_export_round_trip_kinds_and_ticks(self):
        if not has_mido():
            self.skipTest("mido not installed")
        import io

        import mido

        clock = Clock()
        cues = CueSchedule(clock)

        def junnu_exports():
            cues.program_change(0, 12)
            cues.pitch_bend(0, 8192)
            cues.note_on(0, 60, 100)
            yield 250 * ms
            cues.pitch_bend(0, 9000)
            cues.aftertouch(0, 72)  # junnu presses while the note holds
            cues.poly_aftertouch(0, 60, 88)  # then leans on that one key
            cues.sysex(bytes([0x43, 0x12, 0x00]))  # tiny manufacturer dump
            yield 250 * ms
            cues.note_off(0, 60)
            cues.cc(0, 1, 64)
            yield 250 * ms
            cues.dmx(1, {1: 255, 2: 128})  # omitted from SMF
            yield second

        clock.spork(junnu_exports())
        clock.run()

        ticks_per_beat = 480
        tempo = 500_000
        mid, skipped = cues.to_midi(
            ticks_per_beat=ticks_per_beat,
            tempo=tempo,
            type=0,
            return_skipped=True,
        )
        self.assertEqual(skipped, 1)
        self.assertEqual(mid.type, 0)
        self.assertEqual(mid.ticks_per_beat, ticks_per_beat)

        # Collect channel messages with absolute ticks (skip meta).
        abs_tick = 0
        got = []
        for msg in mid.tracks[0]:
            abs_tick += msg.time
            if msg.is_meta:
                if msg.type == "set_tempo":
                    self.assertEqual(msg.tempo, tempo)
                continue
            got.append((abs_tick, msg))

        def sec_to_ticks(seconds):
            # Same policy as CueSchedule.to_midi.
            return int(round(seconds * ticks_per_beat * 1_000_000 / tempo))

        expected = [
            (sec_to_ticks(_zero().seconds), "program_change", {"program": 12}),
            (sec_to_ticks(_zero().seconds), "pitchwheel", {"pitch": 0}),
            (sec_to_ticks(_zero().seconds), "note_on", {"note": 60, "velocity": 100}),
            (
                sec_to_ticks((_zero() + 250 * ms).seconds),
                "pitchwheel",
                {"pitch": 9000 - 8192},
            ),
            (
                sec_to_ticks((_zero() + 250 * ms).seconds),
                "aftertouch",
                {"value": 72},
            ),
            (
                sec_to_ticks((_zero() + 250 * ms).seconds),
                "polytouch",
                {"note": 60, "value": 88},
            ),
            (
                sec_to_ticks((_zero() + 250 * ms).seconds),
                "sysex",
                {"data": (0x43, 0x12, 0x00)},
            ),
            (
                sec_to_ticks((_zero() + 500 * ms).seconds),
                "note_off",
                {"note": 60, "velocity": 0},
            ),
            (
                sec_to_ticks((_zero() + 500 * ms).seconds),
                "control_change",
                {"control": 1, "value": 64},
            ),
        ]
        self.assertEqual(len(got), len(expected))
        for (tick, msg), (exp_tick, exp_type, fields) in zip(got, expected):
            self.assertEqual(tick, exp_tick)
            self.assertEqual(msg.type, exp_type)
            for key, val in fields.items():
                self.assertEqual(getattr(msg, key), val)

        # Deterministic bytes across two builds; save_midi skips the same DMX.
        buf_a = io.BytesIO()
        mid.save(file=buf_a)
        mid_b, skipped_b = cues.to_midi(return_skipped=True)
        self.assertEqual(skipped_b, 1)
        buf_b = io.BytesIO()
        mid_b.save(file=buf_b)
        self.assertEqual(buf_a.getvalue(), buf_b.getvalue())

        # Round-trip reload preserves kinds/order/times within tick quantization.
        buf_a.seek(0)
        reloaded = mido.MidiFile(file=buf_a)
        abs_tick = 0
        reloaded_msgs = []
        for msg in reloaded.tracks[0]:
            abs_tick += msg.time
            if not msg.is_meta:
                reloaded_msgs.append((abs_tick, msg.type))
        self.assertEqual(
            reloaded_msgs,
            [(t, typ) for t, typ, _ in expected],
        )
        # Sysex payload round-trips without F0/F7 framing in mido.data.
        sysex_msg = next(m for _, m in got if m.type == "sysex")
        self.assertEqual(tuple(sysex_msg.data), (0x43, 0x12, 0x00))
        self.assertEqual(sysex_msg.bytes()[0], 0xF0)
        self.assertEqual(sysex_msg.bytes()[-1], 0xF7)

    def test_save_midi_skips_dmx_only_and_type1(self):
        if not has_mido():
            self.skipTest("mido not installed")
        import os
        import tempfile

        clock = Clock()
        cues = CueSchedule(clock)

        def laddu_lights_only():
            cues.dmx(0, {1: 10})
            yield 100 * ms
            cues.dmx(0, {1: 0})

        clock.spork(laddu_lights_only())
        clock.run()

        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "dmx-only.mid")
            with self.assertWarns(UserWarning):
                skipped = cues.save_midi(path, type=1, warn_skipped=True)
            self.assertEqual(skipped, 2)
            self.assertTrue(os.path.isfile(path))
            import mido

            mid = mido.MidiFile(path)
            self.assertEqual(mid.type, 1)
            channel = [
                msg
                for track in mid.tracks
                for msg in track
                if not msg.is_meta
            ]
            self.assertEqual(channel, [])

        # Mixed schedule: MIDI kept, DMX count returned, no crash.
        clock2 = Clock()
        mixed = CueSchedule(clock2)
        mixed.note_on(0, 48, 80)
        mixed.dmx(2, {5: 255})
        mixed.note_off(0, 48)
        mid, skipped = mixed.to_midi(return_skipped=True)
        self.assertEqual(skipped, 1)
        kinds = [m.type for m in mid.tracks[0] if not m.is_meta]
        self.assertEqual(kinds, ["note_on", "note_off"])


class LaneTagTest(unittest.TestCase):
    """MIDI/DMX ``|`` lane tags — channel / universe only, not general handoff."""

    def test_midi_note_ch_then_rshift_stamps(self):
        clock = Clock()
        cues = CueSchedule(clock)
        stub = StubBackend()
        cues.backend = stub

        def junnu_phrase():
            # Draft spelling + module helpers
            (midi.note(48, velocity=96) | midi.ch(2)) >> cues
            (note(60) | ch(1)).to(cues)
            yield 100 * ms
            (midi.note_off(48) | ch(2)) >> cues

        clock.spork(junnu_phrase())
        clock.run()
        events = cues.events()
        self.assertEqual(
            [(e.kind, e.channel, e.note, e.velocity) for e in events],
            [
                ("note_on", 2, 48, 96),
                ("note_on", 1, 60, 100),
                ("note_off", 2, 48, 0),
            ],
        )
        self.assertEqual(stub.sent[0], ("note_on", 2, 48, 96))

    def test_midi_cc_program_bend_pressure_lanes(self):
        clock = Clock()
        cues = CueSchedule(clock)

        def laddu():
            (midi.cc(74, 64) | ch(3)) >> cues
            (midi.program_change(12) | ch(3)) >> cues
            (midi.pitch_bend(8192) | ch(3)) >> cues
            (midi.aftertouch(72) | ch(3)) >> cues
            (midi.poly_aftertouch(60, 88) | ch(3)) >> cues
            yield second

        clock.spork(laddu())
        clock.run()
        kinds = [e.kind for e in cues.events()]
        self.assertEqual(
            kinds,
            ["cc", "program_change", "pitch_bend", "aftertouch", "poly_aftertouch"],
        )
        self.assertTrue(all(e.channel == 3 for e in cues.events()))

    def test_dmx_universe_lane(self):
        clock = Clock()
        cues = CueSchedule(clock)
        stub = StubBackend()
        cues.backend = stub

        def junnu_wash():
            (dmx.cue({1: 255, 2: 128}) | dmx.u(1)) >> cues
            yield 50 * ms
            (dmx.cue({1: 0}) | u(1)) >> cues

        clock.spork(junnu_wash())
        clock.run()
        events = cues.events()
        self.assertEqual(events[0].kind, "dmx")
        self.assertEqual(events[0].universe, 1)
        self.assertEqual(events[0].channels, ((1, 255), (2, 128)))
        self.assertEqual(stub.level(1, 1), 0)  # after second stamp

    def test_retag_replaces_lane(self):
        tagged = note(60) | ch(1)
        self.assertEqual(tagged.channel, 1)
        again = tagged | ch(4)
        self.assertEqual(again.channel, 4)
        self.assertIsInstance(again, MidiCue)

        levels = dmx.cue({5: 200}) | u(0)
        self.assertEqual(levels.universe, 0)
        self.assertEqual((levels | u(9)).universe, 9)

    def test_rejects_wrong_lane_and_plain_int(self):
        with self.assertRaises(TypeError):
            note(60) | u(1)  # DMX lane on MIDI cue
        with self.assertRaises(TypeError):
            dmx.cue({1: 1}) | ch(0)  # MIDI lane on DMX cue
        with self.assertRaises(TypeError):
            60 | ch(1)  # plain int — not bitwise OR
        with self.assertRaises(TypeError):
            {1: 255} | u(1)

    def test_untagged_rshift_requires_lane(self):
        cues = CueSchedule(Clock())
        with self.assertRaises(TypeError):
            note(60) >> cues
        with self.assertRaises(TypeError):
            dmx.cue({1: 10}) >> cues

    def test_not_general_handoff_to_node(self):
        from torq import Node

        with self.assertRaises(TypeError):
            (note(60) | ch(1)).to(Node("out"))
        with self.assertRaises(TypeError):
            (dmx.cue({1: 1}) | u(0)) >> Node("engine")

    def test_lane_builders_are_flow(self):
        self.assertIsInstance(note(60), MidiCue)
        self.assertIsInstance(dmx.cue({1: 1}), DmxCue)
        self.assertIsInstance((note(60) | ch(0)) >> CueSchedule(Clock()), CueEvent)


class CuePublicErrorsTest(unittest.TestCase):
    def test_channel_universe_builders_and_range(self):
        with self.assertRaises(TypeError):
            ch(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            ch(-1)
        with self.assertRaises(ValueError):
            ch(16)
        with self.assertRaises(TypeError):
            u(True)  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            u(-1)
        self.assertEqual(ch(3).channel, 3)
        self.assertEqual(u(2).universe, 2)

    def test_midi_factory_range_messages(self):
        from torq.cues import cc, pitch_bend

        with self.assertRaisesRegex(TypeError, "midi note"):
            note(True)  # type: ignore[arg-type]
        with self.assertRaisesRegex(ValueError, "midi note"):
            note(128)
        with self.assertRaisesRegex(ValueError, "velocity"):
            note(60, velocity=128)
        with self.assertRaisesRegex(ValueError, "controller"):
            cc(128, 0)
        with self.assertRaisesRegex(ValueError, "pitch bend"):
            pitch_bend(20000)

    def test_schedule_backend_clear_repr(self):
        clock = Clock()
        cues = CueSchedule(clock)
        stub = StubBackend()
        cues.backend = stub
        cues.note_on(0, 60, 100)
        cues.clear()
        self.assertEqual(list(cues.events()), [])
        stub.note_on(0, 60, 100)
        stub.clear()
        self.assertEqual(stub.active_notes(), frozenset())


if __name__ == "__main__":
    unittest.main()
