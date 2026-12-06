
import time
import config


class ToFController:

    def __init__(self, sensor):

        self.sensor = sensor

        self.samples = []
        self.samples_taken = 0

        self.sampling = False
        self.next_sample_time = 0
        self.sample_deadline = 0
        self.discard_pending = False

        if not (
            1 <= config.TOF_MIN_VALID_SAMPLES
            <= config.TOF_NUM_SAMPLES
        ):
            raise ValueError("Invalid sample configuration")


    def read_distance(self):
        """Read and acknowledge a new sensor measurement."""

        try:

            # Reject invalid sensor measurements
            if self.sensor.range_status != 0:
                return None

            # VL53L4CD returns centimeters
            distance_cm = self.sensor.distance
            if distance_cm is None:
                return None

            # Convert to millimeters
            distance_mm = distance_cm * 10.0

            return (
                distance_mm
                + config.TOF_CALIBRATION_OFFSET
            )

        finally:

            # Acknowledge measurement
            self.sensor.clear_interrupt()


    def is_valid(self, distance):
        """Check whether the distance is acceptable."""

        if distance is None:
            return False

        return (
            config.TOF_MIN_DISTANCE
            <= distance
            <= config.TOF_MAX_DISTANCE
        )


    def calculate_height(self, distance):
        """Convert distance to starter height."""

        return max(
            0.0,
            config.EMPTY_JAR_DISTANCE - distance
        )


    def start_sampling(self, now):
        """Initialize a new sampling cycle."""

        self.samples = []
        self.samples_taken = 0

        self.next_sample_time = now
        self.sample_deadline = now + config.TOF_TIMEOUT

        # Discard the first pending measurement so
        # the batch starts with fresh data.
        self.discard_pending = True

        self.sampling = True


    def update(self, now):
        """Progress sampling without waiting in a loop."""

        if not self.sampling:
            return None

        # Without a successfully discarded conversion, no fresh batch can
        # be established. Bound this failure instead of retrying 100 times.
        if self.discard_pending and now >= self.sample_deadline:
            print("# ToF initial conversion timeout")
            self.sampling = False
            return self.calculate_measurement()

        if now < self.next_sample_time:
            return None

        distance = None
        try:

            if self.sensor.data_ready:

                if self.discard_pending:

                    self.sensor.clear_interrupt()
                    self.discard_pending = False

                    self.sample_deadline = (
                        time.monotonic()
                        + config.TOF_TIMEOUT
                    )

                    return None

                distance = self.read_distance()

            elif now < self.sample_deadline:

                # No reading yet. Allow the other
                # system tasks to continue.
                return None

            else:

                print("# ToF measurement timeout")

        except (OSError, RuntimeError) as error:

            print("# ToF read error:", error)

        # A failed initial interrupt acknowledgement cannot establish a
        # fresh batch. Keep the original deadline; do not count it as a sample.
        if self.discard_pending:
            self.next_sample_time = time.monotonic() + config.TOF_SAMPLE_DELAY
            return None

        # Store the measurement if valid
        if self.is_valid(distance):

            self.samples.append(distance)

        # Count valid and invalid attempts
        self.samples_taken += 1

        # Schedule next individual sample
        self.next_sample_time = (
            time.monotonic()
            + config.TOF_SAMPLE_DELAY
        )

        self.sample_deadline = (
            self.next_sample_time
            + config.TOF_TIMEOUT
        )

        # Continue until all attempts are complete
        remaining = config.TOF_NUM_SAMPLES - self.samples_taken
        if remaining > 0 and len(self.samples) + remaining >= config.TOF_MIN_VALID_SAMPLES:
            return None

        # Finish measurement cycle
        self.sampling = False

        return self.calculate_measurement()


    def calculate_measurement(self):
        """Average the collected valid samples."""

        valid_count = len(self.samples)

        if valid_count < config.TOF_MIN_VALID_SAMPLES:

            return {
                "valid": False,
                "distance_mm": None,
                "height_mm": None,
                "sample_count": valid_count
            }

        average_distance = (
            sum(self.samples) / valid_count
        )

        height = self.calculate_height(
            average_distance
        )

        return {
            "valid": True,
            "distance_mm": average_distance,
            "height_mm": height,
            "sample_count": valid_count
        }
