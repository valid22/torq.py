"""Ergonomics on top of Clock / Time / Dur.

Honest Python limits:
- ``yield`` / ``await`` are syntax in the caller. ``~d`` cannot suspend alone.
  Generators: ``yield ~d`` or ``yield from wait(d)``.
  Async: ``await (~d)`` on Torque's logical runner (not asyncio).
- You cannot add ``__pos__`` to every function. ``@shred`` is optional sugar
  so ``+name`` / ``+name(...)`` spork, and so ``await name`` / ``await name(...)``
  is spork sugar in async shreds. ``spork(name)`` and ``yield name`` (generators)
  work with no decorator for generators and async functions.
"""

import functools
import inspect

from torq.context import current_clock
from torq.types import Dur, Time, second


def _as_dur(value):
    if isinstance(value, Dur):
        return value
    raise TypeError("cannot wait a non-dur")


def _as_time(value):
    if isinstance(value, Time):
        return value
    raise TypeError("cannot use a non-time")


def now():
    """Logical ``now`` on the current clock."""
    return current_clock().now


def spork(obj):
    """Spork on the current clock.

    Accepts a generator, generator function, coroutine, async function, or a
    ``@shred`` wrapper. No decorator is required for async.
    """
    return current_clock().spork(obj)


def shreds():
    """Machine-local :class:`~torq.clock.ShredGroup` on the current clock."""
    return current_clock().shreds()


class ShredCall:
    """Bound ``@shred`` call. ``+call`` or ``spork(call)`` starts it on the current clock.

    ``__torq_fn__`` holds the live generator or coroutine so ``Clock.spork``
    unwraps the same way as a bare ``@shred`` wrapper. Also awaitable: inside
    an async shred, ``s = await call`` is spork sugar (returns the ``Shred``).
    """

    __slots__ = ("__torq_fn__",)

    def __init__(self, handle):
        self.__torq_fn__ = handle

    def __pos__(self):
        return current_clock().spork(self)

    def __await__(self):
        # Yield self so the logical runner can ``spork`` and ``send`` the Shred.
        shred = yield self
        return shred

    def __repr__(self):
        handle = self.__torq_fn__
        return f"<shred-call {handle!r}>"


class ShredFn:
    """Callable wrapper from ``@shred``. ``+wrapper`` sporks on the current clock.

    Calling returns a :class:`ShredCall` so ``+metro(1, "a")`` and
    ``spork(metro(1, "a"))`` both work. Also awaitable: ``s = await metro`` /
    ``s = await metro(...)`` inside an async shred is spork sugar.
    """

    def __init__(self, fn):
        functools.update_wrapper(self, fn)
        self.__torq_fn__ = fn
        self.fn = fn

    def __call__(self, *args, **kwargs):
        return ShredCall(self.fn(*args, **kwargs))

    def __pos__(self):
        return current_clock().spork(self.fn)

    def __await__(self):
        shred = yield self
        return shred

    def __repr__(self):
        return f"<shred {self.fn.__name__}>"


def shred(fn):
    """Optional sugar for unary ``+`` and async ``await`` spork.

    Async shreds are plain ``async def`` + ``await (~d)`` and ``spork(fn)``.
    Use ``@shred`` when you want ``+fn`` / ``+fn(...)`` or ``await fn`` /
    ``await fn(...)`` to spork. Generator shreds can ``yield fn`` / ``yield fn(...)``
    without ``@shred`` (same accept rules as ``spork``).
    """
    return ShredFn(fn)


def wait(dur):
    """One-shot wait for generators. Use as ``yield from wait(d)``.

    For async shreds, prefer ``await (~d)``.
    """
    yield _as_dur(dur)


def until(when):
    """Wait until logical time ``when``. Use as ``yield from until(t)``.

    If ``when`` is already past, yields a zero duration (does not go backward).
    """
    clock = current_clock()
    target = _as_time(when)
    remaining = target - clock.now
    if remaining.seconds < 0:
        remaining = Dur(0)
    yield remaining


def every(period):
    """Wrap a function or generator function in ``while True`` + wait.

    The body runs, then the shred waits ``period``. Spork the result::

        @every(second)
        def tick():
            hits.append(now())

        spork(tick)
    """
    period = _as_dur(period)

    def decorator(fn):
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def loop(*args, **kwargs):
                while True:
                    await fn(*args, **kwargs)
                    await (~period)

            return loop

        if inspect.isgeneratorfunction(fn):

            @functools.wraps(fn)
            def loop(*args, **kwargs):
                while True:
                    yield from fn(*args, **kwargs)
                    yield period

            return loop

        @functools.wraps(fn)
        def loop(*args, **kwargs):
            while True:
                fn(*args, **kwargs)
                yield period

        return loop

    return decorator


def at(when):
    """Run once at logical time ``when``. Spork the result.

    Waits with ``until``, then runs the body once.
    """

    def decorator(fn):
        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def once(*args, **kwargs):
                clock = current_clock()
                target = _as_time(when)
                remaining = target - clock.now
                if remaining.seconds < 0:
                    remaining = Dur(0)
                await (~remaining)
                await fn(*args, **kwargs)

            return once

        if inspect.isgeneratorfunction(fn):

            @functools.wraps(fn)
            def once(*args, **kwargs):
                yield from until(when)
                yield from fn(*args, **kwargs)

            return once

        @functools.wraps(fn)
        def once(*args, **kwargs):
            yield from until(when)
            fn(*args, **kwargs)

        return once

    return decorator


class Pat:
    """A step pattern. ``x`` / any non-rest char is a hit; ``-``, ``.``, ``_`` rest.

    Iterate ``(hit, step)`` and yield the step yourself, or ``yield from``
    ``pat.play()`` which yields each step duration after exposing ``.last_hit``.
    """

    __slots__ = ("spec", "step", "last_hit")

    def __init__(self, spec, step=None):
        if not isinstance(spec, str):
            raise TypeError("pattern spec must be a string")
        if step is None:
            step = second / 4
        self.spec = spec
        self.step = _as_dur(step)
        self.last_hit = False

    def __iter__(self):
        for ch in self.spec:
            if ch in " \t\n":
                continue
            hit = ch not in "-._"
            yield hit, self.step

    def play(self):
        """Yield each step duration. ``self.last_hit`` is set before each yield."""
        for hit, step in self:
            self.last_hit = hit
            yield step

    def __repr__(self):
        return f"Pat({self.spec!r}, step={self.step!r})"


class _PatFactory:
    """``p["x-x-"]`` or ``p["x-x-", step]`` builds a ``Pat``."""

    def __getitem__(self, key):
        if isinstance(key, tuple):
            if len(key) != 2:
                raise TypeError("p[spec, step] expects two items")
            return Pat(key[0], key[1])
        return Pat(key)


p = _PatFactory()
