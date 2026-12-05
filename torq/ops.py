"""Shared domain operators for patching across audio, MIDI/DMX, sim, and lab.

Python-valid core vocabulary (one global meaning per form)::

    a >> b           stream / signal / event flow
    x @ c            bind ``x`` to clock or engine ``c``
    x.on(c)          same as ``x @ c``
    x.to(y)          explicit one-hop handoff
    x.send(y, z)     explicit fan-out to many targets

Existing timing idioms stay unchanged: ``with``, ``while``, ``yield ~d``,
``await (~d)``, unary ``+``. Domain extras already shipped: audio
``node * gain`` / ``AudioSink << source``; MIDI/DMX ``|`` lane tags; lab
``.probe`` / ``.mark`` on ``torq.lab.Sensor`` / ``Metric``. Remaining:
sim ``%`` grids in a later PR.
"""

from __future__ import annotations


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


class Flow:
    """Base for objects that participate in shared patching operators.

    Subclasses implement :meth:`to` (one-hop handoff / connect). ``>>``
    delegates to ``to``. ``@`` / :meth:`on` wrap the source in :class:`Bound`.
    :meth:`send` fans out via repeated ``to``.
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

    Keeps the source and its binding. Handoff / fan-out / ``>>`` delegate to
    the source so ``(node @ eng) >> sink`` and ``(node @ eng).send(a, b)``
    work. Unknown attributes proxy to the source for domain methods.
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

    def __getattr__(self, name):
        return getattr(self._source, name)

    def __repr__(self):
        return f"Bound({self._source!r} @ {self._binding!r})"


class Node(Flow):
    """Lightweight named patch node for shared / cross-domain wiring.

    Records outbound handoffs from :meth:`to` / ``>>`` / :meth:`send``.
    Domains may subclass or wrap this; audio :class:`~torq.audio.UGen` uses
    :class:`Flow` directly with engine-backed connections.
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
