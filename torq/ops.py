"""Shared domain operators for patching across audio, MIDI/DMX, sim, and lab.

Python-valid core vocabulary (one global meaning per form)::

    a >> b           stream / signal / event flow
    x @ c            bind ``x`` to clock or engine ``c``
    x.on(c)          same as ``x @ c``
    x.to(y)          explicit one-hop handoff
    x.send(y, z)     explicit fan-out to many targets

Sim-domain extra (type-disjoint; not lab windows)::

    event % tick(n)  /  event % sim.grid(n)   tick/step grid quantize

Existing timing idioms stay unchanged: ``with``, ``while``, ``yield ~d``,
``await (~d)``, unary ``+``. Domain extras already shipped: audio
``node * gain`` / ``AudioSink << source``; MIDI/DMX ``|`` lane tags; lab
``.probe`` / ``.mark`` on ``torq.lab.Sensor`` / ``Metric``; sim ``%`` grids
via ``tick(n)`` / ``SimClock.grid(n)``.
"""

from __future__ import annotations

from torq.types import Time


def is_bind_target(obj) -> bool:
    """True when ``obj`` may appear on the right of ``@`` / ``.on(...)``."""
    if obj is None:
        return False
    if getattr(obj, "__torq_bind_target__", False):
        return True
    if getattr(obj, "__torq_engine__", False):
        return True
    return False


def as_bind_target(obj):
    """Return ``obj`` if it is a clock/engine bind target, else ``TypeError``."""
    if not is_bind_target(obj):
        raise TypeError(
            f"cannot bind to {type(obj).__name__}; expected a clock or engine"
        )
    return obj


def is_tick_grid(obj) -> bool:
    """True when ``obj`` may appear on the right of sim ``%`` quantize."""
    return bool(getattr(obj, "__torq_tick_grid__", False))


def as_tick_grid(obj):
    """Return ``obj`` if it is a :class:`TickGrid`, else ``TypeError``."""
    if not is_tick_grid(obj):
        raise TypeError(
            f"cannot quantize onto {type(obj).__name__}; "
            f"expected tick(n) / TickGrid (sim grid only — not int/Dur/lab)"
        )
    return obj


def tick(n: int) -> "TickGrid":
    """Build a sim tick/step grid: ``event % tick(4)`` is every 4th tick.

    Positive ``int`` only (``bool`` rejected). Same object as
    ``SimClock.grid(n)``. Draft spelling ``sim.tick(n)`` maps here — the
    ``SimClock.tick`` *property* stays the completed-step counter.
    """
    return TickGrid(n)


class TickGrid:
    """Right-hand operand of sim ``%`` — every ``n`` fixed ``SimClock`` ticks.

    One global meaning for ``%``: grid/tick quantize. Not used for lab sample
    windows or plain ``int`` / ``Dur`` modulo in patching position.
    """

    __slots__ = ("_n",)
    __torq_tick_grid__ = True

    def __init__(self, n: int):
        if isinstance(n, bool) or not isinstance(n, int):
            raise TypeError("tick grid period must be a positive int")
        if n <= 0:
            raise ValueError("tick grid period must be positive")
        self._n = n

    @property
    def n(self) -> int:
        """Grid period in sim ticks (positive int)."""
        return self._n

    # Alias used in docs / junnu phrases.
    @property
    def period(self) -> int:
        return self._n

    def __eq__(self, other):
        if isinstance(other, TickGrid):
            return self._n == other._n
        return NotImplemented

    def __hash__(self):
        return hash((TickGrid, self._n))

    def __repr__(self):
        return f"tick({self._n})"


class Flow:
    """Base for objects that participate in shared patching operators.

    Subclasses implement :meth:`to` (one-hop handoff / connect). ``>>``
    delegates to ``to``. ``@`` / :meth:`on` wrap the source in :class:`Bound`.
    :meth:`send` fans out via repeated ``to``. Sim ``%`` quantizes onto a
    :class:`TickGrid` (``tick(n)`` / ``sim.grid(n)``).
    """

    __slots__ = ()

    def to(self, target):
        raise TypeError(f"{type(self).__name__} does not support .to()")

    def __rshift__(self, other):
        result = self.to(other)
        if result is NotImplemented:
            return NotImplemented
        return result

    def __matmul__(self, other):
        return self.on(other)

    def __mod__(self, other):
        """``self % tick(n)`` → :class:`Quantized` (sim grid only)."""
        if not is_tick_grid(other):
            return NotImplemented
        return Quantized(self, other)

    def on(self, clock_or_engine):
        """Bind to a clock or engine. Equivalent to ``self @ clock_or_engine``."""
        return Bound(self, as_bind_target(clock_or_engine))

    def send(self, *targets):
        """Explicit fan-out: hand off to each target, return ``self``."""
        if not targets:
            raise TypeError("send() requires at least one target")
        for target in targets:
            result = self.to(target)
            if result is NotImplemented:
                raise TypeError(
                    f"cannot send from {type(self).__name__} to "
                    f"{type(target).__name__}"
                )
        return self


class Bound(Flow):
    """Result of ``source @ clock_or_engine`` / ``source.on(...)``.

    Keeps the source and its binding. Handoff / fan-out / ``>>`` / ``%``
    delegate to the source so ``(node @ eng) >> sink``,
    ``(node @ sim) % tick(4)``, and ``(node @ eng).send(a, b)`` work.
    Unknown attributes proxy to the source for domain methods.
    """

    __slots__ = ("_source", "_binding")

    def __init__(self, source, binding):
        if not isinstance(source, Flow):
            raise TypeError("Bound source must be a Flow")
        object.__setattr__(self, "_source", source)
        object.__setattr__(self, "_binding", as_bind_target(binding))

    @property
    def source(self):
        return self._source

    @property
    def binding(self):
        return self._binding

    def on(self, clock_or_engine):
        return Bound(self._source, as_bind_target(clock_or_engine))

    def to(self, target):
        return self._source.to(target)

    def send(self, *targets):
        self._source.send(*targets)
        return self

    def __rshift__(self, other):
        return self._source.__rshift__(other)

    def __mul__(self, other):
        # Delegate so ``(ugen @ eng) * g`` still means AudioNode gain.
        return self._source * other

    def __mod__(self, other):
        # Delegate so ``(event @ sim) % tick(n)`` still means sim grid quantize.
        return self._source.__mod__(other)

    def __getattr__(self, name):
        return getattr(self._source, name)

    def __repr__(self):
        return f"Bound({self._source!r} @ {self._binding!r})"


class Quantized(Flow):
    """Result of ``source % tick(n)`` / ``source % sim.grid(n)``.

    Structural patching (``.to`` / ``>>`` / ``.send`` / ``@``) still delegates
    to the source. Use :meth:`due` to gate work to on-grid sim ticks, and
    :meth:`snap_tick` / :meth:`snap_time` to read the last aligned boundary.
    Parenthesize mixes with ``@``: ``(event @ sim) % tick(4)``.
    """

    __slots__ = ("_source", "_grid")

    def __init__(self, source, grid):
        if not isinstance(source, Flow):
            raise TypeError("Quantized source must be a Flow")
        object.__setattr__(self, "_source", source)
        object.__setattr__(self, "_grid", as_tick_grid(grid))

    @property
    def source(self):
        return self._source

    @property
    def grid(self) -> TickGrid:
        return self._grid

    @property
    def period(self) -> int:
        return self._grid.n

    def due(self, sim) -> bool:
        """True when ``sim.tick`` is a positive multiple of the grid period.

        ``tick == 0`` (before any ``step`` / drained ``frame``) is never due.
        ``sim`` must expose an integer ``.tick`` (typically :class:`SimClock`).
        """
        tick_count = getattr(sim, "tick", None)
        if isinstance(tick_count, bool) or not isinstance(tick_count, int):
            raise TypeError(
                f"cannot test grid due on {type(sim).__name__}; "
                f"expected a SimClock (integer .tick)"
            )
        n = self._grid.n
        return tick_count != 0 and tick_count % n == 0

    def snap_tick(self, sim) -> int:
        """Largest on-grid tick ``<= sim.tick`` (``0`` at the origin)."""
        tick_count = getattr(sim, "tick", None)
        if isinstance(tick_count, bool) or not isinstance(tick_count, int):
            raise TypeError(
                f"cannot snap grid on {type(sim).__name__}; "
                f"expected a SimClock (integer .tick)"
            )
        if tick_count < 0:
            raise ValueError("sim tick must be non-negative")
        n = self._grid.n
        return (tick_count // n) * n

    def snap_time(self, sim) -> Time:
        """Logical time of :meth:`snap_tick` assuming constant ``sim.dt`` from origin.

        With a constant ``dt``, ``SimClock`` keeps ``now == tick * dt`` under
        ``step``, so this is ``snap_tick(sim) * sim.dt`` as a :class:`Time`.
        """
        dt = getattr(sim, "dt", None)
        if dt is None:
            raise TypeError(
                f"cannot snap time on {type(sim).__name__}; "
                f"expected a SimClock with .dt"
            )
        return Time(0) + (dt * self.snap_tick(sim))

    def fire(self, target, sim):
        """Handoff to ``target`` only when :meth:`due`; return the target or ``None``."""
        if not self.due(sim):
            return None
        return self.to(target)

    def on(self, clock_or_engine):
        return Bound(self, as_bind_target(clock_or_engine))

    def to(self, target):
        return self._source.to(target)

    def send(self, *targets):
        self._source.send(*targets)
        return self

    def __rshift__(self, other):
        return self._source.__rshift__(other)

    def __mod__(self, other):
        # Re-quantize the underlying source onto a new grid.
        return self._source.__mod__(other)

    def __getattr__(self, name):
        return getattr(self._source, name)

    def __repr__(self):
        return f"({self._source!r} % {self._grid!r})"


class Node(Flow):
    """Lightweight named patch node for shared / cross-domain wiring.

    Records outbound handoffs from :meth:`to` / ``>>`` / :meth:`send``.
    Domains may subclass or wrap this; audio :class:`~torq.audio.UGen` uses
    :class:`Flow` directly with engine-backed connections. Sim ``%`` works
    the same as on any :class:`Flow`: ``node % tick(n)``.
    """

    __slots__ = ("name", "_outs")

    def __init__(self, name: str = ""):
        if not isinstance(name, str):
            raise TypeError("node name must be str")
        self.name = name
        self._outs = []

    @property
    def outs(self) -> tuple:
        """Targets reached by ``.to`` / ``>>`` / ``.send`` (insertion order)."""
        return tuple(self._outs)

    def to(self, target):
        if target is None:
            raise TypeError("cannot hand off to None")
        self._outs.append(target)
        return target

    def clear(self) -> None:
        self._outs.clear()

    def __repr__(self):
        if self.name:
            return f"Node({self.name!r})"
        return "Node()"
