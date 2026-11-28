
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


# ==========================================
# MOTOR HARDWARE AND MIXER
# ==========================================

MIXER_ENABLED = True              # False restores sensor-only operation
MIXER_MANUAL_CONTROL = True
MOTOR_I2C_ADDRESS = 0x60
INA219_I2C_ADDRESS = 0x40
MOTOR_SHUNT_OHMS = 0.100

MIXER_DURATION_S = 5.0
MIXER_MAX_DURATION_S = 10.0        # initial supervised test limit
MIXER_THROTTLE = 1.0

# Same conservative sampled supply-current limits as stress_test.py.
# Not hardware protection or verified mixer winding-current ratings.
MOTOR_MIN_BUS_V = 4.50
MOTOR_MAX_SUPPLY_V = 5.50
MOTOR_IDLE_MAX_MA = 100
MOTOR_SINGLE_MAX_MA = 900
MOTOR_SAMPLE_INTERVAL_S = 0.025
MOTOR_MAX_SAMPLE_GAP_S = 0.25
MIXER_SUSTAINED_MAX_MA = 600       # provisional: verify motor rating
MIXER_OVERLOAD_S = 0.25

# Recoverable undervoltage only. Two retries, no automatic overload retry.
MIXER_MAX_RETRIES = 2
MIXER_RETRY_DELAYS_S = (2.0, 5.0)
MIXER_RECOVERY_STABLE_S = 0.5
MIXER_RECOVERY_TIMEOUT_S = 2.0
MIXER_RECOVERY_SAMPLE_S = 0.1
