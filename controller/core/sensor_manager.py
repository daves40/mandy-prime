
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

    def cancel_batch(self, now):
        """Discard partial samples, retain the last completed measurement."""
        self.tof.sampling = False
        self.tof.samples = []
        self.tof.samples_taken = 0
        self.tof.discard_pending = True
        self.state.tof_sampling = False
        self.state.tof_samples_taken = 0
        # Restart the interrupted batch when the higher-priority job ends.
        self.tof_timer.next_run = now
        self.state.next_tof_update = now

    def update_tof(self, now):
        s = self.state
        if (s.motor_running or s.feeding_active or s.dispense_preparing
                or s.scale_capture is not None or s.mode in ('STANDBY', 'RESUMING', 'STOPPED')):
            if self.tof.sampling:
                self.cancel_batch(now)
            return False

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
