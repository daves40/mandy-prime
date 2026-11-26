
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

        # ==========================================
        # LOAD CELL MEASUREMENTS
        # ==========================================

        self.mass_g = None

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

        # ==========================================
        # MOTOR STATUS
        # ==========================================

        self.motor_running = False

        # ==========================================
        # SAFETY STATUS
        # ==========================================

        self.overflow_warning = False
        self.feeding_allowed = False

        # ==========================================
        # SYSTEM STATUS
        # ==========================================

        self.mode = "INITIALIZING"
        self.fault = None
