
from core.system_state import SystemState
from services.fermentation import Fermentation

import config


def test_growth_rate(expected_rate):

    state = SystemState()
    fermentation = Fermentation(state)

    initial_height = 40.0

    # Generate synthetic measurements
    # every minute for 30 minutes
    for minute in range(31):

        elapsed = minute * 60

        height = (
            initial_height
            + expected_rate * elapsed / 3600.0
        )

        state.height_mm = height
        state.tof_valid = True
        state.last_tof_update = elapsed

        fermentation.update()

    measured_rate = state.growth_rate_mm_hr

    expected_prediction = (
        state.height_mm
        + expected_rate
        * config.GROWTH_PREDICTION_HORIZON
        / 3600.0
    )

    print("Expected rate:", expected_rate)
    print("Calculated rate:", measured_rate)
    print("Current height:", state.height_mm)
    print("Predicted height:", state.predicted_height_mm)
    print("RMSE:", state.regression_rmse_mm)

    assert measured_rate is not None
    assert abs(measured_rate - expected_rate) < 0.001

    assert abs(
        state.predicted_height_mm - expected_prediction
    ) < 0.001

    assert state.regression_rmse_mm < 0.001

    print("PASS\n")


test_growth_rate(6.0)
test_growth_rate(0.0)
test_growth_rate(-6.0)

print("All fermentation tests passed.")
