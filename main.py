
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

# Services
from services.fermentation import Fermentation
from services.cycle_manager import CycleManager


def main():

    # ==========================================
    # HARDWARE AND SYSTEM INITIALIZATION
    # ==========================================

    hardware = Hardware()
    state = SystemState()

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

    sensors = SensorManager(
        hardware,
        state,
        start_time
    )

    # ==========================================
    # SERVICE INITIALIZATION
    # ==========================================

    fermentation = Fermentation(state)

    cycles = CycleManager(
        state,
        fermentation
    )

    # ==========================================
    # TASK SCHEDULING
    # ==========================================

    display_timer = PeriodicTimer(
        config.DISPLAY_UPDATE_INTERVAL,
        start_time
    )

    state.mode = "MONITORING"

    # ==========================================
    # SERIAL OUTPUT INITIALIZATION
    # ==========================================

    print("# Mandy Prime initialized")
    print("# Fermentation service initialized")

    if config.CYCLE_MANUAL_CONTROL:

        print("# Manual feeding controls enabled")
        print("# F = Feeding started")
        print("# G = Feeding finished")
        print("# P = Print profile")

    if mixer is not None and config.MIXER_MANUAL_CONTROL:
        print("# M = Start mixer; X = Stop mixer")
        print("# Low-voltage retries enabled; serious faults latch")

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

        while True:

            # ----------------------------------
            # MANUAL FEEDING CONTROLS
            # ----------------------------------

            if config.CYCLE_MANUAL_CONTROL or mixer is not None:
                handle_serial_commands(cycles, mixer)

            if mixer is not None:
                mixer.update(time.monotonic())

            # ----------------------------------
            # SENSOR MANAGEMENT
            # ----------------------------------

            now = time.monotonic()

            # Avoid measuring a moving starter surface. The mixer refuses
            # to start during an existing ToF batch, so no batch is abandoned.
            new_measurement = False
            if not state.motor_running:
                new_measurement = sensors.update(now)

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

                display.update(state, now)

                if mixer is not None:
                    mixer.update(time.monotonic())

                if display_timer.ready(now):

                    display_timer.advance(now)

            time.sleep(config.MAIN_LOOP_DELAY)

    finally:

        try:
            if mixer is not None and mixer.is_busy:
                mixer.stop()
        finally:
            hardware.stop_motors()
            state.mode = "STOPPED"
            print("# Mandy Prime stopped")


# ==============================================
# MANUAL SERIAL COMMANDS
# ==============================================

def handle_serial_commands(cycles, mixer=None):

    if not supervisor.runtime.serial_bytes_available:
        return

    command = sys.stdin.read(1).lower()

    now = time.monotonic()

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
