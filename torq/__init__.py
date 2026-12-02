"""Strongly timed concurrent Python on a logical clock.

Low-level: ``Clock``, ``Time``, ``Dur``, ``yield`` a duration.
Async: ``async def`` + ``await (~d)`` on the same logical clock (not asyncio).
Ergonomics: ``with clock:``, ``spork`` / ``now``, ``~d``, ``t ^ d``, ``@every``,
``Pat`` / ``p["x-x-"]``, optional ``@shred`` for unary ``+``.
Lab: ``Protocol``, ``Stimulus``, ``Window`` for timed stimuli and DAQ windows
(see ``torq.lab``).
"""

from torq.clock import Clock, Shred, SimClock
from torq.context import current_clock
from torq.ergo import Pat, ShredCall, ShredFn, at, every, now, p, shred, spork, until, wait
from torq.lab import Protocol, Stimulus, StubDAQ, StubDriver, Timeline, TimelineEvent, Window
from torq.types import Dur, Time, Wait, minute, ms, samp, second

__all__ = [
    "Clock",
    "Dur",
    "Pat",
    "Protocol",
    "Shred",
    "ShredCall",
    "ShredFn",
    "SimClock",
    "Stimulus",
    "StubDAQ",
    "StubDriver",
    "Time",
    "Timeline",
    "TimelineEvent",
    "Wait",
    "Window",
    "at",
    "current_clock",
    "every",
    "minute",
    "ms",
    "now",
    "p",
    "samp",
    "second",
    "shred",
    "spork",
    "until",
    "wait",
]
