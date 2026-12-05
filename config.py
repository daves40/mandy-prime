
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
MOTOR_MAX_SUPPLY_V = 5.75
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

# ==========================================
# GRAVIMETRIC FLOUR DISPENSING (M3)
# ==========================================
# Prototype tuning values; verify with calibrated load cell and real flour.
AUGER_ENABLED = True  # Enable integration only after load cell is available.
AUGER_TARGET_G = 10.0
AUGER_MAX_TARGET_G = 100.0
AUGER_TOLERANCE_G = 0.5
AUGER_FINE_ZONE_G = 5.0
AUGER_THROTTLE = 1.0  # Forward; verify physical dispensing direction.
AUGER_COARSE_PULSE_S = 0.6
AUGER_FINE_PULSE_S = 0.15
AUGER_SETTLE_S = 0.5
AUGER_STABLE_TIMEOUT_S = 4.0
AUGER_MAX_JOB_S = 90.0
AUGER_MAX_ON_S = 30.0
AUGER_MAX_PULSES = 60
AUGER_MIN_ENCODER_COUNTS = 2
AUGER_STALL_S = 0.5
AUGER_COUNTS_PER_REV = 1400  # Provisional; not used to calculate flour mass.
AUGER_NO_FLOW_G = 0.3
AUGER_NO_FLOW_PULSES = 3
AUGER_MASS_LOSS_G = 2.0
AUGER_SUSTAINED_MAX_MA = 180
AUGER_OVERLOAD_S = 0.25
AUGER_MAX_RETRIES = 2
AUGER_RETRY_DELAYS_S = (2.0, 5.0)

# Shared load-cell feedback. Timestamps must use time.monotonic().
MASS_MAX_AGE_S = 0.5
MASS_STABLE_SAMPLES = 3
MASS_STABLE_SPAN_G = 0.3


# ==========================================
# GRAVIMETRIC WATER DISPENSING (M2)
# ==========================================
# Soft start passed supervised 3/10/20 s electrical tests.
# Keep disabled until live mass feedback and physical dispensing are validated.
PUMP_ENABLED = True
PUMP_TARGET_G = 10
PUMP_MAX_TARGET_G = 100.0
# Provisional values, tune from cutoff vs final settled mass trials.
PUMP_CUTOFF_COMPENSATION_G = 1.0
PUMP_MAX_DEVIATION_G = 3.0  # Accepted final mass error; no automatic top-up.
PUMP_THROTTLE = 1.0  # Forward at full speed after ramp; verify direction.
# Exact commanded ramp from stress_test_ramp_long.py.
PUMP_RAMP_STEPS = (0.65, 0.75, 0.85, 0.95, 1.0)
PUMP_RAMP_STEP_S = 0.045
PUMP_RAMP_MAX_S = 0.35
# Pump-specific cadence; do not relax the tested 75 ms gap limit.
# Call update frequently; timing is cooperative, not real-time.
PUMP_SAMPLE_INTERVAL_S = 0.005
PUMP_MAX_SAMPLE_GAP_S = 0.075
PUMP_SETTLE_S = 0.5
PUMP_STABLE_TIMEOUT_S = 4.0
PUMP_MAX_JOB_S = 120.0
PUMP_MAX_ON_S = 40.0
PUMP_NO_FLOW_G = 0.3
PUMP_NO_FLOW_ON_S = 5.0  # Continuous energized time without meaningful mass gain.
PUMP_MASS_LOSS_G = 2.0
PUMP_SUSTAINED_MAX_MA = 650
PUMP_OVERLOAD_S = 0.25
# Only retry undervoltage when motor is already off; never overload/startup.
PUMP_MAX_RETRIES = 2
PUMP_RETRY_DELAYS_S = (2.0, 5.0)

# Water-first feeding coordinator (manual B command; no autonomous trigger).
FEEDING_ENABLED = False
FEED_WATER_TARGET_G = 10.0
FEED_FLOUR_PER_WATER = 1.0  # Equal added masses (100% hydration).

# ==========================================
# AHT20 ENVIRONMENTAL MONITOR (shared I2C)
# ==========================================
HYGROMETER_ENABLED = True
HYGROMETER_I2C_ADDRESS = 0x38
HYGROMETER_POWERUP_S = 1.0
HYGROMETER_INTERVAL_S = 2.0
HYGROMETER_CONVERSION_S = 0.085
HYGROMETER_POLL_S = 0.01
HYGROMETER_TIMEOUT_S = 0.35
HYGROMETER_RETRY_S = 5.0
HYGROMETER_MAX_AGE_S = 8.0
HYGROMETER_SERIAL_LOG = True  # Comment-prefixed readings; existing ToF CSV columns unchanged.

# ==========================================
# SUPERVISED TIMED FEED TEST (serial T / X)
# ==========================================
# Independent of gravimetric flags; never starts automatically.
TIMED_FEED_TEST_ENABLED = True  # Damaged auger: do not enable until replaced/tested.
TIMED_FEED_PUMP_FULL_S = 3.0      # Full duty AFTER the existing soft start
TIMED_FEED_AUGER_S = 3.0          # One continuous pulse, as in bench testing
TIMED_FEED_GAP_S = 1.0            # Both motors off between stages
TIMED_FEED_MAX_STAGE_S = 5.0      # Initial supervised duration ceiling

# SparkFun Qwiic Scale / NAU7802 (channel 1, existing shared bus).
LOAD_CELL_ENABLED = True
LOAD_CELL_I2C_ADDRESS = 0x2A
LOAD_CELL_GAIN = 128
LOAD_CELL_RATE_SPS = 10
LOAD_CELL_POLL_S = 0.01
LOAD_CELL_WARMUP_S = 1.0
LOAD_CELL_CAL_SAMPLES = 40
LOAD_CELL_CAL_TIMEOUT_S = 8.0
LOAD_CELL_CAL_WEIGHT_G = 241.0  # Change to the actual known mass before K.
LOAD_CELL_COUNTS_PER_G = 601.66040000  # Paste the signed factor printed by K if desired.
LOAD_CELL_LOG_INTERVAL_S = 1.0
# Conservative provisional maximum net mass (not an overflow detector).
LOAD_CELL_MAX_NET_G = 2000.0

# Keep all auger motion inhibited until the damaged motor is replaced and tested.
# AUGER_ENABLED, PUMP_ENABLED, FEEDING_ENABLED remain False above.
