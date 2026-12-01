"""Type rules for Time and Dur."""

import unittest
from fractions import Fraction

from torque import Dur, Time, minute, ms, samp, second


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
