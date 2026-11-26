
import math
import config


class Fermentation:

    def __init__(self, state):

        self.state = state

        # Rolling history of (timestamp, height)
        self.history = []

        self.last_seen = None

        # Feeding cycle management
        self.feeding = False
        self.settle_until = None

        # Validate configuration
        if not (
            0 < config.GROWTH_MIN_DURATION
            <= config.GROWTH_WINDOW
        ):
            raise ValueError("Invalid growth window")

        if config.GROWTH_MIN_SAMPLES < 2:
            raise ValueError("Invalid sample count")


    # ==========================================
    # RESET ANALYSIS
    # ==========================================

    def reset_analysis(self):

        self.history = []
        self.last_seen = None

        # Reset height metrics
        self.state.initial_height_mm = None
        self.state.peak_height_mm = None
        self.state.rise_mm = None
        self.state.rise_pct = None

        # Reset regression metrics
        self.clear_regression()

        # Reset future peak prediction
        self.state.predicted_peak_time = None

        # Reset history metrics
        self.state.growth_sample_count = 0
        self.state.growth_window_s = 0


    def clear_regression(self):
        """Invalidate all regression outputs."""

        self.state.growth_rate_mm_hr = None
        self.state.predicted_height_mm = None
        self.state.regression_rmse_mm = None
        self.state.regression_height_mm = None


    # ==========================================
    # FEEDING CYCLE MANAGEMENT
    # ==========================================

    def feeding_started(self):
        """Call immediately before feeding begins."""

        self.feeding = True
        self.settle_until = None

        self.reset_analysis()

        self.state.last_feed_time = None
        self.state.fermentation_phase = "FEEDING"

        print("# Feeding started")


    def feeding_finished(self, now):
        """Call after feeding and mixing are complete."""

        self.reset_analysis()

        self.feeding = False

        self.state.last_feed_time = now

        self.settle_until = (
            now + config.FEED_SETTLING_TIME
        )

        self.state.fermentation_phase = "SETTLING"

        print("# Feeding complete")


    # ==========================================
    # MEASUREMENT PROCESSING
    # ==========================================

    def update(self):
        """Process a newly completed ToF measurement."""

        timestamp = self.state.last_tof_update

        if timestamp is None:
            return

        # Prevent duplicate measurements
        if self.last_seen is not None:

            if timestamp <= self.last_seen:
                return

        self.last_seen = timestamp

        # Invalidate previous regression results
        self.clear_regression()

        # Do not analyze during feeding
        if self.feeding:
            return

        # Wait for starter to settle after feeding
        if self.settle_until is not None:

            if timestamp < self.settle_until:
                return

        # Reject invalid sensor measurements
        if not self.state.tof_valid:
            return

        height = self.state.height_mm

        if height is None:
            return

        if not math.isfinite(height):
            return

        # Establish baseline after a known feeding
        if self.settle_until is not None:

            self.state.initial_height_mm = height
            self.settle_until = None

            self.state.fermentation_phase = (
                "MONITORING"
            )

            print(
                "# New fermentation baseline:",
                height
            )

        # Clear history after a long measurement gap
        if self.history:

            gap = (
                timestamp - self.history[-1][0]
            )

            if gap > config.GROWTH_MAX_GAP:

                self.history = []

                print("# Growth history reset: data gap")

        # Store new height measurement
        self.history.append(
            (timestamp, height)
        )

        # Remove measurements outside rolling window
        self.trim_history(timestamp)

        # Update height metrics
        self.update_height_metrics(height)

        # Update history information
        self.state.growth_sample_count = len(
            self.history
        )

        self.state.growth_window_s = (
            self.history[-1][0]
            - self.history[0][0]
        )

        # Calculate rolling linear regression
        self.state.growth_rate_mm_hr = (
            self.calculate_growth_rate()
        )


    # ==========================================
    # ROLLING HISTORY MANAGEMENT
    # ==========================================

    def trim_history(self, now):
        """Remove measurements outside the growth window."""

        cutoff = now - config.GROWTH_WINDOW

        while self.history:

            if self.history[0][0] >= cutoff:
                break

            self.history.pop(0)


    # ==========================================
    # HEIGHT ANALYSIS
    # ==========================================

    def update_height_metrics(self, height):
        """Calculate peak height and relative rise."""

        baseline = self.state.initial_height_mm

        # Track maximum observed height
        if self.state.peak_height_mm is None:

            self.state.peak_height_mm = height

        elif height > self.state.peak_height_mm:

            self.state.peak_height_mm = height

        # Relative rise requires a known baseline
        if baseline is None:
            return

        # Absolute rise since feeding
        self.state.rise_mm = height - baseline

        # Percentage rise since feeding
        if baseline > 0:

            self.state.rise_pct = (
                self.state.rise_mm / baseline
            ) * 100.0


    # ==========================================
    # ROLLING LINEAR REGRESSION
    # ==========================================

    def calculate_growth_rate(self):
        """
        Fit a linear regression to recent height data.

        Returns:
            Growth rate in mm/hour.

        Also calculates:
            Current fitted height.
            Future predicted height.
            Root mean square error (RMSE).
        """

        self.clear_regression()

        n = len(self.history)

        # Verify sufficient measurements
        if n < config.GROWTH_MIN_SAMPLES:
            return None

        first_time = self.history[0][0]
        last_time = self.history[-1][0]

        duration = last_time - first_time

        # Verify sufficient observation time
        if duration < config.GROWTH_MIN_DURATION:
            return None

        # --------------------------------------
        # CALCULATE MEANS
        # --------------------------------------

        sum_x = 0.0
        sum_y = 0.0

        for timestamp, height in self.history:

            # Convert relative time to hours
            x = (
                timestamp - first_time
            ) / 3600.0

            sum_x += x
            sum_y += height

        mean_x = sum_x / n
        mean_y = sum_y / n

        # --------------------------------------
        # CALCULATE REGRESSION SLOPE
        # --------------------------------------

        numerator = 0.0
        denominator = 0.0

        for timestamp, height in self.history:

            x = (
                timestamp - first_time
            ) / 3600.0

            dx = x - mean_x
            dy = height - mean_y

            numerator += dx * dy
            denominator += dx * dx

        # Prevent division by zero
        if denominator <= 0:
            return None

        # Growth rate in mm/hour
        slope = numerator / denominator

        # Regression intercept
        intercept = mean_y - slope * mean_x

        # --------------------------------------
        # CURRENT FITTED HEIGHT
        # --------------------------------------

        current_time_hr = duration / 3600.0

        fitted_height = (
            slope * current_time_hr
            + intercept
        )

        self.state.regression_height_mm = (
            fitted_height
        )

        # --------------------------------------
        # FUTURE HEIGHT PREDICTION
        # --------------------------------------

        prediction_hours = (
            config.GROWTH_PREDICTION_HORIZON
            / 3600.0
        )

        future_time = (
            current_time_hr + prediction_hours
        )

        predicted_height = (
            slope * future_time
            + intercept
        )

        self.state.predicted_height_mm = (
            predicted_height
        )

        # --------------------------------------
        # REGRESSION ERROR (RMSE)
        # --------------------------------------

        squared_error = 0.0

        for timestamp, height in self.history:

            x = (
                timestamp - first_time
            ) / 3600.0

            estimated_height = (
                slope * x + intercept
            )

            error = height - estimated_height

            squared_error += error * error

        rmse = math.sqrt(squared_error / n)

        self.state.regression_rmse_mm = rmse

        # Return growth rate in mm/hour
        return slope
