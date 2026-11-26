
import board
import adafruit_vl53l4cd
import config


class Hardware:

    def __init__(self):

        # Shared STEMMA QT I2C bus
        self.i2c = board.STEMMA_I2C()

        # Initialize VL53L4CD ToF sensor
        self.tof = adafruit_vl53l4cd.VL53L4CD(
            self.i2c,
            address=config.TOF_I2C_ADDRESS
        )

        # Configure sensor
        self.tof.inter_measurement = (
            config.TOF_INTER_MEASUREMENT
        )

        self.tof.timing_budget = (
            config.TOF_TIMING_BUDGET
        )

        # Start continuous ranging
        self.tof.start_ranging()

        # Initialize built-in TFT
        self.display = board.DISPLAY

        print("# VL53L4CD initialized")
        print("# Timing budget:", self.tof.timing_budget)
        print("# TFT width:", self.display.width)
        print("# TFT height:", self.display.height)
