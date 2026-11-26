
import time
import config

from core.scheduler import PeriodicTimer
from controllers.tof_controller import ToFController


class SensorManager:

    def __init__(self, hardware, state, now):

        self.state = state

        # Initialize sensor controllers
        self.tof = ToFController(hardware.tof)

        # Initialize sensor timers
        self.tof_timer = PeriodicTimer(
            config.TOF_INTERVAL,
            now
        )

    def update(self, now):

        return self.update_tof(now)

    def update_tof(self, now):

        # Start a new measurement cycle
        if (
            self.tof_timer.ready(now)
            and not self.tof.sampling
        ):

            self.tof.start_sampling(now)
            self.tof_timer.advance(now)

        # Progress the current measurement cycle
        measurement = self.tof.update(now)

        # Update sampling status
        self.state.tof_sampling = self.tof.sampling

        self.state.tof_samples_taken = (
            self.tof.samples_taken
        )

        self.state.next_tof_update = (
            self.tof_timer.next_run
        )

        # No completed measurement yet
        if measurement is None:
            return False

        # Update shared system state
        self.state.tof_valid = measurement["valid"]

        self.state.distance_mm = (
            measurement["distance_mm"]
        )

        self.state.height_mm = (
            measurement["height_mm"]
        )

        self.state.tof_sample_count = (
            measurement["sample_count"]
        )

        self.state.last_tof_update = time.monotonic()

        return True
