"""Copy-paste examples matching docs/torque-examples.md.

Each ``run_*`` takes any clock with ``spork``, ``run``, and ``now`` (or uses
the current clock via ``with clock:``).
"""

from torque.ergo import now, p, shred, spork
from torque.types import Time, ms, second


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
    from torque.cues import CueSchedule

    cues = CueSchedule(clock)

    def junnu_phrase():
        cues.note_on(0, 60, 100)
        yield 250 * ms
        cues.note_off(0, 60)
        cues.cc(0, 1, 64)
        yield 250 * ms
        cues.dmx(1, {1: 255, 2: 128})
        yield second

    clock.spork(junnu_phrase())
    clock.run()
    return cues.events()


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
