
class SystemState:

    def __init__(self):

        # ==========================================
        # TOF MEASUREMENTS
        # ==========================================

        self.height_mm = None
        self.distance_mm = None

        self.tof_valid = False
        self.tof_sampling = False
        self.tof_sample_count = 0
        self.tof_samples_taken = 0

        self.last_tof_update = None
        self.next_tof_update = None

        # ==========================================
        # HYGROMETER MEASUREMENTS
        # ==========================================

        self.humidity_pct = None
        self.temperature_c = None

        self.hygrometer_valid = False
        self.last_humidity_update = None
        self.hygrometer_status = "INITIALIZING"
        self.hygrometer_error = None

        # ==========================================
        # LOAD CELL MEASUREMENTS
        # ==========================================

        self.mass_g = None
        self.load_cell_raw = None
        self.load_cell_status = "INITIALIZING"
        self.load_cell_error = None

        self.load_cell_valid = False
        self.last_mass_update = None

        # ==========================================
        # FERMENTATION METRICS
        # ==========================================

        self.initial_height_mm = None
        self.peak_height_mm = None

        self.rise_mm = None
        self.rise_pct = None

        self.fermentation_phase = "UNTRACKED"
        self.predicted_peak_time = None

        # ==========================================
        # ROLLING LINEAR REGRESSION
        # ==========================================

        self.growth_rate_mm_hr = None

        self.predicted_height_mm = None
        self.regression_height_mm = None
        self.regression_rmse_mm = None

        self.growth_sample_count = 0
        self.growth_window_s = 0

        # ==========================================
        # CYCLE MANAGEMENT
        # ==========================================

        self.cycle_id = None
        self.cycle_status = "UNTRACKED"
        self.cycle_elapsed_s = None

        self.cycle_profile_bins = 0
        self.cycle_profile_truncated = False

        # ==========================================
        # FEEDING METRICS
        # ==========================================

        self.last_feed_time = None

        self.initial_mass_g = None
        self.water_added_g = 0.0
        self.flour_added_g = 0.0
        self.feeding_status = "IDLE"
        self.feeding_error = None
        self.feeding_active = False
        self.feed_water_target_g = None
        self.feed_flour_target_g = None

        # ==========================================
        # MOTOR STATUS
        # ==========================================

        # Reserved while a motor job is active, including retry cooldown.
        self.motor_running = False
        self.mixer_status = "IDLE"
        self.mixer_throttle = 0.0
        self.mixer_elapsed_s = 0.0
        self.mixer_remaining_s = 0.0
        self.mixer_current_ma = None
        self.mixer_bus_v = None
        self.mixer_peak_ma = 0.0
        self.mixer_retry_count = 0
        self.mixer_retry_wait_s = 0.0
        self.mixer_error = None

        # Gravimetric flour job. motor_running reserves the shared motor supply.
        self.auger_status = "IDLE"
        self.auger_target_g = None
        self.auger_baseline_g = None
        self.auger_added_g = None
        self.auger_remaining_g = None
        self.auger_throttle = 0.0
        self.auger_encoder_count = 0
        self.auger_rotations = 0.0
        self.auger_current_ma = None
        self.auger_bus_v = None
        self.auger_peak_ma = 0.0
        self.auger_retry_count = 0
        self.auger_retry_wait_s = 0.0
        self.auger_error = None
        self.auger_mass_confirmed = False

        # Gravimetric water job; shares the motor reservation with M1/M3.
        self.pump_status = "IDLE"
        self.pump_target_g = None
        self.pump_cutoff_g = None
        self.pump_mass_at_stop_g = None
        self.pump_residual_g = None
        self.pump_error_g = None
        self.pump_on_s = 0.0
        self.pump_baseline_g = None
        self.pump_added_g = None
        self.pump_remaining_g = None
        self.pump_mass_confirmed = False
        self.pump_throttle = 0.0
        self.pump_current_ma = None
        self.pump_bus_v = None
        self.pump_peak_ma = 0.0
        self.pump_retry_count = 0
        self.pump_retry_wait_s = 0.0
        self.pump_error = None

        # ==========================================
        # SAFETY STATUS
        # ==========================================

        self.overflow_warning = False
        self.feeding_allowed = False
        # Internal arbitration only; deliberately excluded from wireless payload.
        self.scale_capture = None
        self.dispense_preparing = False

        # ==========================================
        # SYSTEM STATUS
        # ==========================================

        self.mode = "INITIALIZING"
        self.fault = None
