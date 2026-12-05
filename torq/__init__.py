"""Strongly timed concurrent Python on a logical clock.

Low-level: ``Clock``, ``Time``, ``Dur``, ``yield`` a duration.
Async: ``async def`` + ``await (~d)`` on the same logical clock (not asyncio).
Ergonomics: ``with clock:``, ``spork`` / ``now``, ``~d``, ``t ^ d``, ``@every``,
``Pat`` / ``p["x-x-"]``, optional ``@shred`` for unary ``+``.
Shared patching: ``>>``, ``@`` / ``.on``, ``.to``, ``.send`` (see ``torq.ops``).
Shared values/events: ``Shared`` / ``clock.shared()`` on the logical clock
(not a PySim capacity Store).
Sim sugar: ``event % tick(n)`` / ``event % sim.grid(n)`` grid quantize.
Lab: ``Protocol``, ``Session``, ``Stimulus``, ``Window`` for timed stimuli and
DAQ windows (see ``torq.lab``).
"""

from torq.clock import Clock, GroupJoin, Join, Shred, ShredGroup, SimClock, lerp
from torq.context import current_clock
from torq.ergo import Pat, ShredCall, ShredFn, at, every, now, p, shred, shreds, spork, until, wait
from torq.shared import Shared, SharedEvent, SharedValue, SharedWait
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
from torq.ops import (
    Bound,
    Flow,
    Node,
    Quantized,
    TickGrid,
    as_bind_target,
    as_tick_grid,
    is_bind_target,
    is_tick_grid,
    tick,
)
from torq.types import Dur, Time, Wait, minute, ms, samp, second

__all__ = [
    "Bound",
    "Clock",
    "DAQDevice",
    "Dur",
    "Flow",
    "GroupJoin",
    "Join",
    "LabEngine",
    "Metric",
    "Node",
    "Pat",
    "Protocol",
    "Quantized",
    "SampleRecord",
    "Sensor",
    "Session",
    "Shared",
    "SharedEvent",
    "SharedValue",
    "SharedWait",
    "Shred",
    "ShredCall",
    "ShredFn",
    "ShredGroup",
    "SimClock",
    "Stimulus",
    "StimulusDriver",
    "StubDAQ",
    "StubDriver",
    "TickGrid",
    "Time",
    "Timeline",
    "TimelineEvent",
    "TrialResult",
    "Wait",
    "Window",
    "as_bind_target",
    "as_tick_grid",
    "at",
    "current_clock",
    "dumps_session_csv",
    "dumps_timeline",
    "every",
    "is_bind_target",
    "is_tick_grid",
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
    "shreds",
    "spork",
    "tick",
    "until",
    "wait",
]
