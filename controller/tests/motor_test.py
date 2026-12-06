
import time
import board
from adafruit_motorkit import MotorKit

# Initialize motor controller
i2c = board.STEMMA_I2C()
kit = MotorKit(i2c=i2c, address=0x60)

# Non-encoder N20 motor connected to M3
motor = kit.motor3

motor.throttle = None

print("Motor controller initialized")

try:

    print("Forward - 50% throttle")
    motor.throttle = 0.5
    time.sleep(3)

    print("Stopping")
    motor.throttle = None
    time.sleep(2)

    print("Forward - 100% throttle")
    motor.throttle = 1.0
    time.sleep(3)

    print("Stopping")
    motor.throttle = None
    time.sleep(2)

    print("Reverse - 50% throttle")
    motor.throttle = -0.5
    time.sleep(3)

finally:

    motor.throttle = None
    print("Motor stopped")

print("Motor test complete")
