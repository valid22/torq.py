"""Type rules for Time and Dur — full public surface + error messages."""

import math
import unittest
from fractions import Fraction

from torq import Dur, Time, Wait, minute, ms, samp, second


class TypeRulesTest(unittest.TestCase):
    def test_legal_arithmetic(self):
        start = Time(0)
        later = start + second
        self.assertIsInstance(later, Time)
        self.assertIsInstance(second + start, Time)
        self.assertIsInstance(later - second, Time)
        self.assertIsInstance(later - start, Dur)
        self.assertEqual(later - start, second)
        self.assertIsInstance(second + ms, Dur)
        self.assertIsInstance(second - ms, Dur)
        self.assertIsInstance(2 * second, Dur)
        self.assertIsInstance(second * 2, Dur)
        self.assertIsInstance(second / 2, Dur)
        self.assertIsInstance(second / ms, Fraction)
        self.assertEqual(second / ms, 1000)
        self.assertEqual(minute, 60 * second)
        self.assertEqual(ms, second / 1000)
        self.assertEqual(samp, second / 48000)
        self.assertEqual(48000 * samp, second)

    def test_illegal_mixes_name_the_operation(self):
        start = Time(0)
        with self.assertRaisesRegex(TypeError, "add"):
            start + start
        with self.assertRaisesRegex(TypeError, "multiply"):
            start * 2
        with self.assertRaisesRegex(TypeError, "multiply"):
            2 * start
        with self.assertRaisesRegex(TypeError, "compare"):
            _ = start == second
        with self.assertRaisesRegex(TypeError, "compare"):
            _ = second == start
        with self.assertRaisesRegex(TypeError, "compare"):
            _ = start < second
        with self.assertRaisesRegex(TypeError, "compare"):
            _ = second > start
        with self.assertRaisesRegex(TypeError, "add"):
            second + 1

    def test_negative_duration_is_a_value_not_an_advance(self):
        self.assertEqual(ms - second, -(second - ms))
        self.assertLess(ms - second, second * 0)


class TimePublicSurfaceTest(unittest.TestCase):
    def test_construct_from_time_copy_and_reject_dur(self):
        t = Time(1.5)
        self.assertEqual(Time(t), t)
        self.assertEqual(t.seconds, Fraction(3, 2))
        with self.assertRaisesRegex(TypeError, "cannot construct a time from a dur"):
            Time(second)
        with self.assertRaisesRegex(TypeError, "cannot construct a time"):
            Time("now")
        with self.assertRaisesRegex(TypeError, "cannot construct a time"):
            Time(True)
        with self.assertRaisesRegex(ValueError, "duration must be finite"):
            Time(math.inf)

    def test_add_sub_xor_and_errors(self):
        t = Time(0)
        self.assertEqual(t + second, Time(1))
        self.assertEqual(1 * second + t, Time(1))  # Dur.__add__ with Time
        with self.assertRaisesRegex(TypeError, "cannot add time and number"):
            1 + t  # Time.__radd__ → __add__
        self.assertEqual(t ^ (2 * second), Time(2))
        with self.assertRaisesRegex(TypeError, "cannot add time and number"):
            t + 1
        with self.assertRaisesRegex(TypeError, "cannot xor time and non-dur"):
            t ^ 1
        with self.assertRaisesRegex(TypeError, "cannot xor non-time and time"):
            1 ^ t
        self.assertEqual(Time(2) - Time(1), second)
        self.assertEqual(Time(2) - second, Time(1))
        with self.assertRaisesRegex(TypeError, "cannot subtract time and number"):
            Time(1) - 1
        with self.assertRaisesRegex(TypeError, "cannot divide time and number"):
            Time(1) / 2

    def test_ordering_hash_repr(self):
        a, b = Time(1), Time(2)
        self.assertTrue(a < b)
        self.assertTrue(a <= b)
        self.assertTrue(b > a)
        self.assertTrue(b >= a)
        self.assertTrue(a <= a)
        self.assertTrue(a >= a)
        self.assertEqual({a, a}, {a})
        self.assertEqual(repr(Time(0)), "Time(0)")
        self.assertEqual(repr(Time(Fraction(1, 3))), "Time(1/3)")
        with self.assertRaisesRegex(TypeError, "cannot compare time and dur"):
            _ = a <= second
        with self.assertRaisesRegex(TypeError, "cannot compare time and dur"):
            _ = a >= second
        with self.assertRaisesRegex(TypeError, "cannot compare time and dur"):
            _ = a > second
        self.assertIs(a.__eq__(object()), NotImplemented)
        self.assertIs(a.__lt__(object()), NotImplemented)
        self.assertIs(a.__le__(object()), NotImplemented)
        self.assertIs(a.__gt__(object()), NotImplemented)
        self.assertIs(a.__ge__(object()), NotImplemented)


class DurPublicSurfaceTest(unittest.TestCase):
    def test_construct_from_dur_copy_and_reject_time(self):
        d = Dur(2)
        self.assertEqual(Dur(d), d)
        with self.assertRaisesRegex(TypeError, "cannot construct a dur from a time"):
            Dur(Time(1))
        with self.assertRaisesRegex(TypeError, "cannot construct a dur"):
            Dur("long")
        with self.assertRaisesRegex(ValueError, "duration must be finite"):
            Dur(float("nan"))

    def test_add_sub_mul_div_errors(self):
        self.assertEqual(second + Time(0), Time(1))
        self.assertEqual(second + second, 2 * second)
        with self.assertRaisesRegex(TypeError, "cannot add dur and number"):
            1 + second  # Dur.__radd__
        with self.assertRaisesRegex(TypeError, "cannot add dur and number"):
            second + 1
        self.assertEqual(second - ms, Dur(Fraction(999, 1000)))
        with self.assertRaisesRegex(TypeError, "cannot subtract dur and time"):
            second - Time(0)
        with self.assertRaisesRegex(TypeError, "cannot subtract dur and number"):
            second - 1
        self.assertEqual(Dur(3) - Dur(1), Dur(2))  # via rsub path Dur.__rsub__
        with self.assertRaisesRegex(TypeError, "cannot multiply dur and time"):
            second * Time(1)
        with self.assertRaisesRegex(TypeError, "cannot multiply dur and dur"):
            second * second
        with self.assertRaisesRegex(TypeError, "cannot multiply dur and number"):
            second * "x"
        with self.assertRaisesRegex(TypeError, "cannot divide dur and number"):
            second / "x"
        with self.assertRaisesRegex(ZeroDivisionError, "division by zero duration"):
            second / Dur(0)
        with self.assertRaisesRegex(ZeroDivisionError, "division by zero"):
            second / 0
        with self.assertRaisesRegex(TypeError, "cannot divide number and dur"):
            1 / second
        self.assertEqual(-second, Dur(-1))
        w = ~second
        self.assertIsInstance(w, Wait)
        self.assertIs(~w, w)  # Wait.__invert__ is idempotent
        # Dur.__rsub__ Dur branch: left subclass declines __sub__.
        class Weird(Dur):
            def __sub__(self, other):
                return NotImplemented

        self.assertEqual(Weird(3) - Dur(1), Dur(2))
        self.assertIs(Dur.__rsub__(second, object()), NotImplemented)

    def test_ordering_hash_repr_wait(self):
        self.assertTrue(ms < second)
        self.assertTrue(ms <= second)
        self.assertTrue(second > ms)
        self.assertTrue(second >= ms)
        with self.assertRaisesRegex(TypeError, "cannot compare dur and time"):
            _ = second < Time(1)
        with self.assertRaisesRegex(TypeError, "cannot compare dur and time"):
            _ = second <= Time(1)
        with self.assertRaisesRegex(TypeError, "cannot compare dur and time"):
            _ = second > Time(1)
        with self.assertRaisesRegex(TypeError, "cannot compare dur and time"):
            _ = second >= Time(1)
        self.assertEqual({second, Dur(1)}, {second})
        self.assertEqual(repr(Dur(2)), "Dur(2)")
        self.assertEqual(repr(Dur(Fraction(1, 4))), "Dur(1/4)")
        w = ~ms
        self.assertEqual(repr(w), "~Dur(1/1000)")
        self.assertIs(w.__eq__(object()), NotImplemented)
        self.assertIs(second.__lt__(object()), NotImplemented)
        self.assertIs(second.__le__(object()), NotImplemented)
        self.assertIs(second.__gt__(object()), NotImplemented)
        self.assertIs(second.__ge__(object()), NotImplemented)


if __name__ == "__main__":
    unittest.main()
