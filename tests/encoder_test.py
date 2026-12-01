
import time
import board
import rotaryio
import displayio
import terminalio

from adafruit_motorkit import MotorKit
from adafruit_display_text import label


# ==========================================
# CONFIGURATION
# ==========================================

GEAR_RATIO = 50
ENCODER_PULSES = 7
QUADRATURE_MULTIPLIER = 4

COUNTS_PER_REV = (
    GEAR_RATIO
    * ENCODER_PULSES
    * QUADRATURE_MULTIPLIER
)

UPDATE_INTERVAL = 0.25


def run():

    # ======================================
    # MOTOR INITIALIZATION
    # ======================================

    i2c = board.STEMMA_I2C()

    kit = MotorKit(
        i2c=i2c,
        address=0x60
    )

    motor = kit.motor1
    motor.throttle = None

    # ======================================
    # ENCODER INITIALIZATION
    # ======================================

    encoder = rotaryio.IncrementalEncoder(
        board.A0,
        board.A1,
        divisor=1
    )

    try:

        encoder.position = 0

        # ==================================
        # DISPLAY INITIALIZATION
        # ==================================

        display = board.DISPLAY
        screen = displayio.Group()

        WHITE = 0xFFFFFF
        GREEN = 0x00FF88
        BLUE = 0x66BBFF
        YELLOW = 0xFFCC00

        def create_label(text, y, color=WHITE, scale=1):

            item = label.Label(
                terminalio.FONT,
                text=text,
                color=color,
                scale=scale,
                x=5,
                y=y
            )

            screen.append(item)

            return item

        title = create_label(
            "N20 ENCODER TEST", 10
        )

        rpm_label = create_label(
            "0.0 RPM", 32, GREEN, 2
        )

        throttle_label = create_label(
            "Throttle: 0%", 53
        )

        count_label = create_label(
            "Counts: 0", 67, BLUE
        )

        rotation_label = create_label(
            "Net turns: 0.00", 81
        )

        total_label = create_label(
            "Total turns: 0.00", 95
        )

        direction_label = create_label(
            "Direction: Stopped", 109
        )

        status_label = create_label(
            "Initializing...", 123, YELLOW
        )

        display.root_group = screen

        # ==================================
        # MEASUREMENT VARIABLES
        # ==================================

        last_count = encoder.position
        last_time = time.monotonic()
        start_time = last_time

        total_counts = 0

        # ==================================
        # TEST SEQUENCE
        # ==================================

        stages = [
            (0.5, 5, "Forward 50%"),
            (None, 2, "Stopping"),
            (1.0, 5, "Forward 100%"),
            (None, 2, "Stopping"),
            (-0.5, 5, "Reverse 50%"),
            (None, 2, "Stopping")
        ]

        print("# Encoder test initialized")
        print("# Counts per revolution:", COUNTS_PER_REV)

        print(
            "elapsed_s,"
            "throttle_pct,"
            "encoder_count,"
            "net_rotations,"
            "total_rotations,"
            "rpm,"
            "direction"
        )

        # ==================================
        # RUN TEST
        # ==================================

        for throttle, duration, status in stages:

            motor.throttle = throttle

            throttle_pct = (
                0 if throttle is None
                else throttle * 100
            )

            status_label.text = status

            throttle_label.text = (
                "Throttle: {:+.0f}%".format(
                    throttle_pct
                )
            )

            stage_start = time.monotonic()

            while time.monotonic() - stage_start < duration:

                time.sleep(UPDATE_INTERVAL)

                now = time.monotonic()
                count = encoder.position

                # Encoder change since last reading
                delta_count = count - last_count
                delta_time = now - last_time

                # Calculate output shaft RPM
                rpm = (
                    delta_count
                    / COUNTS_PER_REV
                    / delta_time
                    * 60
                )

                # Net displacement
                rotations = count / COUNTS_PER_REV

                # Accumulated travel in either direction
                total_counts += abs(delta_count)

                total_rotations = (
                    total_counts / COUNTS_PER_REV
                )

                # Determine measured direction
                if delta_count > 0:

                    direction = "Positive"
                    rpm_label.color = GREEN

                elif delta_count < 0:

                    direction = "Negative"
                    rpm_label.color = BLUE

                else:

                    direction = "Stopped"
                    rpm_label.color = WHITE

                # ==========================
                # UPDATE TFT
                # ==========================

                rpm_label.text = (
                    "{:.1f} RPM".format(abs(rpm))
                )

                count_label.text = (
                    "Counts: {:+d}".format(count)
                )

                rotation_label.text = (
                    "Net turns: {:+.2f}".format(
                        rotations
                    )
                )

                total_label.text = (
                    "Total turns: {:.2f}".format(
                        total_rotations
                    )
                )

                direction_label.text = (
                    "Direction: {}".format(direction)
                )

                # ==========================
                # SERIAL OUTPUT
                # ==========================

                print(
                    "{:.2f},{:.0f},{},{:.3f},"
                    "{:.3f},{:.2f},{}".format(
                        now - start_time,
                        throttle_pct,
                        count,
                        rotations,
                        total_rotations,
                        rpm,
                        direction
                    )
                )

                last_count = count
                last_time = now

        status_label.text = "TEST COMPLETE"
        status_label.color = GREEN

        print("# Encoder test complete")

    finally:

        try:
            motor.throttle = None
        finally:
            encoder.deinit()

        print("# Motor stopped")
