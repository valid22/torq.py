"""Time and Dur. Rational seconds, no wall clock."""

import math
from fractions import Fraction

_NUMBER = (int, float, Fraction)


def _format(value: Fraction) -> str:
    if value.denominator == 1:
        return str(value.numerator)
    return f"{value.numerator}/{value.denominator}"


def _as_fraction(value, what: str) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, _NUMBER):
        raise TypeError(f"cannot {what} with {type(value).__name__}")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("duration must be finite")
    return Fraction(value)


class Time:
    """An instant on a clock's logical timeline, as rational seconds."""

    __slots__ = ("_seconds",)

    def __init__(self, seconds=0):
        if isinstance(seconds, Time):
            seconds = seconds._seconds
        elif isinstance(seconds, Dur):
            raise TypeError("cannot construct a time from a dur")
        self._seconds = _as_fraction(seconds, "construct a time")

    @property
    def seconds(self) -> Fraction:
        return self._seconds

    def __add__(self, other):
        if isinstance(other, Dur):
            return Time(self._seconds + other._seconds)
        if isinstance(other, Time):
            raise TypeError("cannot add time and time")
        raise TypeError("cannot add time and number")

    def __radd__(self, other):
        return self.__add__(other)

    def __xor__(self, other):
        """``t ^ d`` is ``t + d``. A short way to write a wake time."""
        if isinstance(other, Dur):
            return Time(self._seconds + other._seconds)
        raise TypeError("cannot xor time and non-dur")

    def __rxor__(self, other):
        raise TypeError("cannot xor non-time and time")

    def __sub__(self, other):
        if isinstance(other, Time):
            return Dur(self._seconds - other._seconds)
        if isinstance(other, Dur):
            return Time(self._seconds - other._seconds)
        raise TypeError("cannot subtract time and number")

    def __mul__(self, other):
        raise TypeError("cannot multiply time and number")

    def __rmul__(self, other):
        raise TypeError("cannot multiply time and number")

    def __truediv__(self, other):
        raise TypeError("cannot divide time and number")

    def __eq__(self, other):
        if isinstance(other, Time):
            return self._seconds == other._seconds
        if isinstance(other, Dur):
            raise TypeError("cannot compare time and dur")
        return NotImplemented

    def __lt__(self, other):
        if isinstance(other, Time):
            return self._seconds < other._seconds
        if isinstance(other, Dur):
            raise TypeError("cannot compare time and dur")
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, Time):
            return self._seconds <= other._seconds
        if isinstance(other, Dur):
            raise TypeError("cannot compare time and dur")
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, Time):
            return self._seconds > other._seconds
        if isinstance(other, Dur):
            raise TypeError("cannot compare time and dur")
        return NotImplemented

    def __ge__(self, other):
        if isinstance(other, Time):
            return self._seconds >= other._seconds
        if isinstance(other, Dur):
            raise TypeError("cannot compare time and dur")
        return NotImplemented

    def __hash__(self):
        return hash((Time, self._seconds))

    def __repr__(self):
        return f"Time({_format(self._seconds)})"


class Dur:
    """A logical duration, as rational seconds. Not an instant."""

    __slots__ = ("_seconds",)

    def __init__(self, seconds=0):
        if isinstance(seconds, Dur):
            seconds = seconds._seconds
        elif isinstance(seconds, Time):
            raise TypeError("cannot construct a dur from a time")
        self._seconds = _as_fraction(seconds, "construct a dur")

    @property
    def seconds(self) -> Fraction:
        return self._seconds

    def __add__(self, other):
        if isinstance(other, Dur):
            return Dur(self._seconds + other._seconds)
        if isinstance(other, Time):
            return Time(other._seconds + self._seconds)
        raise TypeError("cannot add dur and number")

    def __radd__(self, other):
        return self.__add__(other)

    def __sub__(self, other):
        if isinstance(other, Dur):
            return Dur(self._seconds - other._seconds)
        if isinstance(other, Time):
            raise TypeError("cannot subtract dur and time")
        raise TypeError("cannot subtract dur and number")

    def __rsub__(self, other):
        if isinstance(other, Dur):
            return Dur(other._seconds - self._seconds)
        return NotImplemented

    def __mul__(self, other):
        if isinstance(other, (Time, Dur)):
            raise TypeError("cannot multiply dur and time" if isinstance(other, Time) else "cannot multiply dur and dur")
        try:
            factor = _as_fraction(other, "multiply dur and number")
        except TypeError:
            raise TypeError("cannot multiply dur and number") from None
        return Dur(self._seconds * factor)

    def __rmul__(self, other):
        return self.__mul__(other)

    def __truediv__(self, other):
        if isinstance(other, Dur):
            if other._seconds == 0:
                raise ZeroDivisionError("division by zero duration")
            return self._seconds / other._seconds
        try:
            divisor = _as_fraction(other, "divide dur and number")
        except TypeError:
            raise TypeError("cannot divide dur and number") from None
        if divisor == 0:
            raise ZeroDivisionError("division by zero")
        return Dur(self._seconds / divisor)

    def __rtruediv__(self, other):
        raise TypeError("cannot divide number and dur")

    def __neg__(self):
        return Dur(-self._seconds)

    def __invert__(self):
        """``~d`` is a wait token for ``yield ~d``.

        ``__invert__`` cannot inject a ``yield`` into the caller. The shred
        still writes ``yield``; the tilde only marks the duration as a wait.
        """
        return Wait(self._seconds)

    def __eq__(self, other):
        if isinstance(other, Dur):
            return self._seconds == other._seconds
        if isinstance(other, Time):
            raise TypeError("cannot compare dur and time")
        return NotImplemented

    def __lt__(self, other):
        if isinstance(other, Dur):
            return self._seconds < other._seconds
        if isinstance(other, Time):
            raise TypeError("cannot compare dur and time")
        return NotImplemented

    def __le__(self, other):
        if isinstance(other, Dur):
            return self._seconds <= other._seconds
        if isinstance(other, Time):
            raise TypeError("cannot compare dur and time")
        return NotImplemented

    def __gt__(self, other):
        if isinstance(other, Dur):
            return self._seconds > other._seconds
        if isinstance(other, Time):
            raise TypeError("cannot compare dur and time")
        return NotImplemented

    def __ge__(self, other):
        if isinstance(other, Dur):
            return self._seconds >= other._seconds
        if isinstance(other, Time):
            raise TypeError("cannot compare dur and time")
        return NotImplemented

    def __hash__(self):
        return hash((Dur, self._seconds))

    def __repr__(self):
        return f"Dur({_format(self._seconds)})"


class Wait(Dur):
    """A duration meant to be waited. Produced by ``~dur``.

    ``Wait`` is a ``Dur``, so generator shreds can ``yield ~second``. It is also
    awaitable: ``await (~second)`` yields this duration to Torque's logical
    runner (not asyncio). ``~d`` alone never suspends; the shred must
    ``yield`` or ``await``.
    """

    def __invert__(self):
        return self

    def __await__(self):
        # The logical runner receives this Wait via coro.send and schedules
        # wake at now + dur. Plain Dur is not awaitable on purpose.
        yield self

    def __repr__(self):
        return f"~{Dur.__repr__(self)}"


second = Dur(1)
ms = second / 1000
minute = 60 * second
# One sample at the default clock rate. A clock at another rate has its own samp.
samp = second / 48000
