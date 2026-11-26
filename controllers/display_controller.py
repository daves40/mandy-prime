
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

        self.display.root_group = self.screen


    # ==========================================
    # LABEL CREATION
    # ==========================================

    def create_label(
        self, text, x, y,
        color=0xFFFFFF, scale=1
    ):

        item = label.Label(
            terminalio.FONT,
            text=text,
            color=color,
            scale=scale,
            x=x,
            y=y
        )

        self.screen.append(item)

        return item


    # ==========================================
    # MAIN DISPLAY UPDATE
    # ==========================================

    def update(self, state, now):

        self.update_height(state)
        self.update_growth(state)
        self.update_prediction(state)
        self.update_model_status(state)
        self.update_sampling_status(state, now)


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
