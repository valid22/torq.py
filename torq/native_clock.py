"""Clock whose ``now`` and shred queue live in the C++ extension.

Python runs generators and async shreds. The extension never calls back into
Python and never uses asyncio.
"""

import inspect
from fractions import Fraction

from torq.context import clock_scope, push_clock, reset_clock
from torq.types import Dur, Time, minute as _minute, ms as _ms, second as _second

try:
    from torq import _vm
except ImportError as exc:
    raise ImportError(
        "torq._vm is not built. Install a platform wheel (pip install torqpy) "
        "when available, or compile from source:\n"
        "  TORQ_NATIVE=1 pip install 'torqpy[native]'\n"
        "Needs a C++17 compiler and Python headers.\n"
        "From a git checkout you can also run: bash torq/native/build_vm.sh"
    ) from exc


def _unwrap(obj):
    inner = getattr(obj, "__torq_fn__", None)
    return obj if inner is None else inner


def _is_sporkable(obj):
    """Same accept rules as ``Clock.spork`` / yield-await spork sugar."""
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


class NativeClock:
    """Same shred API as ``Clock``, with a sample counter owned by ``_vm``."""

    # Valid right-hand side for shared ``@`` / ``.on(...)`` binding.
    __torq_bind_target__ = True

    def __init__(self, sample_rate=48000):
        if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or sample_rate <= 0:
            raise ValueError("sample rate must be a positive integer")
        self.sample_rate = sample_rate
        self._vm = _vm.VM()
        self._shreds = {}
        self._running = False

    def __enter__(self):
        self._scope = clock_scope(self)
        return self._scope.__enter__()

    def __exit__(self, exc_type, exc, tb):
        return self._scope.__exit__(exc_type, exc, tb)

    @property
    def now(self):
        return Time(Fraction(self._vm.now_samples(), self.sample_rate))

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
        """Start a shred; returns a VM shred id (``int``).

        Inside a live shred, ``yield`` / ``await`` of a sporkable is the same
        sugar as ``Clock`` and resumes with that id (mirrors ``spork``'s return).
        """
        obj = _unwrap(obj)
        if inspect.iscoroutinefunction(obj):
            return self._spork_async(obj())
        if inspect.iscoroutine(obj):
            return self._spork_async(obj)
        gen = _as_generator(obj)
        shred_id = self._vm.spork()
        self._shreds[shred_id] = ("gen", gen, None)
        return shred_id

    def _spork_async(self, coro):
        shred_id = self._vm.spork()
        self._shreds[shred_id] = ("async", coro, None)
        return shred_id

    def _spork_sugar(self, value):
        if isinstance(value, Dur):
            return None
        if not _is_sporkable(value):
            return None
        return self.spork(value)

    def run(self, until=None):
        if self._running:
            raise TypeError("cannot run the clock from a shred")
        until_samples = None
        if until is not None:
            if not isinstance(until, Time):
                raise TypeError("cannot run until a non-time")
            until_samples = self._time_samples(until)
            if until_samples < self._vm.now_samples():
                raise TypeError("cannot run until a time before now")
        self._drive(until_samples)

    def advance(self, dur):
        if self._running:
            raise TypeError("cannot advance from a shred on the native clock; yield or await a dur")
        if not isinstance(dur, Dur):
            raise TypeError("cannot advance by a non-dur")
        if dur.seconds < 0:
            raise TypeError("cannot advance by a negative duration")
        target = self._vm.now_samples() + self._dur_samples(dur)
        self._drive(target)

    def _drive(self, until_samples):
        token = push_clock(self)
        try:
            while True:
                item = self._vm.pop() if until_samples is None else self._vm.pop(until_samples)
                if item is None:
                    return
                shred_id, now_samples = item
                if now_samples != self._vm.now_samples():
                    raise RuntimeError("native now drifted from the popped wake")
                kind, handle, pending_send = self._shreds[shred_id]
                self._running = True
                try:
                    while True:
                        try:
                            send_val = pending_send
                            pending_send = None
                            self._shreds[shred_id] = (kind, handle, None)
                            value = handle.send(send_val)
                        except StopIteration:
                            break
                        child = self._spork_sugar(value)
                        if child is not None:
                            pending_send = child
                            self._shreds[shred_id] = (kind, handle, pending_send)
                            continue
                        if not isinstance(value, Dur):
                            raise TypeError(
                                "async shreds may only await (~dur) (Wait) or a "
                                "sporkable (@shred wrapper); "
                                f"got {type(value).__name__}"
                                if kind == "async"
                                else (
                                    "cannot yield a non-dur (yield Dur/~d to wait, "
                                    "or a generator/coroutine/@shred sporkable to spork)"
                                )
                            )
                        if value.seconds < 0:
                            raise TypeError("cannot advance by a negative duration")
                        self._vm.yield_dur(shred_id, self._dur_samples(value))
                        break
                finally:
                    self._running = False
        finally:
            reset_clock(token)

    def _dur_samples(self, dur):
        count = dur.seconds * self.sample_rate
        if count.denominator != 1:
            raise TypeError("cannot advance by a duration that is not an integer number of samples")
        return count.numerator

    def _time_samples(self, instant):
        count = instant.seconds * self.sample_rate
        if count.denominator != 1:
            raise TypeError("cannot run until a time that is not an integer number of samples")
        return count.numerator

    def __repr__(self):
        return f"NativeClock(now={self.now}, sample_rate={self.sample_rate})"
