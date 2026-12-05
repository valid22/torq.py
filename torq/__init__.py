"""Strongly timed concurrent Python on a logical clock.

Low-level: ``Clock``, ``Time``, ``Dur``, ``yield`` a duration.
Async: ``async def`` + ``await (~d)`` on the same logical clock (not asyncio).
Ergonomics: ``with clock:``, ``spork`` / ``now``, ``~d``, ``t ^ d``, ``@every``,
``Pat`` / ``p["x-x-"]``, optional ``@shred`` for unary ``+``.
Shared patching: ``>>``, ``@`` / ``.on``, ``.to``, ``.send`` (see ``torq.ops``).
Lab: ``Protocol``, ``Session``, ``Stimulus``, ``Window`` for timed stimuli and
DAQ windows (see ``torq.lab``).
"""

from torq.clock import Clock, Shred, SimClock, lerp
from torq.context import current_clock
from torq.ergo import Pat, ShredCall, ShredFn, at, every, now, p, shred, spork, until, wait
from torq.lab import (
    DAQDevice,
    LabEngine,
    Metric,
    Protocol,
    SampleRecord,
    Sensor,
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
    loads_timeline,
    metric,
    sensor,
)
from torq.ops import Bound, Flow, Node, as_bind_target, is_bind_target
from torq.types import Dur, Time, Wait, minute, ms, samp, second

__all__ = [
    "Bound",
    "Clock",
    "DAQDevice",
    "Dur",
    "Flow",
    "LabEngine",
    "Metric",
    "Node",
    "Pat",
    "Protocol",
    "SampleRecord",
    "Sensor",
    "Session",
    "Shred",
    "ShredCall",
    "ShredFn",
    "SimClock",
    "Stimulus",
    "StimulusDriver",
    "StubDAQ",
    "StubDriver",
    "Time",
    "Timeline",
    "TimelineEvent",
    "TrialResult",
    "Wait",
    "Window",
    "as_bind_target",
    "at",
    "current_clock",
    "dumps_session_csv",
    "dumps_timeline",
    "every",
    "is_bind_target",
    "lerp",
    "loads_timeline",
    "metric",
    "minute",
    "ms",
    "now",
    "p",
    "samp",
    "second",
    "sensor",
    "shred",
    "spork",
    "until",
    "wait",
]
