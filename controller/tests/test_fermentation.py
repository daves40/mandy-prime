"""Desktop regression tests using the configured minimum observation duration."""
import unittest
import config
from core.system_state import SystemState
from services.fermentation import Fermentation


class TestFermentation(unittest.TestCase):
    def check_growth(self, rate):
        state = SystemState()
        fermentation = Fermentation(state)
        duration = config.GROWTH_MIN_DURATION
        steps = max(config.GROWTH_MIN_SAMPLES, 60)
        for i in range(steps + 1):
            elapsed = duration * i / steps
            state.height_mm = 40.0 + rate * elapsed / 3600.0
            state.tof_valid = True
            state.last_tof_update = elapsed
            fermentation.update()
        self.assertAlmostEqual(state.growth_rate_mm_hr, rate, places=3)
        prediction = state.height_mm + rate * config.GROWTH_PREDICTION_HORIZON / 3600.0
        self.assertAlmostEqual(state.predicted_height_mm, prediction, places=3)
        self.assertLess(state.regression_rmse_mm, .001)

    def test_positive_growth(self):
        self.check_growth(6.0)

    def test_flat_growth(self):
        self.check_growth(0.0)

    def test_negative_growth(self):
        self.check_growth(-6.0)

    def test_insufficient_duration(self):
        state = SystemState()
        fermentation = Fermentation(state)
        for i in range(config.GROWTH_MIN_SAMPLES + 1):
            state.height_mm = 40.0 + i
            state.tof_valid = True
            state.last_tof_update = i * config.GROWTH_MIN_DURATION / (2 * config.GROWTH_MIN_SAMPLES)
            fermentation.update()
        self.assertIsNone(state.growth_rate_mm_hr)


if __name__ == '__main__':
    unittest.main()
