
import math
import config


class CycleManager:

    def __init__(self, state, fermentation):

        self.state = state
        self.fermentation = fermentation

        self.cycle_counter = 0
        self.start_time = None
        self.last_seen = None

        self.active = False
        self.feeding = False

        # Current fermentation cycle
        self.history = []

        # Previous fermentation cycle
        self.last_profile = []
        self.last_summary = None

        print("# Cycle manager initialized")


    # ==========================================
    # FEEDING EVENTS
    # ==========================================

    def feeding_started(self, now):

        if self.feeding:
            return

        # Save the previous cycle
        if self.active:
            self.close_cycle(now)

        self.feeding = True

        self.state.cycle_status = "FEEDING"
        self.state.cycle_id = None
        self.state.cycle_elapsed_s = None
        self.state.cycle_profile_bins = 0
        self.state.cycle_profile_truncated = False

        self.fermentation.feeding_started()

        print("# EVENT,FEEDING_STARTED")


    def feeding_finished(self, now):

        if not self.feeding:
            print("# Start feeding with F first")
            return

        self.feeding = False

        self.fermentation.feeding_finished(now)

        self.start_cycle(now)

        print("# EVENT,FEEDING_FINISHED")


    # ==========================================
    # START NEW CYCLE
    # ==========================================

    def start_cycle(self, now):

        self.cycle_counter += 1

        self.start_time = now
        self.last_seen = None
        self.history = []

        self.active = True

        self.state.cycle_id = self.cycle_counter
        self.state.cycle_status = "SETTLING"
        self.state.cycle_elapsed_s = 0

        self.state.cycle_profile_bins = 0
        self.state.cycle_profile_truncated = False

        print("# CYCLE_START,{}".format(
            self.cycle_counter
        ))


    # ==========================================
    # RECORD MEASUREMENTS
    # ==========================================

    def update(self):

        if not self.active:
            return

        timestamp = self.state.last_tof_update

        if timestamp is None:
            return

        if timestamp < self.start_time:
            return

        # Prevent duplicate measurements
        if self.last_seen is not None:
            if timestamp <= self.last_seen:
                return

        self.last_seen = timestamp

        elapsed = timestamp - self.start_time

        self.state.cycle_elapsed_s = elapsed

        # Limit memory usage
        if (
            elapsed >= config.CYCLE_MAX_DURATION
            or len(self.history) >= config.CYCLE_MAX_RECORDS
        ):

            if not self.state.cycle_profile_truncated:
                print("# Cycle recording limit reached")

            self.state.cycle_profile_truncated = True
            self.state.cycle_status = "LIMIT_REACHED"

            return

        # Wait for the fermentation baseline
        if self.state.initial_height_mm is None:
            return

        self.state.cycle_status = "RECORDING"

        # Ignore invalid measurements
        if not self.state.tof_valid:
            return

        height = self.state.height_mm

        if height is None or not math.isfinite(height):
            return

        # Store elapsed time and measured height
        self.history.append((elapsed, height))

        self.state.cycle_profile_bins = len(
            self.history
        )


    # ==========================================
    # COMPLETE FERMENTATION CYCLE
    # ==========================================

    def close_cycle(self, now):

        if not self.active:
            return

        duration = now - self.start_time

        # Preserve the completed cycle
        self.last_profile = self.history

        self.last_summary = {
            "cycle_id": self.state.cycle_id,
            "duration_s": duration,
            "initial_height_mm":
                self.state.initial_height_mm,
            "peak_height_mm":
                self.state.peak_height_mm,
            "measurements": len(self.history),
            "truncated":
                self.state.cycle_profile_truncated
        }

        self.active = False
        self.history = []

        self.state.cycle_status = "CLOSED"

        print("# CYCLE_END,{},{:.1f},{}".format(
            self.last_summary["cycle_id"],
            duration,
            self.last_summary["measurements"]
        ))


    # ==========================================
    # PRINT FERMENTATION PROFILE
    # ==========================================

    def print_profile(self):

        if self.active:

            profile = self.history
            cycle_id = self.state.cycle_id
            baseline = self.state.initial_height_mm

        elif self.last_summary is not None:

            profile = self.last_profile
            cycle_id = self.last_summary["cycle_id"]
            baseline = self.last_summary["initial_height_mm"]

        else:

            print("# No fermentation profile available")
            return

        print(
            "# PROFILE_HEADER,"
            "cycle_id,"
            "elapsed_s,"
            "height_mm,"
            "rise_pct"
        )

        for elapsed, height in profile:

            rise_pct = ""

            if baseline is not None and baseline > 0:

                rise_pct = "{:.2f}".format(
                    100.0 * (height - baseline) / baseline
                )

            print("# PROFILE_DUMP,{},{:.1f},{:.2f},{}".format(
                cycle_id,
                elapsed,
                height,
                rise_pct
            ))

        print("# PROFILE_END")
