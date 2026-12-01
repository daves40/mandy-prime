
import displayio
import terminalio
import config

from adafruit_display_text import label


class DisplayController:

    def __init__(self, display):

        self.display = display
        self.screen = displayio.Group()

        # Colors
        self.WHITE = 0xFFFFFF
        self.GREEN = 0x00FF88
        self.RED = 0xFF4444
        self.YELLOW = 0xFFCC00
        self.GRAY = 0xAAAAAA
        self.BLUE = 0x66BBFF
        self.ORANGE = 0xFFAA44

        # ======================================
        # DISPLAY LABELS
        # ======================================

        self.title = self.create_label(
            "STARTER HEIGHT", 5, 10
        )

        self.height = self.create_label(
            "--.- mm", 5, 30,
            color=self.GREEN,
            scale=2
        )

        self.env_temp = self.create_label("T: -- C", 133, 24, color=self.ORANGE)
        self.env_rh = self.create_label("RH: -- %", 133, 39, color=self.BLUE)

        self.distance = self.create_label(
            "Dist: -- mm", 5, 53
        )

        self.samples = self.create_label(
            "--/--", 148, 53
        )

        self.growth = self.create_label(
            "Rate: -- mm/h", 5, 71
        )

        self.prediction = self.create_label(
            "Pred: -- mm", 5, 88,
            color=self.BLUE
        )

        self.model_status = self.create_label(
            "Initializing...", 5, 105,
            color=self.YELLOW
        )

        self.status = self.create_label(
            "Next sample: --", 5, 122
        )

        # Separate motor screen, leaving fermentation labels unchanged.
        self.motor_screen = displayio.Group()
        self.motor_title = self.create_label("MIXER", 5, 14, scale=2, group=self.motor_screen)
        self.motor_line1 = self.create_label("", 5, 41, group=self.motor_screen)
        self.motor_line2 = self.create_label("", 5, 59, group=self.motor_screen)
        self.motor_line3 = self.create_label("", 5, 77, group=self.motor_screen)
        self.motor_line4 = self.create_label("", 5, 95, group=self.motor_screen)
        self.motor_line5 = self.create_label("", 5, 118, group=self.motor_screen)
        self.display.root_group = self.screen
        self.motor_view = False


    # ==========================================
    # LABEL CREATION
    # ==========================================

    def create_label(
        self, text, x, y,
        color=0xFFFFFF, scale=1, group=None
    ):

        item = label.Label(
            terminalio.FONT,
            text=text,
            color=color,
            scale=scale,
            x=x,
            y=y
        )

        (self.screen if group is None else group).append(item)

        return item


    # ==========================================
    # MAIN DISPLAY UPDATE
    # ==========================================

    def update(self, state, now):

        status = state.mixer_status
        show_motor = status in ("RUNNING", "RETRY WAIT", "RECOVERY CHECK", "FAULT", "STOP FAILED")
        if show_motor:
            self.update_motor(state)
            if not self.motor_view:
                self.display.root_group = self.motor_screen
                self.motor_view = True
            return
        if self.motor_view:
            self.display.root_group = self.screen
            self.motor_view = False

        self.update_height(state)
        self.update_environment(state)
        self.update_growth(state)
        self.update_prediction(state)
        self.update_model_status(state)
        self.update_sampling_status(state, now)


    def update_environment(self, state):
        if state.hygrometer_valid:
            self.env_temp.text = "{:.1f}C/{:.0f}F".format(
                state.temperature_c, state.temperature_c * 1.8 + 32)
            self.env_rh.text = "RH: {:.1f}%".format(state.humidity_pct)
            self.env_temp.color = self.ORANGE
            self.env_rh.color = self.BLUE
        else:
            self.env_temp.text = "T: -- C"
            self.env_rh.text = "RH: " + state.hygrometer_status
            self.env_temp.color = self.GRAY
            self.env_rh.color = self.RED if state.hygrometer_status == "ERROR" else self.GRAY

    def update_motor(self, state):
        status = state.mixer_status
        current = state.mixer_current_ma
        bus = state.mixer_bus_v
        current_text = "--" if current is None else "{:.0f}".format(current)
        bus_text = "--" if bus is None else "{:.2f}".format(bus)
        self.motor_line2.text = "I: {}mA V: {}V".format(current_text, bus_text)
        self.motor_line3.text = "Peak: {:.0f}mA | Left: {:.1f}s".format(
            state.mixer_peak_ma, state.mixer_remaining_s)
        self.motor_line4.text = (state.mixer_error or "")[:37]
        if status in ("FAULT", "STOP FAILED"):
            self.motor_title.text = "MOTOR ERROR"
            self.motor_title.color = self.RED
            self.motor_line1.text = "Mixer fault latched"
            self.motor_line5.text = "CUT POWER NOW" if status == "STOP FAILED" else "Inspect before restarting"
            self.motor_line5.color = self.RED
        elif status in ("RETRY WAIT", "RECOVERY CHECK"):
            self.motor_title.text = "MOTOR RETRY"
            self.motor_title.color = self.YELLOW
            self.motor_line1.text = "Retry {}/{}: {}".format(
                state.mixer_retry_count, config.MIXER_MAX_RETRIES,
                "wait {:.1f}s".format(state.mixer_retry_wait_s) if status == "RETRY WAIT" else "checking")
            self.motor_line5.text = "Auto restart pending | X cancel"
            self.motor_line5.color = self.YELLOW
        else:
            self.motor_title.text = "MIXING"
            self.motor_title.color = self.GREEN
            self.motor_line1.text = "Throttle: {:.0f}%".format(state.mixer_throttle * 100)
            self.motor_line4.text = "Retries: {}".format(state.mixer_retry_count)
            self.motor_line5.text = "X = stop mixer"
            self.motor_line5.color = self.WHITE


    # ==========================================
    # HEIGHT AND DISTANCE
    # ==========================================

    def update_height(self, state):

        if state.tof_valid:

            self.height.text = "{:.1f} mm".format(
                state.height_mm
            )

            self.height.color = self.GREEN

            self.distance.text = "Dist: {:.1f} mm".format(
                state.distance_mm
            )

        else:

            self.height.text = "--.- mm"
            self.height.color = self.RED
            self.distance.text = "Dist: unavailable"

        self.samples.text = "{}/{}".format(
            state.tof_sample_count,
            config.TOF_NUM_SAMPLES
        )


    # ==========================================
    # GROWTH RATE
    # ==========================================

    def update_growth(self, state):

        rate = state.growth_rate_mm_hr

        if rate is None:

            self.growth.text = "Rate: -- mm/h"
            self.growth.color = self.GRAY

            return

        self.growth.text = "Rate: {:+.1f} mm/h".format(
            rate
        )

        if rate > 0.5:

            self.growth.color = self.GREEN

        elif rate < -0.5:

            self.growth.color = self.ORANGE

        else:

            self.growth.color = self.WHITE


    # ==========================================
    # FUTURE HEIGHT PREDICTION
    # ==========================================

    def update_prediction(self, state):

        predicted = state.predicted_height_mm

        horizon = config.GROWTH_PREDICTION_HORIZON

        if horizon >= 60:

            horizon_text = "{:g}m".format(
                horizon / 60
            )

        else:

            horizon_text = "{:g}s".format(
                horizon
            )

        if predicted is None:

            self.prediction.text = "Pred ({}): -- mm".format(
                horizon_text
            )

            self.prediction.color = self.GRAY

            return

        self.prediction.text = "Pred ({}): {:.1f} mm".format(
            horizon_text,
            predicted
        )

        self.prediction.color = self.BLUE


    # ==========================================
    # REGRESSION STATUS
    # ==========================================

    def update_model_status(self, state):

        if state.fermentation_phase == "FEEDING":

            self.model_status.text = "Feeding..."
            self.model_status.color = self.YELLOW

        elif state.fermentation_phase == "SETTLING":

            self.model_status.text = "Settling..."
            self.model_status.color = self.YELLOW

        elif state.last_tof_update is None:

            self.model_status.text = "Waiting for ToF"
            self.model_status.color = self.YELLOW

        elif not state.tof_valid:

            self.model_status.text = "Invalid ToF reading"
            self.model_status.color = self.RED

        elif state.growth_rate_mm_hr is None:

            duration = int(state.growth_window_s)
            required = config.GROWTH_MIN_DURATION

            if state.growth_window_s < required:

                self.model_status.text = (
                    "Learning: {}/{}s".format(
                        duration,
                        required
                    )
                )

            else:

                self.model_status.text = (
                    "Learning: {}/{} pts".format(
                        state.growth_sample_count,
                        config.GROWTH_MIN_SAMPLES
                    )
                )

            self.model_status.color = self.YELLOW

        elif state.regression_rmse_mm is not None:

            self.model_status.text = "RMSE: {:.2f} mm".format(
                state.regression_rmse_mm
            )

            self.model_status.color = self.GRAY

        else:

            self.model_status.text = "Model active"
            self.model_status.color = self.GREEN


    # ==========================================
    # SAMPLING COUNTDOWN
    # ==========================================

    def update_sampling_status(self, state, now):

        if state.tof_sampling:

            self.status.text = "Sampling: {}/{}".format(
                state.tof_samples_taken,
                config.TOF_NUM_SAMPLES
            )

            self.status.color = self.YELLOW

        elif state.next_tof_update is not None:

            remaining = max(
                0,
                int(state.next_tof_update - now)
            )

            self.status.text = "Next sample: {}s".format(
                remaining
            )

            self.status.color = self.WHITE
