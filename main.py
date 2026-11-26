
import time
import config

from controllers.tof_controller import ToFController
from controllers.display_controller import DisplayController


def main():

    # Initialize controllers
    tof = ToFController()
    display = DisplayController()

    # Initialize measurement timer
    start_time = time.monotonic()
    next_measurement = start_time

    last_countdown = None

    print("Sourdough monitoring system initialized")
    print("elapsed_s,distance_mm,height_mm,valid_samples")

    while True:

        current_time = time.monotonic()

        # Check whether a measurement is due
        if current_time >= next_measurement:

            display.show_sampling()

            # Collect measurements
            measurement = tof.measure()

            # Update TFT
            display.update_measurement(measurement)

            # Calculate elapsed time
            elapsed_time = current_time - start_time

            # Print measurement to serial terminal
            if measurement["valid"]:

                print("{:.1f},{:.2f},{:.2f},{}".format(
                    elapsed_time,
                    measurement["distance"],
                    measurement["height"],
                    measurement["sample_count"]
                ))

            else:

                print("{:.1f},,,{}".format(
                    elapsed_time,
                    measurement["sample_count"]
                ))

            # Schedule next measurement
            next_measurement += config.MEASUREMENT_INTERVAL

            # Skip missed measurement intervals
            while next_measurement <= time.monotonic():
                next_measurement += config.MEASUREMENT_INTERVAL

        # Calculate countdown
        remaining = max(
            0,
            int(next_measurement - time.monotonic())
        )

        # Update only when the countdown changes
        if remaining != last_countdown:

            display.update_countdown(remaining)
            last_countdown = remaining

        time.sleep(config.DISPLAY_REFRESH_INTERVAL)
