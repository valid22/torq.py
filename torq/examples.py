"""Copy-paste examples matching docs/torq-examples.md.

Each ``run_*`` takes any clock with ``spork``, ``run``, and ``now`` (or uses
the current clock via ``with clock:``).
"""

from torq.ergo import now, p, shred, spork
from torq.types import Time, ms, second


def run_shared_patching(clock):
    """Shared operators: bind + fan-out + one-hop; timing still uses ``yield ~d``.

    Returns ``(kick.outs, drums.outs, wakes)`` so docs/tests can assert the
    patch graph and that junnu’s pulse advanced logical time.
    """
    from torq import Node

    kick = Node("kick")
    midi_note = Node("midi.note36")
    lab_mark = Node("lab.kick")
    drums = Node("drums")

    (kick @ clock).send(midi_note, lab_mark)
    (kick @ clock).to(drums)
    kick >> drums  # same as .to; records another out hop

    wakes = []

    def junnu_pulse():
        for _ in range(2):
            wakes.append(clock.now)
            yield ~(second / 4)

    with clock:
        spork(junnu_pulse)
    clock.run()
    return kick.outs, drums.outs, wakes


def run_metronome(clock):
    """Generator metronome: four hits, half a second apart."""
    hits = []

    def junnu_metro():
        for _ in range(4):
            hits.append(clock.now)
            yield 500 * ms

    clock.spork(junnu_metro())
    clock.run()
    return hits


def run_metronome_await(clock):
    """Async metronome: same timing with ``await (~d)`` (no @shred)."""
    hits = []

    async def junnu_metro():
        for _ in range(4):
            hits.append(now())
            await (~(500 * ms))

    with clock:
        spork(junnu_metro)
    clock.run()
    return hits


def run_two_shreds(clock):
    """Two shreds; creation order wins at the same wake."""
    log = []

    def voice(name):
        for _ in range(2):
            log.append((name, clock.now))
            yield second

    clock.spork(voice("junnu"))
    clock.spork(voice("Laddu"))
    clock.run()
    return log


def run_two_async_shreds(clock):
    """Two async shreds; same wake-order rule, ``await (~second)``."""
    log = []

    async def voice(name):
        for _ in range(2):
            log.append((name, now()))
            await (~second)

    with clock:
        spork(voice("junnu"))
        spork(voice("Laddu"))
    clock.run()
    return log


def run_plus_shred(clock):
    """Optional ``@shred`` so ``+metro(1, "a")`` (or ``+tick``) sporks on the current clock."""
    hits = []

    @shred
    def metro(period, name):
        hits.append((name, now()))
        yield ~(period * second)
        hits.append((name, now()))

    with clock:
        +metro(1, "a")  # same as spork(metro(1, "a")); bare +metro still works too
    clock.run()
    return hits


def run_pattern(clock):
    """``p["x-x-", step]`` — hit on x, rest on -."""
    hits = []

    def play():
        for hit, step in p["x-x-", 500 * ms]:
            if hit:
                hits.append(now())
            yield step

    with clock:
        spork(play)
    clock.run()
    return hits


def run_spork_from_anywhere(clock):
    """Module ``spork`` / ``now`` inside ``with clock:`` and from a child shred."""
    log = []

    def laddu():
        log.append(("Laddu", now()))
        yield ~(0 * second)

    def junnu():
        log.append(("junnu", now()))
        spork(laddu)
        yield ~second
        log.append(("junnu", now()))

    with clock:
        spork(junnu)
    clock.run()
    return log


def demo_wake_time():
    """``t ^ d`` is ``t + d``."""
    return Time(0) ^ (2 * second)


def run_cue_phrase(clock):
    """MIDI/DMX cue phrase stamped on logical time; returns ``cues.events()``."""
    from torq.cues import CueSchedule

    cues = CueSchedule(clock)

    def junnu_phrase():
        cues.program_change(0, 12)
        cues.pitch_bend(0, 8192)  # center
        cues.note_on(0, 60, 100)
        yield 250 * ms
        cues.pitch_bend(0, 9000)
        cues.aftertouch(0, 72)  # channel pressure while held
        cues.poly_aftertouch(0, 60, 88)  # junnu presses that single key
        cues.sysex(bytes([0x43, 0x12, 0x00]))  # tiny manufacturer dump
        yield 250 * ms
        cues.note_off(0, 60)
        cues.cc(0, 1, 64)
        yield 250 * ms
        cues.dmx(1, {1: 255, 2: 128})
        yield second

    clock.spork(junnu_phrase())
    clock.run()
    return cues.events()


def run_cue_midi_export(clock):
    """Stamp junnu’s MIDI phrase and return ``(events, MidiFile_or_None, skipped_dmx)``.

    When ``mido`` is missing, returns ``(events, None, None)`` so callers can
    still assert the offline list. DMX in the phrase is counted as skipped.
    """
    from torq.cues import CueSchedule, has_mido

    cues = CueSchedule(clock)

    def junnu_phrase():
        cues.program_change(0, 12)
        cues.pitch_bend(0, 8192)
        cues.note_on(0, 60, 100)
        yield 250 * ms
        cues.pitch_bend(0, 9000)
        cues.aftertouch(0, 72)  # junnu presses; SMF keeps this, skips DMX
        cues.poly_aftertouch(0, 60, 88)  # per-note lean on that key
        cues.sysex(bytes([0x43, 0x12, 0x00]))  # tiny manufacturer dump
        yield 250 * ms
        cues.note_off(0, 60)
        cues.cc(0, 1, 64)
        yield 250 * ms
        cues.dmx(1, {1: 255, 2: 128})  # Laddu’s lights — omitted from SMF
        yield second

    clock.spork(junnu_phrase())
    clock.run()
    events = cues.events()
    if not has_mido():
        return events, None, None
    mid, skipped = cues.to_midi(return_skipped=True)
    return events, mid, skipped


def run_sim_grid(sim):
    """Sim ``%`` grid: junnu steps; Laddu fires only every 4th tick.

    Returns the on-grid tick list so docs/tests can assert ``[4, 8, 12]``.
    """
    from torq import Node, tick

    impulse = Node("bot.impulse")
    throttled = impulse % tick(4)
    hits = []

    @sim.on_step
    def laddu():
        if throttled.due(sim):
            hits.append(sim.tick)
            throttled.fire(Node(f"sfx@{sim.tick}"), sim)

    sim.step(12)
    return hits


def run_sim_ticks(sim):
    """Fixed-timestep shred + ``on_step`` hook (expects a ``SimClock``)."""
    log = []

    def junnu():
        while True:
            log.append(("junnu", sim.now))
            yield sim.dt

    @sim.on_step
    def laddu_hook():
        log.append(("Laddu", now(), sim.tick))

    with sim:
        spork(junnu)
    sim.step(3)
    return log


def run_sim_frames(sim):
    """Accumulator frame loop: fixed updates + render alpha (expects a ``SimClock``)."""
    log = []

    @sim.on_update
    def junnu_physics():
        log.append(("update", sim.tick, now()))

    @sim.on_render
    def laddu_draw():
        log.append(("render", sim.alpha, sim.accumulator, sim.tick))

    # Half a tick: no update yet; Laddu draws with alpha 1/2.
    sim.frame(sim.dt / 2)
    # Another half: one update, alpha returns to 0.
    sim.frame(sim.dt / 2)
    # One and a half ticks: one update, leftover alpha 1/2.
    sim.frame(sim.dt + sim.dt / 2)
    return log


def run_lab_protocol(clock):
    """junnu opens a DAQ window; Laddu's meow is the timed stimulus inside it."""
    from torq.lab import Protocol, StubDAQ, StubDriver

    proto = (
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
        .inject({"mic": 0.75}, at=30 * ms, window="adc")
        .wait(100 * ms)
        .mark("done")
    )
    driver = StubDriver(lines=("ttl0",))
    daq = StubDAQ(sample_rate=1000)
    timeline, fired = proto.run(clock, driver=driver, daq=daq)
    return {
        "timeline": [(e.time, e.kind, e.name) for e in timeline.events],
        "fired": [(e.time, e.kind, e.name) for e in fired],
        "driver": list(driver.log),
        "ttl0": driver.get_line("ttl0"),
        "samples": len(daq.buffers["adc"][0]["samples"]),
        "marks": list(daq.records[0].marks),
        "mic_peak": daq.records[0].by_channel["mic"][30],
        "now": clock.now,
    }


def run_lab_session(clock):
    """junnu repeats the meow-trial three times; Laddu's TTL clears between trials."""
    from torq.lab import Protocol, Session, StubDAQ, StubDriver

    proto = (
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
    driver = StubDriver(lines=("ttl0",))
    daq = StubDAQ(sample_rate=1000)
    session = Session(proto, isi=50 * ms, name="junnu-block")
    session.run(clock, trials=3, driver=driver, daq=daq)
    return {
        "n_trials": len(session.trials),
        "origins": [t.origin for t in session.trials],
        "records": len(daq.records),
        "ttl0": driver.get_line("ttl0"),
        "as_dict": session.as_dict(),
        "to_json": session.to_json(sort_keys=True, separators=(",", ":")),
        "now": clock.now,
    }
