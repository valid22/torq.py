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
    """Optional ``@shred`` so ``+tick`` sporks on the current clock."""
    hits = []

    @shred
    def tick():
        hits.append(now())
        yield ~second
        hits.append(now())

    with clock:
        +tick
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


def run_lab_protocol(clock):
    """junnu opens a DAQ window; Laddu's meow is the timed stimulus inside it."""
    from torque.lab import Protocol, StubDAQ, StubDriver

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
        .wait(100 * ms)
        .mark("done")
    )
    driver = StubDriver()
    daq = StubDAQ(sample_rate=1000)
    timeline, fired = proto.run(clock, driver=driver, daq=daq)
    return {
        "timeline": [(e.time, e.kind, e.name) for e in timeline.events],
        "fired": [(e.time, e.kind, e.name) for e in fired],
        "driver": list(driver.log),
        "samples": len(daq.buffers["adc"][0]["samples"]),
        "now": clock.now,
    }
