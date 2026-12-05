
import time
import sys
import supervisor
import config

# Hardware
from hardware import Hardware

# Core
from core.system_state import SystemState
from core.sensor_manager import SensorManager
from core.scheduler import PeriodicTimer

# Controllers
from controllers.display_controller import DisplayController
from controllers.mixer_controller import MixerController
from controllers.hygrometer_controller import HygrometerController
from controllers.timed_feed_controller import TimedFeedController
from controllers.load_cell_controller import LoadCellController
from controllers.pump_controller import PumpController
from controllers.auger_controller import AugerController
from services.feeding import FeedingService
from core.feed_runtime import FeedRuntime
from core.fault_recovery import acknowledge
from core.wireless_telemetry import TelemetrySender
from core.standalone import Standalone

# Services
from services.fermentation import Fermentation
from services.cycle_manager import CycleManager


def main():

    # ==========================================
    # HARDWARE AND SYSTEM INITIALIZATION
    # ==========================================

    hardware = Hardware()
    state = SystemState()
    # Retain telemetry fields for receiver compatibility; no encoder fitted.
    state.auger_encoder_count = None
    state.auger_rotations = None

    start_time = time.monotonic()

    # ==========================================
    # CONTROLLER INITIALIZATION
    # ==========================================

    display = DisplayController(
        hardware.display
    )

    mixer = None
    if config.MIXER_ENABLED:
        mixer = MixerController(hardware.mixer_motor, hardware.ina, state)

    timed_feed = None
    if config.PUMP_ENABLED or config.AUGER_ENABLED or config.TIMED_FEED_TEST_ENABLED:
        timed_feed = TimedFeedController(hardware.pump_motor, hardware.auger_motor,
                                         hardware.ina, state)

    sensors = SensorManager(
        hardware,
        state,
        start_time
    )

    hygrometer = HygrometerController(hardware.i2c, state, start_time)
    last_env_status = None

    # ==========================================
    # SERVICE INITIALIZATION
    # ==========================================

    fermentation = Fermentation(state)

    cycles = CycleManager(
        state,
        fermentation
    )

    scale = LoadCellController(getattr(hardware, "load_adc", None), state, time.monotonic())
    pump = PumpController(hardware.pump_motor, hardware.ina, state) if config.PUMP_ENABLED else None
    auger = None
    if config.AUGER_ENABLED:
        auger = AugerController(hardware.auger_motor, hardware.ina, state)
    feeding = FeedingService(state, pump, auger, mixer) if config.FEEDING_ENABLED and all(c is not None for c in (pump, auger, mixer)) else None
    feed_runtime = FeedRuntime(state, scale, cycles, pump, auger, feeding,
                               auto_tare=getattr(config, "AUTO_TARE_BEFORE_DISPENSE", True),
                               screen=getattr(display, "operating_screen", None))
    if feeding is not None and getattr(config, "STANDALONE_BUTTON_ENABLED", True):
        feeding.stage_display = display.feed_stage
    next_mass_log = start_time
    wireless = TelemetrySender()

    # ==========================================
    # TASK SCHEDULING
    # ==========================================

    display_timer = PeriodicTimer(
        config.DISPLAY_UPDATE_INTERVAL,
        start_time
    )

    state.mode = "MONITORING"
    standalone = None

    # ==========================================
    # SERIAL OUTPUT INITIALIZATION
    # ==========================================

    print("# Mandy Prime initialized")
    print("# Fermentation service initialized")
    print("# ENV fields: elapsed_s,temperature_c,humidity_pct")

    if config.CYCLE_MANUAL_CONTROL:

        print("# Manual feeding controls enabled")
        print("# F = Feeding started")
        print("# G = Feeding finished")
        print("# P = Print profile")

    if mixer is not None and config.MIXER_MANUAL_CONTROL:
        print("# M = Start mixer; X = Stop mixer")
        print("# Low-voltage retries enabled; serious faults latch")

    if timed_feed is not None and config.TIMED_FEED_TEST_ENABLED:
        print("# T = Timed feed test (water then flour); X = stop")
    if timed_feed is not None and config.PUMP_ENABLED:
        print("# J = pump-only prime (10s max at full throttle); X = stop")
    if timed_feed is not None and config.AUGER_ENABLED:
        print("# U = auger-only prime (5s max); X = stop")
    print("# SCALE: Z = zero; K = calibrate with {:.2f} g; L = scale status".format(config.LOAD_CELL_CAL_WEIGHT_G))
    print("# W = weighed water; A = weighed flour; B = full weighed feed; X = stop")
    print("# AUTO TARE before W/A/B and button feed: {}".format(feed_runtime.auto_tare))
    print("# R = acknowledge a stopped dispensing process fault after inspection")
    print("# Dispensing enabled: pump={}, auger={}, feed={}, timed={}".format(pump is not None, auger is not None, feeding is not None, timed_feed is not None))

    print(
        "elapsed_s,"
        "distance_mm,"
        "height_mm,"
        "valid_samples,"
        "growth_rate_mm_hr,"
        "rise_pct,"
        "predicted_height_mm,"
        "regression_rmse_mm,"
        "cycle_id,"
        "cycle_elapsed_s,"
        "cycle_status"
    )

    # ==========================================
    # MAIN EXECUTION LOOP
    # ==========================================

    try:

        wireless.start()
        if getattr(config, "STANDALONE_BUTTON_ENABLED", True):
            standalone = Standalone(state, hardware, sensors, scale, hygrometer,
                                    fermentation, cycles, feed_runtime, mixer,
                                    timed_feed, display, wireless)
            print('# A0: single standby/resume; double full weighed feed')
        while True:
            now = time.monotonic()
            if standalone is not None:
                standalone.poll(now)
            if standalone is not None and standalone.paused(now):
                # Discard serial input while paused; never queue motor commands.
                if supervisor.runtime.serial_bytes_available:
                    sys.stdin.read(1)
                if standalone.standby or standalone.resume_at is not None:
                    if not standalone.stop_unknown:
                        wireless.update(state, now, start_time, config, scale, timed_feed)
                time.sleep(.01)
                continue

            # ----------------------------------
            # MANUAL FEEDING CONTROLS
            # ----------------------------------

            handle_serial_commands(cycles, mixer, timed_feed, scale, feed_runtime, hardware)

            # During a weighed job, only the active controller and the ADC run.
            # No display, unrelated I2C, logging, or normal loop sleep.
            if feed_runtime.is_busy:
                wireless.pause()
                feed_runtime.update(time.monotonic())
                if feed_runtime.is_busy:
                    scale.update(time.monotonic())
                continue

            # Exclusive fast path: no ToF, AHT20, TFT updates or loop sleep.
            # The serial handler above remains responsive to X.
            if timed_feed is not None and timed_feed.is_busy:
                wireless.pause()
                scale.invalidate("PAUSED")
                timed_feed.update(time.monotonic())
                if timed_feed.status == "STOP FAILED":
                    time.sleep(config.MAIN_LOOP_DELAY)  # Wait for physical cutoff / X.
                continue

            if mixer is not None:
                mixer.update(time.monotonic())

            # ----------------------------------
            # SENSOR MANAGEMENT
            # ----------------------------------

            now = time.monotonic()
            # Normal scale acquisition; never recalibrate during motion.
            if state.motor_running:
                scale.invalidate("PAUSED")
            else:
                scale.update(now)
                if now >= next_mass_log:
                    next_mass_log = now + config.LOAD_CELL_LOG_INTERVAL_S
                    if scale.adc is not None:
                        print_scale(state)

            # Avoid measuring a moving starter surface. The mixer refuses
            # to start during an existing ToF batch, so no batch is abandoned.
            new_measurement = False
            if not state.motor_running and not state.feeding_active:
                new_measurement = sensors.update(now)

            # Cooperative AHT20 polling. The controller does not access I2C
            # during any reserved motor job (including retries).
            new_env = hygrometer.update(time.monotonic())
            if not state.motor_running and not state.feeding_active:
                if config.HYGROMETER_SERIAL_LOG and new_env:
                    print("# ENV,{:.2f},{:.2f},{:.2f}".format(
                        state.last_humidity_update - start_time,
                        state.temperature_c, state.humidity_pct))
                if state.hygrometer_status != last_env_status:
                    print("# AHT20: {}{}".format(state.hygrometer_status,
                        " - " + state.hygrometer_error if state.hygrometer_error else ""))
                    last_env_status = state.hygrometer_status

            # ----------------------------------
            # FERMENTATION ANALYSIS
            # ----------------------------------

            if new_measurement:

                fermentation.update()

                cycles.update()

                print_measurement(
                    state,
                    state.last_tof_update - start_time
                )

            # ----------------------------------
            # DISPLAY MANAGEMENT
            # ----------------------------------

            now = time.monotonic()

            if (
                display_timer.ready(now)
                or new_measurement
            ):

                if standalone is None or now >= standalone.notice_until:
                    display.update(state, now)

                if mixer is not None:
                    mixer.update(time.monotonic())

                if display_timer.ready(now):

                    display_timer.advance(now)

            # Never call ESP-NOW send while a motor job or calibration is active.
            if state.motor_running or state.feeding_active or scale.is_busy or (mixer is not None and mixer.is_busy):
                wireless.pause()
            else:
                wireless.update(state, time.monotonic(), start_time, config, scale, timed_feed)

            time.sleep(config.MAIN_LOOP_DELAY)

    finally:

        try:
            if feed_runtime.is_busy:
                feed_runtime.stop()
            if timed_feed is not None and timed_feed.is_busy:
                timed_feed.stop()
            if mixer is not None and mixer.is_busy:
                mixer.stop()
        finally:
            try:
                hardware.stop_motors()
            finally:
                wireless.close()
                if standalone is not None:
                    standalone.close()
            state.mode = "STOPPED"
            print("# Mandy Prime stopped")


# ==============================================
# MANUAL SERIAL COMMANDS
# ==============================================

def handle_serial_commands(cycles, mixer=None, timed_feed=None, scale=None, feed_runtime=None, hardware=None):

    if not supervisor.runtime.serial_bytes_available:
        return

    command = sys.stdin.read(1).lower()

    now = time.monotonic()

    if feed_runtime is not None and feed_runtime.is_busy:
        if command == "x":
            feed_runtime.stop()
        return

    if timed_feed is not None and timed_feed.is_busy:
        if command == "x":
            timed_feed.stop()
        return  # Ignore all other commands until the test releases the supply.

    if scale is not None and scale.is_busy:
        if command == "x":
            scale.cancel()
        return

    if mixer is not None:
        # Stop is always accepted. Avoid long serial commands during mixing.
        if command == "x":
            if mixer.is_busy:
                mixer.stop()
            return
        if mixer.is_busy:
            return
        if command == "m" and config.MIXER_MANUAL_CONTROL:
            mixer.start()
            return

    if command == "r":
        if hardware is not None and scale is not None:
            acknowledge(scale.state, hardware, now)
        return

    if scale is not None and command in ("z", "k", "l"):
        if command == "l":
            print_scale(scale.state)
        elif not scale.begin("ZERO" if command == "z" else "KNOWN", now):
            print("# SCALE: calibration rejected; check ADC, idle state, and zero first")
        return

    if feed_runtime is not None and command in ("w", "a", "b"):
        feed_runtime.start(command)
        return

    if command == "j":
        if timed_feed is not None and config.PUMP_ENABLED:
            timed_feed.start(prime_only=True)
        else:
            print("# Prime unavailable: enable pump")
        return

    if command == "u":
        if timed_feed is not None and config.AUGER_ENABLED:
            timed_feed.start(auger_prime_only=True)
        else:
            print("# Auger prime unavailable: enable auger")
        return

    if command == "t":
        if timed_feed is not None:
            timed_feed.start()
        else:
            print("# Timed feed unavailable: check enable flag")
        return

    if not config.CYCLE_MANUAL_CONTROL:
        return

    if command == "f":

        cycles.feeding_started(now)

    elif command == "g":

        cycles.feeding_finished(now)

    elif command == "p":

        cycles.print_profile()


# ==============================================
# SERIAL MEASUREMENT OUTPUT
# ==============================================

def print_scale(state):
    print("# SCALE,raw={},mass_g={},status={}{}".format(
        state.load_cell_raw, "{:.3f}".format(state.mass_g) if state.load_cell_valid else "--",
        state.load_cell_status, " - " + state.load_cell_error if state.load_cell_error else ""))


def print_measurement(state, elapsed):

    def fmt(value):

        if value is None:
            return ""

        return "{:.2f}".format(value)

    cycle_id = ""

    if state.cycle_id is not None:

        cycle_id = str(state.cycle_id)

    print("{:.2f},{},{},{},{},{},{},{},{},{},{}".format(
        elapsed,
        fmt(state.distance_mm),
        fmt(state.height_mm),
        state.tof_sample_count,
        fmt(state.growth_rate_mm_hr),
        fmt(state.rise_pct),
        fmt(state.predicted_height_mm),
        fmt(state.regression_rmse_mm),
        cycle_id,
        fmt(state.cycle_elapsed_s),
        state.cycle_status
    ))
