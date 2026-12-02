"""Logical clock and shred scheduler.

Generator shreds use a worker thread so ``advance`` can suspend a live stack
the same way ``yield`` suspends a generator. Async shreds are coroutines
driven on the clock thread: ``await (~d)`` yields a Wait to this runner, which
is not asyncio. The handoff never sleeps on the wall clock.
"""

import contextvars
import inspect
import queue
import threading

from torque.context import clock_scope, push_clock, reset_clock
from torque.types import Dur, Time, minute as _minute, ms as _ms, second as _second


def _unwrap(obj):
    """Unwrap ``@shred`` wrappers; leave callables/generators/coroutines as-is."""
    inner = getattr(obj, "__torque_fn__", None)
    return obj if inner is None else inner


def _as_generator(obj):
    obj = _unwrap(obj)
    if inspect.isgenerator(obj):
        return obj
    if inspect.isgeneratorfunction(obj):
        return obj()
    raise TypeError("cannot spork a non-generator")


class Shred:
    """One shred on a clock. ``index`` is the creation order."""

    def __init__(self, index, *, kind, handle):
        self.index = index
        self.kind = kind  # "gen" | "async"
        self.handle = handle
        self.gen = handle if kind == "gen" else None
        self.coro = handle if kind == "async" else None
        self.wake = Time(0)
        self.tail = False
        self.order = index
        self.mode = "yield" if kind == "gen" else "async"
        self.inbox = queue.SimpleQueue()
        self.thread = None

    def __repr__(self):
        return f"Shred(index={self.index}, kind={self.kind!r})"


class Clock:
    """Logical time. ``now`` moves when a shred yields/awaits a Dur or the driver advances."""

    def __init__(self, sample_rate=48000):
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
            raise ValueError("sample rate must be a positive integer")
        self.sample_rate = sample_rate
        self._now = Time(0)
        self._queue = []
        self._next_index = 0
        self._append_seq = 0
        self._out = queue.SimpleQueue()
        self._tls = threading.local()
        self._driving = False

    def __enter__(self):
        self._scope = clock_scope(self)
        return self._scope.__enter__()

    def __exit__(self, exc_type, exc, tb):
        return self._scope.__exit__(exc_type, exc, tb)

    @property
    def now(self):
        return self._now

    @property
    def next_wake(self):
        """Earliest scheduled shred wake, or ``None`` if the queue is empty."""
        if not self._queue:
            return None
        return self._queue[0].wake

    @property
    def samp(self):
        return _second / self.sample_rate

    @property
    def second(self):
        return _second

    @property
    def ms(self):
        return _ms

    @property
    def minute(self):
        return _minute

    def spork(self, obj):
        """Start a shred.

        Accepts a generator, generator function, coroutine, or async function.
        No decorator is required for async; ``@shred`` is only for unary ``+``.
        """
        obj = _unwrap(obj)
        if inspect.iscoroutinefunction(obj):
            return self._spork_async(obj())
        if inspect.iscoroutine(obj):
            return self._spork_async(obj)
        return self._spork_gen(_as_generator(obj))

    def _spork_gen(self, gen):
        shred = Shred(self._next_index, kind="gen", handle=gen)
        self._next_index += 1
        ctx = contextvars.copy_context()

        def start():
            token = push_clock(self)
            try:
                self._shred_main(shred)
            finally:
                reset_clock(token)

        shred.thread = threading.Thread(
            target=ctx.run,
            args=(start,),
            name=f"torque-shred-{shred.index}",
            daemon=True,
        )
        shred.thread.start()
        self._schedule_normal(shred, self._now)
        return shred

    def _spork_async(self, coro):
        shred = Shred(self._next_index, kind="async", handle=coro)
        self._next_index += 1
        self._schedule_normal(shred, self._now)
        return shred

    def run(self, until=None):
        """Run until every shred has finished, or through logical time ``until``."""
        if getattr(self._tls, "shred", None) is not None:
            raise TypeError("cannot run the clock from a shred")
        if until is not None:
            if not isinstance(until, Time):
                raise TypeError("cannot run until a non-time")
            if until < self._now:
                raise TypeError("cannot run until a time before now")
        self._drive(until)

    def advance(self, dur):
        """Move ``now`` forward by ``dur`` and run shreds that come due."""
        if not isinstance(dur, Dur):
            raise TypeError("cannot advance by a non-dur")
        if dur.seconds < 0:
            raise TypeError("cannot advance by a negative duration")
        caller = getattr(self._tls, "shred", None)
        if caller is None:
            self._drive(self._now + dur)
            return
        if caller.kind != "gen":
            raise TypeError("cannot advance from an async shred; await (~dur)")
        if dur.seconds == 0:
            self._schedule_zero(caller)
        else:
            self._schedule_normal(caller, self._now + dur)
        caller.mode = "advance"
        self._out.put(("advanced", caller, None))
        cmd = caller.inbox.get()
        if cmd != "resume":
            raise RuntimeError(f"torque shred resumed with {cmd!r}")

    def _drive(self, until=None):
        if self._driving:
            raise RuntimeError("clock drive re-entered")
        self._driving = True
        token = push_clock(self)
        try:
            while self._queue:
                nxt = self._queue[0]
                if until is not None and nxt.wake > until:
                    break
                self._queue.pop(0)
                self._now = nxt.wake
                self._resume(nxt)
            if until is not None and self._now < until:
                self._now = until
        finally:
            reset_clock(token)
            self._driving = False

    def _resume(self, shred):
        if shred.kind == "async":
            self._resume_async(shred)
            return
        shred.inbox.put("resume" if shred.mode == "advance" else "run")
        kind, sender, payload = self._out.get()
        if sender is not shred:
            raise RuntimeError("torque scheduler desynchronized")
        if kind == "error":
            raise payload
        if kind == "done":
            shred.mode = "done"
            return
        if kind == "advanced":
            return
        if kind == "yielded":
            shred.mode = "yield"
            self._accept_yield(shred, payload)
            return
        raise RuntimeError(f"torque scheduler saw {kind!r}")

    def _resume_async(self, shred):
        """Step a coroutine until it awaits Wait/Dur or finishes.

        Driven by this clock only — never ``asyncio.run`` or the event loop.
        """
        self._tls.shred = shred
        try:
            try:
                value = shred.coro.send(None)
            except StopIteration:
                shred.mode = "done"
                return
            if not isinstance(value, Dur):
                raise TypeError(
                    "async shreds may only await (~dur) (Wait); "
                    f"got {type(value).__name__}"
                )
            self._accept_yield(shred, value)
            shred.mode = "async"
        finally:
            self._tls.shred = None

    def _accept_yield(self, shred, value):
        if not isinstance(value, Dur):
            raise TypeError("cannot yield a non-dur")
        if value.seconds < 0:
            raise TypeError("cannot advance by a negative duration")
        if value.seconds == 0:
            self._schedule_zero(shred)
        else:
            self._schedule_normal(shred, self._now + value)

    def _schedule_normal(self, shred, wake):
        shred.wake = wake
        shred.tail = False
        shred.order = shred.index
        self._insert(shred)

    def _schedule_zero(self, shred):
        """Place ``shred`` after every shred already waiting at this now."""
        shred.wake = self._now
        shred.tail = True
        shred.order = self._append_seq
        self._append_seq += 1
        self._insert(shred)

    def _insert(self, shred):
        queue_ = self._queue
        start = 0
        count = len(queue_)
        while start < count and queue_[start].wake < shred.wake:
            start += 1
        end = start
        while end < count and queue_[end].wake == shred.wake:
            end += 1
        pos = end if shred.tail else start
        if not shred.tail:
            while pos < end and not queue_[pos].tail and queue_[pos].order < shred.order:
                pos += 1
        queue_.insert(pos, shred)

    def _shred_main(self, shred):
        self._tls.shred = shred
        try:
            while True:
                cmd = shred.inbox.get()
                if cmd != "run":
                    self._out.put(("error", shred, RuntimeError(f"unexpected command {cmd!r}")))
                    return
                try:
                    value = next(shred.gen)
                except StopIteration:
                    self._out.put(("done", shred, None))
                    return
                except BaseException as exc:
                    self._out.put(("error", shred, exc))
                    return
                self._out.put(("yielded", shred, value))
        except BaseException as exc:
            self._out.put(("error", shred, exc))
        finally:
            self._tls.shred = None

    def __repr__(self):
        return f"Clock(now={self._now}, sample_rate={self.sample_rate})"


class SimClock(Clock):
    """Fixed-timestep logical clock for games and animation-style ticks.

    ``dt`` is an exact ``Dur``. ``step(n)`` advances ``now`` to
    ``(tick + n) * dt`` measured from the origin, so replay does not
    accumulate timing error. At each tick boundary, shreds due at that
    ``now`` run first (creation order), then ``on_step`` hooks run in
    registration order. Hooks see the current clock via contextvars, so
    ``now()`` / ``spork`` work inside them.
    """

    def __init__(self, dt, sample_rate=48000):
        super().__init__(sample_rate=sample_rate)
        if not isinstance(dt, Dur):
            raise TypeError("sim dt must be a Dur")
        if dt.seconds <= 0:
            raise ValueError("sim dt must be positive")
        self._dt = dt
        self._tick = 0
        self._hooks = []
        self._stepping = False

    @property
    def dt(self):
        """Fixed timestep duration."""
        return self._dt

    @property
    def tick(self):
        """Completed fixed timesteps (``now`` is ``tick * dt`` when only ``step`` drives)."""
        return self._tick

    def on_step(self, fn=None):
        """Register a step hook, or use as ``@sim.on_step``.

        Hooks run after shreds due at the new tick time, in registration
        order. Same registrations + same ``step`` count → same replay.
        """
        if fn is None:
            def decorator(hook):
                return self.on_step(hook)

            return decorator
        if not callable(fn):
            raise TypeError("step hook must be callable")
        self._hooks.append(fn)
        return fn

    def step(self, n=1):
        """Advance ``n`` fixed timesteps, running shreds then step hooks each tick."""
        if isinstance(n, bool) or not isinstance(n, int):
            raise TypeError("step count must be an int")
        if n < 0:
            raise ValueError("step count must be non-negative")
        if getattr(self._tls, "shred", None) is not None:
            raise TypeError("cannot step the sim clock from a shred")
        if self._stepping or self._driving:
            raise RuntimeError("sim step re-entered")
        if n == 0:
            return

        self._stepping = True
        try:
            for _ in range(n):
                next_tick = self._tick + 1
                target = Time(0) + next_tick * self._dt
                self._drive(target)
                self._tick = next_tick
                token = push_clock(self)
                try:
                    for hook in self._hooks:
                        hook()
                finally:
                    reset_clock(token)
        finally:
            self._stepping = False

    def run_ticks(self, n):
        """Alias for ``step(n)``."""
        self.step(n)

    def __repr__(self):
        return (
            f"SimClock(now={self._now}, tick={self._tick}, "
            f"dt={self._dt}, sample_rate={self.sample_rate})"
        )
