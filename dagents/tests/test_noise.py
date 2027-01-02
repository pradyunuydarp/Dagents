"""The secret key behind the Guard's noise."""

from __future__ import annotations

import statistics
import unittest

from dagents.common.application.noise import NoiseKey

KEY = NoiseKey(b"k" * 32)


class NoiseKeyTests(unittest.TestCase):
    def test_the_same_request_gets_the_same_noise_and_another_key_different_noise(self) -> None:
        self.assertEqual(KEY.add(1.0, 0.5, "r:f:0"), NoiseKey(b"k" * 32).add(1.0, 0.5, "r:f:0"))
        self.assertNotEqual(KEY.add(1.0, 0.5, "r:f:0"), NoiseKey.generate().add(1.0, 0.5, "r:f:0"))
        self.assertNotEqual(KEY.add(1.0, 0.5, "r:f:0"), KEY.add(1.0, 0.5, "r:f:1"))

    def test_the_difference_between_two_answers_does_not_reveal_the_difference_in_value(self) -> None:
        self.assertNotAlmostEqual(1.0, KEY.add(2.0, 0.5, "r") - KEY.add(1.0, 0.5, "r"), places=6)
        # Two scales on one value would otherwise give away the draw.
        small, large = KEY.add(1.0, 0.5, "r") - 1.0, KEY.add(1.0, 1.0, "r") - 1.0
        self.assertNotAlmostEqual(2.0, large / small, places=6)

    def test_the_noise_has_the_mean_and_spread_it_was_asked_for(self) -> None:
        draws = [KEY.add(0.0, 0.5, f"draw:{number}") for number in range(20_000)]
        self.assertLess(abs(statistics.fmean(draws)), 0.02)
        self.assertLess(abs(statistics.pstdev(draws) - 0.5), 0.02)
        within_one = sum(abs(draw) < 0.5 for draw in draws) / len(draws)
        self.assertLess(abs(within_one - 0.6827), 0.02)

    def test_a_short_secret_is_refused_and_no_message_or_repr_shows_one(self) -> None:
        self.assertIsNone(NoiseKey.from_setting("X_NOISE_SECRET", None))
        with self.assertRaises(ValueError) as raised:
            NoiseKey.from_setting("X_NOISE_SECRET", "hunter2")
        self.assertIn("X_NOISE_SECRET", str(raised.exception))
        self.assertNotIn("hunter2", str(raised.exception))
        self.assertNotIn("k" * 8, repr(KEY))


if __name__ == "__main__":
    unittest.main()
