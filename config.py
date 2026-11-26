
# ==========================================
# TOF SAMPLING
# ==========================================

TOF_NUM_SAMPLES = 100
TOF_INTERVAL = 10 * 60            # seconds
TOF_SAMPLE_DELAY = 0.1          # seconds
TOF_MIN_VALID_SAMPLES = 80
TOF_TIMEOUT = 0.5               # seconds

# VL53L4CD sensor settings
TOF_I2C_ADDRESS = 0x29
TOF_TIMING_BUDGET = 100          # milliseconds
TOF_INTER_MEASUREMENT = 0      # continuous ranging


# ==========================================
# TOF CALIBRATION
# ==========================================

EMPTY_JAR_DISTANCE = 100.0   # mm
TOF_CALIBRATION_OFFSET = -10.0    # mm

TOF_MIN_DISTANCE = 5.0          # mm
TOF_MAX_DISTANCE = 300.0        # mm


# ==========================================
# SYSTEM TIMING
# ==========================================

MAIN_LOOP_DELAY = 0.01          # seconds
DISPLAY_UPDATE_INTERVAL = 0.2  # seconds

# ==========================================
# FERMENTATION ANALYSIS
# ==========================================

GROWTH_WINDOW = 90 * 60
GROWTH_MIN_DURATION = 60 * 60
GROWTH_MIN_SAMPLES = 5
GROWTH_MAX_GAP = 25 * 60

GROWTH_PREDICTION_HORIZON = 30 * 60

FEED_SETTLING_TIME = 5 * 60

# ==========================================
# CYCLE MANAGEMENT
# ==========================================

CYCLE_MAX_DURATION = 24 * 60 * 60
CYCLE_MAX_RECORDS = 200
CYCLE_MANUAL_CONTROL = True
