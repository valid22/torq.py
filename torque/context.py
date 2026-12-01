"""Context-local current clock.

``with clock:`` and the driver push/pop the same ``ContextVar``. Nested
clocks stack. Module-level ``spork``, ``now``, ``wait``, and ``until`` read
whatever is current.
"""

from contextvars import ContextVar

_current_clock: ContextVar = ContextVar("torque_current_clock", default=None)


def current_clock():
    clock = _current_clock.get()
    if clock is None:
        raise RuntimeError("no current clock; enter `with clock:` or call clock.run / clock.advance")
    return clock


def push_clock(clock):
    """Set ``clock`` as current. Returns a token for ``reset_clock``."""
    return _current_clock.set(clock)


def reset_clock(token):
    _current_clock.reset(token)


class clock_scope:
    """Push ``clock`` for a ``with`` block. Used by Clock/NativeClock ``__enter__``."""

    __slots__ = ("_clock", "_token")

    def __init__(self, clock):
        self._clock = clock
        self._token = None

    def __enter__(self):
        self._token = push_clock(self._clock)
        return self._clock

    def __exit__(self, exc_type, exc, tb):
        reset_clock(self._token)
        self._token = None
        return False
