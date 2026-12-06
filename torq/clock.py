"""Logical clock and shred scheduler.

Generator shreds use a worker thread so ``advance`` can suspend a live stack
the same way ``yield`` suspends a generator. Async shreds are coroutines
driven on the clock thread: ``await (~d)`` yields a Wait to this runner, which
is not asyncio. The handoff never sleeps on the wall clock.
"""

import contextvars
import inspect
import math
import queue
import threading
from fractions import Fraction

from torq.context import clock_scope, current_clock, push_clock, reset_clock
from torq.shared import Shared, SharedWait
from torq.types import Dur, Time, minute as _minute, ms as _ms, second as _second


def _unwrap(obj):
    """Unwrap ``@shred`` wrappers; leave callables/generators/coroutines as-is."""
    inner = getattr(obj, "__torq_fn__", None)
    return obj if inner is None else inner


def _is_sporkable(obj):
    """True for values ``Clock.spork`` accepts (including ``@shred`` wrappers).

    Used by ``yield`` / ``await`` spork sugar. ``Dur`` / ``Wait`` / join /
    shared-wait tokens are never sporkable — they keep wait semantics.
    """
    if getattr(obj, "__torq_fn__", None) is not None:
        return True
    if inspect.iscoroutinefunction(obj) or inspect.iscoroutine(obj):
        return True
    if inspect.isgeneratorfunction(obj) or inspect.isgenerator(obj):
        return True
    return False


def _as_generator(obj):
    obj = _unwrap(obj)
    if inspect.isgenerator(obj):
        return obj
    if inspect.isgeneratorfunction(obj):
        return obj()
    raise TypeError("cannot spork a non-generator")


class _ShredCancelled(BaseException):
    """Internal: unwind a gen shred after ``unspork`` / ``cancel`` (not a body failure)."""


class Join:
    """Suspend until a shred finishes. Use ``yield from s.join()`` or ``await s.join()``.

    Not a ``Dur``: the scheduler parks the caller until ``target`` is done (or
    failed). If the target failed, resumes by re-raising ``target.exception``.
    No wall-clock wait — only logical-time suspension inside a shred.
    """

    __slots__ = ("target",)

    def __init__(self, target):
        if not isinstance(target, Shred):
            raise TypeError("join target must be a Shred")
        self.target = target

    def __iter__(self):
        target = self.target
        if not target.done:
            yield self
        if target.exception is not None:
            raise target.exception

    def __await__(self):
        target = self.target
        if not target.done:
            yield self
        if target.exception is not None:
            raise target.exception

    def __repr__(self):
        return f"<join Shred(index={self.target.index})>"


class GroupJoin:
    """Join every child in a :class:`ShredGroup` (fail-fast).

    ``yield from group.join()`` / ``await group.join()``. On the first child
    failure, cancels remaining siblings and re-raises.
    """

    __slots__ = ("group",)

    def __init__(self, group):
        if not isinstance(group, ShredGroup):
            raise TypeError("group join requires a ShredGroup")
        self.group = group

    def __iter__(self):
        yield from self._join_all()

    def __await__(self):
        yield from self._join_all()

    def _join_all(self):
        group = self.group
        error = None
        for child in list(group.children):
            if child.failed:
                error = child.exception
                break
            if child.done:
                continue
            try:
                yield from child.join()
            except BaseException as exc:
                error = exc
                break
            if child.failed:
                error = child.exception
                break
        if error is not None:
            group._cancel_children()
            raise error

    def __repr__(self):
        return f"<group-join n={len(self.group.children)}>"


class ShredGroup:
    """Machine-local group of shreds on one clock.

    Spork children with ``group.spork(...)``. Default policy is **fail-fast**:
    ``async with`` / ``group.join()`` waits for children; the first failure
    cancels siblings and re-raises. Sync ``with`` tracks children and owned
    sim hooks (cleared on exit); on exception exit it cancels children. Generators
    that need to wait should ``yield from group.join()`` before leaving the
    block. Does not invent a second DES process API.
    """

    def __init__(self, clock):
        if not isinstance(clock, Clock):
            raise TypeError("ShredGroup requires a Clock")
        self.clock = clock
        self._children = []
        self._owned_hooks = []  # ("step"|"render", fn)
        self._closed = False

    @property
    def children(self):
        """Shreds sporked into this group (creation order)."""
        return tuple(self._children)

    def spork(self, obj):
        """Spork on the group's clock and track the shred as a child."""
        if self._closed:
            raise RuntimeError("cannot spork into a closed ShredGroup")
        shred = self.clock.spork(obj)
        self._children.append(shred)
        return shred

    def join(self):
        """Wait for all children (fail-fast). ``yield from`` / ``await``."""
        return GroupJoin(self)

    def _cancel_children(self):
        for child in list(self._children):
            if not child.done:
                self.clock.unspork(child)

    def _register_owned_hook(self, kind, fn, *, priority=0):
        clock = self.clock
        if kind == "step":
            if not hasattr(clock, "on_step"):
                raise TypeError("step hooks require a SimClock")
            clock.on_step(fn, priority=priority)
        elif kind == "render":
            if not hasattr(clock, "on_render"):
                raise TypeError("render hooks require a SimClock")
            clock.on_render(fn, priority=priority)
        else:
            raise ValueError(f"unknown hook kind {kind!r}")
        self._owned_hooks.append((kind, fn))
        return fn

    def on_step(self, fn=None, *, priority=0):
        """Register a sim step hook owned by this group (cleared on exit)."""
        if fn is None:
            def decorator(hook):
                return self.on_step(hook, priority=priority)

            return decorator
        return self._register_owned_hook("step", fn, priority=priority)

    def on_update(self, fn=None, *, priority=0):
        """Alias for ``on_step`` (game-loop naming)."""
        return self.on_step(fn, priority=priority)

    def on_render(self, fn=None, *, priority=0):
        """Register a sim render hook owned by this group (cleared on exit)."""
        if fn is None:
            def decorator(hook):
                return self.on_render(hook, priority=priority)

            return decorator
        return self._register_owned_hook("render", fn, priority=priority)

    def _clear_owned_hooks(self):
        clock = self.clock
        for kind, fn in self._owned_hooks:
            if kind == "step" and hasattr(clock, "off_step"):
                clock.off_step(fn)
            elif kind == "render" and hasattr(clock, "off_render"):
                clock.off_render(fn)
        self._owned_hooks.clear()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None:
                self._cancel_children()
        finally:
            self._clear_owned_hooks()
            self._closed = True
        return False

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        try:
            if exc_type is not None:
                self._cancel_children()
            else:
                await self.join()
        finally:
            self._clear_owned_hooks()
            self._closed = True
        return False

    def __repr__(self):
        return f"ShredGroup(children={len(self._children)})"


class Shred:
    """One shred on a clock. ``index`` is the creation order.

    When the shred body raises, the drive aborts (fail-fast) after recording
    the exception on ``exception`` and setting ``mode`` to ``"error"``.
    Normal completion sets ``mode`` to ``"done"``. Scheduler rejects
    (illegal yield / non-``Dur`` await) raise without marking a body failure.

    ``yield from shred.join()`` / ``await shred.join()`` parks another shred
    until this one finishes (see :class:`Join`). ``cancel()`` / ``Clock.unspork``
    remove a shred without clearing ``SimClock`` hooks.
    """

    def __init__(self, index, *, kind, handle, clock=None):
        self.index = index
        self.kind = kind  # "gen" | "async"
        self.handle = handle
        self.gen = handle if kind == "gen" else None
        self.coro = handle if kind == "async" else None
        self.clock = clock
        self.wake = Time(0)
        self.tail = False
        self.order = index
        self.mode = "yield" if kind == "gen" else "async"
        self.exception = None
        self._joiners = []
        self._joining = None
        self._shared_wait = None
        self.inbox = queue.SimpleQueue()
        self.thread = None

    @property
    def done(self):
        """True after normal finish, cancel, or a recorded body failure."""
        return self.mode in ("done", "error", "cancelled")

    @property
    def failed(self):
        """True when the shred body raised (see ``exception``)."""
        return self.exception is not None

    @property
    def cancelled(self):
        """True after ``cancel`` / ``unspork``."""
        return self.mode == "cancelled"

    def _fail(self, exc):
        self.exception = exc
        self.mode = "error"

    def join(self):
        """Wait until this shred finishes.

        Generators: ``yield from shred.join()``. Async: ``await shred.join()``.
        Re-raises ``exception`` if this shred failed. Logical time only — not a
        wall-clock block from outside a shred. Cancelled targets count as done
        without raising.
        """
        return Join(self)

    def cancel(self):
        """Unspork this shred on its clock. See ``Clock.unspork``."""
        if self.clock is None:
            raise RuntimeError("shred has no clock")
        return self.clock.unspork(self)

    def __repr__(self):
        return f"Shred(index={self.index}, kind={self.kind!r}, mode={self.mode!r})"


class Clock:
    """Logical time. ``now`` moves when a shred yields/awaits a Dur or the driver advances."""

    # Valid right-hand side for shared ``@`` / ``.on(...)`` binding.
    __torq_bind_target__ = True

    def __init__(self, sample_rate=48000):
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
            raise ValueError("sample rate must be a positive integer")
        self.sample_rate = sample_rate
        self._now = Time(0)
        self._queue = []
        self._live = {}
        self._next_index = 0
        self._append_seq = 0
        self._out = queue.SimpleQueue()
        self._tls = threading.local()
        self._driving = False
        self._resuming = None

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

        Inside a live shred, ``yield obj`` / ``await obj`` (when ``obj`` is
        awaitable spork sugar such as a ``@shred`` wrapper) is the same as
        ``spork(obj)`` and yields/returns the ``Shred`` handle. Waiting on
        ``Dur`` / ``Wait`` / ``~d`` is unchanged.
        """
        obj = _unwrap(obj)
        if inspect.iscoroutinefunction(obj):
            return self._spork_async(obj())
        if inspect.iscoroutine(obj):
            return self._spork_async(obj)
        return self._spork_gen(_as_generator(obj))

    def _spork_sugar(self, value):
        """If ``value`` is sporkable, spork it and return the ``Shred``; else ``None``."""
        if isinstance(value, (Dur, Join, SharedWait)):
            return None
        if not _is_sporkable(value):
            return None
        return self.spork(value)

    def _spork_gen(self, gen):
        shred = Shred(self._next_index, kind="gen", handle=gen, clock=self)
        self._next_index += 1
        self._live[shred.index] = shred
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
            name=f"torq-shred-{shred.index}",
            daemon=True,
        )
        shred.thread.start()
        self._schedule_normal(shred, self._now)
        return shred

    def _spork_async(self, coro):
        shred = Shred(self._next_index, kind="async", handle=coro, clock=self)
        self._next_index += 1
        self._live[shred.index] = shred
        self._schedule_normal(shred, self._now)
        return shred

    def shreds(self):
        """Return a machine-local :class:`ShredGroup` on this clock."""
        return ShredGroup(self)

    def shared(self):
        """Return a thin :class:`~torq.shared.Shared` value/event bus on this clock.

        Typed latest-wins keys and emit/once signals stamped at ``now``.
        Not a PySim capacity ``Store`` / ``Resource``.
        """
        return Shared(self)

    def unspork(self, shred):
        """Cancel a shred: drop it from the wake queue and stop its worker.

        Marks ``mode`` ``"cancelled"`` (``.done`` / ``.cancelled``). Wakes
        shreds parked on ``shred.join()``. Does **not** clear ``SimClock``
        hooks (hooks are clock-scoped). Idempotent if already finished.
        Cannot cancel the shred currently being resumed.
        """
        if not isinstance(shred, Shred):
            raise TypeError("unspork requires a Shred")
        if shred.clock is not self:
            raise TypeError("cannot unspork a shred from another clock")
        if shred.done:
            return shred
        if self._resuming is shred:
            raise TypeError("cannot cancel a shred while it is resuming")
        self._cancel_shred(shred)
        return shred

    def _cancel_shred(self, shred):
        """Mark cancelled, unschedule, stop worker/coro, wake joiners."""
        if shred._joining is not None:
            target = shred._joining
            try:
                target._joiners.remove(shred)
            except ValueError:
                pass
            shred._joining = None
        if shred._shared_wait is not None:
            shred._shared_wait._cancel(shred)
            shred._shared_wait = None
        try:
            self._queue.remove(shred)
        except ValueError:
            pass
        shred.mode = "cancelled"
        self._live.pop(shred.index, None)
        if shred.kind == "gen":
            shred.inbox.put("cancel")
            if shred.gen is not None:
                try:
                    shred.gen.close()
                except Exception:
                    pass
        elif shred.coro is not None:
            try:
                shred.coro.close()
            except Exception:
                pass
        self._wake_joiners(shred)

    def _forget_live(self, shred):
        self._live.pop(shred.index, None)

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
        if cmd == "cancel":
            raise _ShredCancelled()
        if cmd != "resume":
            raise RuntimeError(f"torq shred resumed with {cmd!r}")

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
        if shred.mode == "cancelled":
            return
        self._resuming = shred
        try:
            if shred.kind == "async":
                self._resume_async(shred)
                return
            shred.inbox.put("resume" if shred.mode == "advance" else "run")
            while True:
                kind, sender, payload = self._out.get()
                if sender is not shred:
                    raise RuntimeError("torq scheduler desynchronized")
                if kind == "error":
                    shred._fail(payload)
                    self._forget_live(shred)
                    self._wake_joiners(shred)
                    raise payload
                if kind == "done":
                    shred.mode = "done"
                    self._forget_live(shred)
                    self._wake_joiners(shred)
                    return
                if kind == "advanced":
                    return
                if kind == "yielded":
                    shred.mode = "yield"
                    child = self._spork_sugar(payload)
                    if child is not None:
                        # Same as ``s = spork(...)``: no time advance; send the
                        # Shred handle back into ``s = yield <sporkable>``.
                        shred.inbox.put(("send", child))
                        continue
                    self._accept_yield(shred, payload)
                    return
                raise RuntimeError(f"torq scheduler saw {kind!r}")
        finally:
            self._resuming = None

    def _resume_async(self, shred):
        """Step a coroutine until it awaits Wait/Dur/Join/SharedWait or finishes.

        Driven by this clock only — never ``asyncio.run`` or the event loop.
        Body exceptions are recorded on the shred, then re-raised (fail-fast).
        ``await <sporkable>`` (e.g. a ``@shred`` wrapper) is spork sugar and
        resumes with the ``Shred`` handle — nested ``await inner_coro()`` still
        composes inline and is not re-interpreted as spork.
        """
        if shred.mode == "cancelled":
            return
        self._tls.shred = shred
        try:
            send_val = None
            while True:
                try:
                    value = shred.coro.send(send_val)
                except StopIteration:
                    shred.mode = "done"
                    self._forget_live(shred)
                    self._wake_joiners(shred)
                    return
                except BaseException as exc:
                    shred._fail(exc)
                    self._forget_live(shred)
                    self._wake_joiners(shred)
                    raise
                if isinstance(value, Join):
                    self._park_join(shred, value)
                    shred.mode = "join"
                    return
                if isinstance(value, SharedWait):
                    self._park_shared(shred, value)
                    shred.mode = "shared"
                    return
                child = self._spork_sugar(value)
                if child is not None:
                    send_val = child
                    continue
                if not isinstance(value, Dur):
                    raise TypeError(
                        "async shreds may only await (~dur), shred.join(), "
                        "Shared wait/once/changed, or a sporkable "
                        "(@shred wrapper); "
                        f"got {type(value).__name__}"
                    )
                self._accept_yield(shred, value)
                shred.mode = "async"
                return
        finally:
            self._tls.shred = None

    def _accept_yield(self, shred, value):
        if isinstance(value, Join):
            self._park_join(shred, value)
            shred.mode = "join"
            return
        if isinstance(value, SharedWait):
            self._park_shared(shred, value)
            shred.mode = "shared"
            return
        if not isinstance(value, Dur):
            raise TypeError(
                "cannot yield a non-dur (yield Dur/~d to wait, or a "
                "generator/coroutine/@shred sporkable to spork)"
            )
        if value.seconds < 0:
            raise TypeError("cannot advance by a negative duration")
        if value.seconds == 0:
            self._schedule_zero(shred)
        else:
            self._schedule_normal(shred, self._now + value)

    def _park_join(self, shred, join):
        """Park ``shred`` until ``join.target`` finishes (same clock only)."""
        target = join.target
        if target is shred:
            raise TypeError("cannot join the running shred")
        if target.clock is not self:
            raise TypeError("cannot join a shred from another clock")
        if target.done:
            # Join.__iter__/__await__ normally skips the yield when already
            # done; if we still see a Join, continue at this now.
            self._schedule_zero(shred)
            return
        target._joiners.append(shred)
        shred._joining = target

    def _park_shared(self, shred, wait):
        """Park ``shred`` on a :class:`~torq.shared.SharedWait` (same clock)."""
        if wait.shared.clock is not self:
            raise TypeError("cannot wait on a Shared from another clock")
        if wait._ready:
            # SharedWait.__iter__/__await__ normally skips the yield when
            # already ready; if we still see it, continue at this now.
            self._schedule_zero(shred)
            return
        wait._shred = shred
        shred._shared_wait = wait

    def _wake_joiners(self, shred):
        """Schedule shreds parked on ``shred.join()`` at the current ``now``."""
        joiners = shred._joiners
        if not joiners:
            return
        shred._joiners = []
        for joiner in joiners:
            joiner._joining = None
            if joiner.mode == "cancelled":
                continue
            self._schedule_zero(joiner)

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
                if cmd == "cancel":
                    # Quiet exit: unspork is never mid-``_resume`` for this shred.
                    return
                if cmd == "run":
                    send_val = None
                elif isinstance(cmd, tuple) and len(cmd) == 2 and cmd[0] == "send":
                    send_val = cmd[1]
                else:
                    self._out.put(
                        ("error", shred, RuntimeError(f"unexpected command {cmd!r}"))
                    )
                    return
                try:
                    value = shred.gen.send(send_val)
                except StopIteration:
                    self._out.put(("done", shred, None))
                    return
                except _ShredCancelled:
                    return
                except BaseException as exc:
                    self._out.put(("error", shred, exc))
                    return
                self._out.put(("yielded", shred, value))
        except _ShredCancelled:
            return
        except BaseException as exc:
            self._out.put(("error", shred, exc))
        finally:
            self._tls.shred = None

    def __repr__(self):
        return f"Clock(now={self._now}, sample_rate={self.sample_rate})"


class SimClock(Clock):
    """Fixed-timestep logical clock for games and animation-style ticks.

    ``dt`` is an exact ``Dur``. Each ``step`` / drained ``frame`` tick
    advances ``now`` by the current ``dt``. With a constant ``dt`` from
    the origin, ``now`` stays ``tick * dt`` so replay does not accumulate
    timing error. At each tick boundary, shreds due at that ``now`` run
    first (creation order), then ``on_step`` / ``on_update`` hooks run in
    ascending ``priority`` (default ``0``), with registration order for
    ties — so all-default registrations keep today's order.

    ``set_dt`` (and assigning ``dt``) retunes the fixed quantum used by
    later ``step`` / ``frame`` ticks. The frame accumulator residual is
    kept as-is (so leftover ``>=`` the new ``dt`` still drains on the next
    ``frame``; ``alpha`` may briefly be ``>= 1`` until then). ``frame``
    banks ``elapsed * timescale``, drains as many fixed updates as fit,
    then fires ``on_render`` once with interpolation ``alpha`` (same
    priority rules). ``pause`` / ``resume`` (and ``paused``) freeze
    ``step`` / ``frame`` / ``run_ticks`` as no-ops; ``paused`` wins over
    ``timescale``. ``timescale`` (default ``1.0``, must be ``>= 0``) scales
    only ``frame``; ``0`` freezes ``frame`` like pause while ``step`` still
    advances. ``reset()`` returns to the origin for replay (hooks stay;
    pending shreds cancelled via ``unspork``; pause / timescale / ``dt``
    unchanged). ``clear_hooks`` / ``off_step`` / ``off_render`` drop registrations
    without building a new clock. ``lerp(a, b)`` blends with ``alpha``
    when ``t`` is omitted. No wall clock.

    Hooks see the current clock via contextvars, so ``now()`` / ``spork``
    work inside them.
    """

    def __init__(self, dt, sample_rate=48000):
        super().__init__(sample_rate=sample_rate)
        if not isinstance(dt, Dur):
            raise TypeError("sim dt must be a Dur")
        if dt.seconds <= 0:
            raise ValueError("sim dt must be positive")
        self._dt = dt
        self._tick = 0
        # Entries: (priority, seq, fn) — ascending priority, then registration order.
        self._hooks = []
        self._render_hooks = []
        self._hook_seq = 0
        self._acc = Dur(0)
        self._stepping = False
        self._paused = False
        self._timescale = Fraction(1)

    @property
    def dt(self):
        """Fixed timestep duration (writable via assignment or ``set_dt``)."""
        return self._dt

    @dt.setter
    def dt(self, value):
        self.set_dt(value)

    @property
    def tick(self):
        """Completed fixed timesteps (with constant ``dt``, ``now == tick * dt`` under ``step``)."""
        return self._tick

    def grid(self, n):
        """Sim tick/step grid for ``%`` quantize: ``event % sim.grid(4)``.

        Same as module :func:`torq.tick` / :class:`torq.ops.TickGrid`. The
        ``.tick`` *property* stays the completed-step counter — this factory
        is the draft's ``sim.tick(n)`` grid spelling without colliding with it.
        """
        from torq.ops import tick

        return tick(n)

    @property
    def accumulator(self):
        """Leftover ``Dur`` toward the next fixed step (``frame`` only)."""
        return self._acc

    @property
    def alpha(self):
        """Blend factor: ``accumulator / dt`` (usually ``[0, 1)``; may be ``>= 1`` after ``set_dt``)."""
        return self._acc / self._dt

    @property
    def paused(self):
        """When ``True``, ``step`` / ``frame`` / ``run_ticks`` are no-ops."""
        return self._paused

    @paused.setter
    def paused(self, value):
        if not isinstance(value, bool):
            raise TypeError("paused must be a bool")
        self._guard_hook_mutation("set paused on")
        self._paused = value

    def pause(self):
        """Freeze advancement: ``step`` / ``frame`` / ``run_ticks`` become no-ops."""
        self._guard_hook_mutation("pause")
        self._paused = True

    def resume(self):
        """Clear the pause freeze so ``step`` / ``frame`` advance again."""
        self._guard_hook_mutation("resume")
        self._paused = False

    @property
    def timescale(self):
        """Scale factor for ``frame(elapsed)`` only (default ``1.0``). ``step`` ignores it."""
        return float(self._timescale)

    @timescale.setter
    def timescale(self, value):
        if isinstance(value, bool) or not isinstance(value, (int, float, Fraction)):
            raise TypeError("timescale must be a number")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("timescale must be finite")
        scale = value if isinstance(value, Fraction) else Fraction(value)
        if scale < 0:
            raise ValueError("timescale must be non-negative")
        self._guard_hook_mutation("set timescale on")
        self._timescale = scale

    def set_dt(self, dur):
        """Retune the fixed timestep used by later ``step`` / ``frame`` ticks.

        ``dur`` must be a positive ``Dur``. Keeps the frame accumulator
        residual as-is (does not clear it): if leftover time is already
        ``>=`` the new ``dt``, the next ``frame`` can still drain ticks.
        ``alpha`` may briefly be ``>= 1`` until that drain. Illegal from a
        shred or while ``step`` / ``frame`` / ``run`` is driving the clock
        (same family as ``reset`` / ``pause`` / ``clear_hooks``). Assigning
        ``sim.dt = dur`` is the same as ``set_dt(dur)``.
        """
        if not isinstance(dur, Dur):
            raise TypeError("sim dt must be a Dur")
        if dur.seconds <= 0:
            raise ValueError("sim dt must be positive")
        self._guard_hook_mutation("set dt on")
        self._dt = dur

    def on_step(self, fn=None, *, priority=0):
        """Register a fixed-update hook, or use as ``@sim.on_step``.

        Hooks run after shreds due at the new tick time, in ascending
        ``priority`` (default ``0``), then registration order for ties.
        Same registrations + same ``step`` / ``frame`` sequence → same
        replay. ``on_update`` is an alias with game-loop naming.

        Forms: ``sim.on_step(fn)``, ``sim.on_step(fn, priority=…)``,
        ``@sim.on_step``, ``@sim.on_step(priority=…)``.
        """
        if fn is None:
            def decorator(hook):
                return self.on_step(hook, priority=priority)

            return decorator
        if not callable(fn):
            raise TypeError("step hook must be callable")
        self._register_hook(self._hooks, fn, priority)
        return fn

    def on_update(self, fn=None, *, priority=0):
        """Alias for ``on_step`` — fixed-dt update phase of ``frame`` / ``step``."""
        return self.on_step(fn, priority=priority)

    def on_render(self, fn=None, *, priority=0):
        """Register a render hook, or use as ``@sim.on_render``.

        Fired once at the end of each ``frame``, after any fixed updates
        drained from the accumulator. Read ``alpha`` / ``accumulator`` for
        interpolation. Ascending ``priority`` (default ``0``), then
        registration order for ties; replay-stable with the same ``frame``
        sequence. Not called by bare ``step``.

        Forms: ``sim.on_render(fn)``, ``sim.on_render(fn, priority=…)``,
        ``@sim.on_render``, ``@sim.on_render(priority=…)``.
        """
        if fn is None:
            def decorator(hook):
                return self.on_render(hook, priority=priority)

            return decorator
        if not callable(fn):
            raise TypeError("render hook must be callable")
        self._register_hook(self._render_hooks, fn, priority)
        return fn

    def clear_hooks(self, *, update=True, render=True):
        """Drop registered update and/or render hooks.

        ``reset()`` keeps hooks for replay; call this when a scene no longer
        needs them. Defaults clear both lists. Illegal from a shred or while
        ``step`` / ``frame`` / ``run`` is driving the clock (same family as
        ``reset``).
        """
        self._guard_hook_mutation("clear hooks on")
        if update:
            self._hooks.clear()
        if render:
            self._render_hooks.clear()

    def off_step(self, fn):
        """Unregister one fixed-update hook. Silent no-op if ``fn`` is absent."""
        self._guard_hook_mutation("unregister a step hook on")
        self._unregister_hook(self._hooks, fn)
        return fn

    def off_update(self, fn):
        """Alias for ``off_step`` — unregister one fixed-update hook."""
        return self.off_step(fn)

    def off_render(self, fn):
        """Unregister one render hook. Silent no-op if ``fn`` is absent."""
        self._guard_hook_mutation("unregister a render hook on")
        self._unregister_hook(self._render_hooks, fn)
        return fn

    def _register_hook(self, hooks, fn, priority):
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise TypeError("priority must be an int")
        seq = self._hook_seq
        self._hook_seq += 1
        hooks.append((priority, seq, fn))
        hooks.sort(key=lambda entry: (entry[0], entry[1]))

    @staticmethod
    def _unregister_hook(hooks, fn):
        for i, (_priority, _seq, hook) in enumerate(hooks):
            if hook == fn:
                del hooks[i]
                return

    def _guard_hook_mutation(self, action):
        if getattr(self._tls, "shred", None) is not None:
            raise TypeError(f"cannot {action} the sim clock from a shred")
        if self._stepping or self._driving:
            raise RuntimeError(
                f"cannot {action} the sim clock while stepping or driving"
            )

    def reset(self):
        """Return this sim to the origin for a replay loop.

        Sets ``now`` to ``Time(0)``, ``tick`` to 0, and clears the frame
        accumulator (so ``alpha`` is 0). Pending shreds are cancelled via the
        same path as ``unspork`` (gen workers stop; no orphan inbox waits).
        Registered ``on_step`` / ``on_update`` / ``on_render`` hooks stay
        registered — use ``clear_hooks`` / ``off_step`` / ``off_render`` to
        drop them. ``paused``, ``timescale``, and ``dt`` are left unchanged.
        """
        self._guard_hook_mutation("reset")
        for shred in list(self._live.values()):
            if not shred.done:
                self._cancel_shred(shred)
        self._now = Time(0)
        self._tick = 0
        self._acc = Dur(0)
        self._queue.clear()
        self._live.clear()
        self._next_index = 0
        self._append_seq = 0
        self._out = queue.SimpleQueue()

    def lerp(self, a, b, t=None):
        """Linearly interpolate: ``a + (b - a) * t``.

        When ``t`` is omitted, use this clock's current ``alpha`` (typical
        inside ``on_render``).
        """
        if t is None:
            t = self.alpha
        return a + (b - a) * t

    def step(self, n=1):
        """Advance ``n`` fixed timesteps, running shreds then step hooks each tick.

        Each tick advances ``now`` by the current ``dt``. While ``paused``,
        this is a no-op and returns ``0``. Ignores ``timescale`` (``step``
        is already in sim units).
        """
        if isinstance(n, bool) or not isinstance(n, int):
            raise TypeError("step count must be an int")
        if n < 0:
            raise ValueError("step count must be non-negative")
        if getattr(self._tls, "shred", None) is not None:
            raise TypeError("cannot step the sim clock from a shred")
        if self._stepping or self._driving:
            raise RuntimeError("sim step re-entered")
        if self._paused or n == 0:
            return 0

        self._stepping = True
        try:
            for _ in range(n):
                self._one_tick()
        finally:
            self._stepping = False
        return n

    def run_ticks(self, n):
        """Alias for ``step(n)``."""
        return self.step(n)

    def frame(self, elapsed, *, max_steps=None):
        """Accumulate ``elapsed * timescale`` and run the dual update/render cadence.

        1. If ``paused`` or ``timescale == 0``: no-op (``now`` / tick /
           accumulator unchanged; hooks skipped); return ``0``.
        2. Add non-negative ``elapsed * timescale`` to the accumulator.
        3. While ``accumulator >= dt`` (and under ``max_steps``): one fixed
           tick (shreds, then ``on_step`` / ``on_update``), subtract ``dt``.
        4. Fire ``on_render`` hooks once with leftover ``alpha``.

        Returns how many fixed steps ran this frame. ``max_steps`` caps
        substeps per frame; leftover time stays in the accumulator so the
        next ``frame`` can catch up. ``paused`` wins over ``timescale``.
        Does not sleep on the wall clock.
        """
        if not isinstance(elapsed, Dur):
            raise TypeError("frame elapsed must be a Dur")
        if elapsed.seconds < 0:
            raise TypeError("cannot frame by a negative duration")
        if max_steps is not None:
            if isinstance(max_steps, bool) or not isinstance(max_steps, int):
                raise TypeError("max_steps must be an int")
            if max_steps < 0:
                raise ValueError("max_steps must be non-negative")
        if getattr(self._tls, "shred", None) is not None:
            raise TypeError("cannot frame the sim clock from a shred")
        if self._stepping or self._driving:
            raise RuntimeError("sim frame re-entered")
        if self._paused or self._timescale == 0:
            return 0

        self._stepping = True
        try:
            self._acc = self._acc + (elapsed * self._timescale)
            steps = 0
            while self._acc >= self._dt:
                if max_steps is not None and steps >= max_steps:
                    break
                self._one_tick()
                self._acc = self._acc - self._dt
                steps += 1
            self._run_render_hooks()
            return steps
        finally:
            self._stepping = False

    def _one_tick(self):
        target = self._now + self._dt
        self._drive(target)
        self._tick = self._tick + 1
        token = push_clock(self)
        try:
            for _priority, _seq, hook in self._hooks:
                hook()
        finally:
            reset_clock(token)

    def _run_render_hooks(self):
        token = push_clock(self)
        try:
            for _priority, _seq, hook in self._render_hooks:
                hook()
        finally:
            reset_clock(token)

    def __repr__(self):
        return (
            f"SimClock(now={self._now}, tick={self._tick}, "
            f"dt={self._dt}, acc={self._acc}, paused={self._paused}, "
            f"timescale={float(self._timescale)}, sample_rate={self.sample_rate})"
        )


def lerp(a, b, t=None):
    """Linearly interpolate between ``a`` and ``b``.

    ``result = a + (b - a) * t``. When ``t`` is omitted, use the current
    ``SimClock``'s ``alpha`` — works inside ``on_render`` under ``with sim:``
    or while the sim clock is pushed by ``frame`` / ``step``.
    """
    if t is None:
        clock = current_clock()
        if not isinstance(clock, SimClock):
            raise TypeError("lerp without t requires a current SimClock")
        t = clock.alpha
    return a + (b - a) * t
