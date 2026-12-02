"""Strongly timed concurrent Python on a logical clock.

Low-level: ``Clock``, ``Time``, ``Dur``, ``yield`` a duration.
Async: ``async def`` + ``await (~d)`` on the same logical clock (not asyncio).
Ergonomics: ``with clock:``, ``spork`` / ``now``, ``~d``, ``t ^ d``, ``@every``,
``Pat`` / ``p["x-x-"]``, optional ``@shred`` for unary ``+``.
"""

from torque.clock import Clock, Shred, SimClock
from torque.context import current_clock
from torque.ergo import Pat, ShredCall, ShredFn, at, every, now, p, shred, spork, until, wait
from torque.types import Dur, Time, Wait, minute, ms, samp, second

__all__ = [
    "Clock",
    "Dur",
    "Pat",
    "Shred",
    "ShredCall",
    "ShredFn",
    "SimClock",
    "Time",
    "Wait",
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
