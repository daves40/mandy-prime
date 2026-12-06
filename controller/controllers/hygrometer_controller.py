"""Cooperative AHT20 driver for the existing CircuitPython I2C bus.
No sleeps, no bus creation or pin ownership, no hardware access on import.
"""
import config
import time


class HygrometerController:
    def __init__(self, i2c, state, now=None):
        self.i2c = i2c
        self.state = state
        self.phase = 'STATUS'
        self.next_action = (time.monotonic() if now is None else now) + config.HYGROMETER_POWERUP_S
        self.deadline = None
        self.status = bytearray(1)
        self.data = bytearray(7)
        if not config.HYGROMETER_ENABLED:
            state.hygrometer_status = 'DISABLED'
        else:
            state.hygrometer_status = 'INITIALIZING'

    @staticmethod
    def crc(data):
        value = 0xFF
        for byte in data:
            value ^= byte
            for _ in range(8):
                value = ((value << 1) ^ 0x31) & 0xFF if value & 0x80 else (value << 1) & 0xFF
        return value

    def _fail(self, now, error):
        s = self.state
        s.hygrometer_valid = False
        s.hygrometer_status = 'ERROR'
        s.hygrometer_error = str(error)
        self.phase = 'STATUS'
        self.next_action = now + config.HYGROMETER_RETRY_S
        self.deadline = None

    def expire(self, now):
        """Maintain freshness without touching the bus."""
        s = self.state
        if not config.HYGROMETER_ENABLED:
            s.hygrometer_valid = False
            s.hygrometer_status = 'DISABLED'
        elif s.last_humidity_update is not None and now - s.last_humidity_update > config.HYGROMETER_MAX_AGE_S:
            s.hygrometer_valid = False
            if s.hygrometer_status != 'ERROR':
                s.hygrometer_status = 'STALE'

    def pause(self, now):
        """No I2C: abandon interrupted transactions, even for short jobs."""
        self.expire(now)
        if self.phase == 'READ':
            self.phase = 'TRIGGER'
            self.deadline = None
        elif self.phase == 'VERIFY':
            # Recheck calibration after the pause instead of timing out on
            # a deadline that elapsed while the bus was reserved.
            self.phase = 'STATUS'
            self.deadline = None

    def update(self, now):
        """Return True only on a new valid sample; one bus-lock attempt per call."""
        s = self.state
        self.expire(now)
        if not config.HYGROMETER_ENABLED:
            return False
        if (s.motor_running or s.feeding_active or s.dispense_preparing
                or s.scale_capture is not None or s.mode in ('STANDBY', 'RESUMING', 'STOPPED')):
            self.pause(now)
            return False
        if now < self.next_action:
            return False
        if self.phase in ('READ', 'VERIFY') and now >= self.deadline:
            self._fail(now, 'AHT20 measurement/calibration timeout')
            return False
        locked = False
        try:
            locked = self.i2c.try_lock()
            if not locked:
                return False
            addr = config.HYGROMETER_I2C_ADDRESS
            if self.phase in ('STATUS', 'VERIFY'):
                self.i2c.writeto(addr, b'\x71')
                self.i2c.readfrom_into(addr, self.status)
                if self.status[0] & 0x80:
                    if self.phase == 'STATUS':
                        self.phase = 'VERIFY'
                        self.deadline = now + config.HYGROMETER_TIMEOUT_S
                    self.next_action = now + config.HYGROMETER_POLL_S
                elif not self.status[0] & 0x08:
                    if self.phase == 'VERIFY':
                        raise OSError('AHT20 calibration not ready')
                    self.i2c.writeto(addr, b'\xBE\x08\x00')
                    self.phase = 'VERIFY'
                    self.next_action = now + 0.02
                    self.deadline = now + config.HYGROMETER_TIMEOUT_S
                else:
                    self.phase = 'TRIGGER'
                    self.next_action = now
                return False
            if self.phase == 'TRIGGER':
                self.i2c.writeto(addr, b'\xAC\x33\x00')
                self.phase = 'READ'
                self.next_action = now + config.HYGROMETER_CONVERSION_S
                self.deadline = now + config.HYGROMETER_TIMEOUT_S
                return False
            self.i2c.readfrom_into(addr, self.data)
            d = self.data
            if d[0] & 0x80:
                self.next_action = now + config.HYGROMETER_POLL_S
                return False
            if not d[0] & 0x08:
                raise OSError('AHT20 calibration lost')
            if self.crc(d[:6]) != d[6]:
                raise OSError('AHT20 CRC mismatch')
            rh = ((d[1] << 12) | (d[2] << 4) | (d[3] >> 4)) * 100 / 1048576
            temp = (((d[3] & 15) << 16) | (d[4] << 8) | d[5]) * 200 / 1048576 - 50
            if not (-40 <= temp <= 85 and 0 <= rh <= 100):
                raise ValueError('AHT20 reading outside operating range')
            s.temperature_c = temp
            s.humidity_pct = rh
            s.last_humidity_update = now
            s.hygrometer_valid = True
            s.hygrometer_status = 'OK'
            s.hygrometer_error = None
            self.phase = 'TRIGGER'
            self.next_action = now + config.HYGROMETER_INTERVAL_S
            self.deadline = None
            return True
        except (OSError, RuntimeError, ValueError) as error:
            self._fail(now, error)
            return False
        finally:
            if locked:
                self.i2c.unlock()
