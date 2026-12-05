
import board
import adafruit_vl53l4cd
import config


class Hardware:

    def __init__(self):

        # Shared STEMMA QT I2C bus
        self.i2c = board.STEMMA_I2C()

        # Initialize and stop all motor outputs before sensor initialization.
        self.motors = []
        self.mixer_motor = None
        self.pump_motor = None
        self.auger_motor = None
        self.ina = None
        if (config.MIXER_ENABLED or config.TIMED_FEED_TEST_ENABLED
                or config.PUMP_ENABLED or config.AUGER_ENABLED or config.FEEDING_ENABLED):
            from adafruit_motorkit import MotorKit
            from adafruit_ina219 import INA219

            self.motor_kit = MotorKit(
                i2c=self.i2c, address=config.MOTOR_I2C_ADDRESS
            )
            for name in ("motor1", "motor2", "motor3", "motor4"):
                motor = getattr(self.motor_kit, name)
                self.motors.append(motor)
                motor.throttle = None
            # Physical channels: M1 mixer, M2 pump, M3 auger.
            self.mixer_motor = self.motors[0]
            self.pump_motor = self.motors[1]
            self.auger_motor = self.motors[2]
            self.ina = INA219(self.i2c, addr=config.INA219_I2C_ADDRESS)
            self.ina.set_calibration_32V_2A()
            print("# Motor FeatherWing and INA219 initialized")
            print("# Motor channels: M1 mixer, M2 pump, M3 auger")

        print("# Auger: two-wire DC motor; no encoder")

        self.load_adc = None
        if config.LOAD_CELL_ENABLED:
            try:
                from cedargrove_nau7802 import NAU7802
                adc = NAU7802(self.i2c, address=config.LOAD_CELL_I2C_ADDRESS, active_channels=1)
                adc.gain = config.LOAD_CELL_GAIN
                adc.poll_rate = config.LOAD_CELL_RATE_SPS
                # Startup only, all motor outputs stopped. Library calibration can block.
                if not adc.calibrate("INTERNAL"):
                    raise RuntimeError("NAU7802 internal calibration failed")
                self.load_adc = adc
                print("# NAU7802 initialized at 0x2A")
            except Exception as error:
                print("# Load cell unavailable:", error)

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

    def stop_motors(self):
        """Try each motor even if an earlier stop command failed."""
        failed = []
        for index, motor in enumerate(self.motors):
            try:
                motor.throttle = None
            except Exception:
                failed.append(index + 1)
        if failed:
            print("# CUT MOTOR POWER NOW: stop failed M", failed)
            raise RuntimeError("Motor stop failed")
