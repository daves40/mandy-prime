import time
import board
from adafruit_motorkit import MotorKit


def run():
    kit = MotorKit(
        i2c=board.STEMMA_I2C(),
        address=0x60
    )
    pump = kit.motor2

    stages = (
        (0.5, 3),
        (None, 2),
        (1.0, 5),
        (None, 2),
        (-1.0, 3),
        (None, 2),
    )

    print("# Pump test initialized (M2)")
    print("elapsed_s,throttle_pct,status")

    start = time.monotonic()

    try:
        for throttle, duration in stages:
            pump.throttle = throttle
            pct = int((throttle or 0) * 100)

            if pct > 0:
                status = "Forward"
            elif pct < 0:
                status = "Reverse"
            else:
                status = "Stopped"

            print("{:.2f},{},{}".format(
                time.monotonic() - start,
                pct,
                status
            ))

            time.sleep(duration)

    except KeyboardInterrupt:
        print("# Pump test interrupted")

    finally:
        pump.throttle = None
        print("# Pump stopped")


if __name__ == "__main__":
    run()