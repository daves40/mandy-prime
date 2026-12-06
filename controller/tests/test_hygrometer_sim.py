import unittest
from unittest.mock import patch
import config
from core.system_state import SystemState
from controllers.hygrometer_controller import HygrometerController


def frame(temp=25, rh=50):
    h = int(rh * 1048576 / 100)
    t = int((temp + 50) * 1048576 / 200)
    data = bytearray([8, h >> 12, (h >> 4) & 255, ((h & 15) << 4) | (t >> 16), (t >> 8) & 255, t & 255])
    data.append(HygrometerController.crc(data))
    return data


class FakeI2C:
    def __init__(self):
        self.locked = False
        self.available = True
        self.connected = True
        self.calibrated = True
        self.busy = False
        self.frame = frame()
        self.writes = []
        self.reads = 0
        self.attempts = 0

    def try_lock(self):
        self.attempts += 1
        if not self.available or self.locked:
            return False
        self.locked = True
        return True

    def unlock(self):
        assert self.locked
        self.locked = False

    def writeto(self, address, data):
        assert self.locked and address == 0x38
        if not self.connected:
            raise OSError('disconnected')
        self.writes.append(bytes(data))
        if data == b'\xbe\x08\x00':
            self.calibrated = True

    def readfrom_into(self, address, data):
        assert self.locked and address == 0x38
        if not self.connected:
            raise OSError('disconnected')
        self.reads += 1
        if len(data) == 1:
            data[0] = 8 if self.calibrated else 0
        else:
            data[:] = self.frame
            if self.busy:
                data[0] |= 128


class TestHygrometer(unittest.TestCase):
    def setUp(self):
        self.bus = FakeI2C()
        self.s = SystemState()
        self.c = HygrometerController(self.bus, self.s, 0)

    def tick(self, now):
        result = self.c.update(now)
        self.assertFalse(self.bus.locked)
        return result

    def start(self):
        self.tick(1)
        self.tick(1.01)

    def sample(self):
        self.start()
        self.assertTrue(self.tick(1.10))

    def test_decode(self):
        self.sample()
        self.assertAlmostEqual(self.s.temperature_c, 25, places=3)
        self.assertAlmostEqual(self.s.humidity_pct, 50, places=3)
        self.assertTrue(self.s.hygrometer_valid)
        self.assertEqual(self.s.hygrometer_status, 'OK')

    def test_nonblocking_conversion_and_interval(self):
        self.start()
        n = self.bus.reads
        self.assertFalse(self.tick(1.05))
        self.assertEqual(n, self.bus.reads)
        self.assertTrue(self.tick(1.10))
        n = len(self.bus.writes)
        self.tick(2.0)
        self.assertEqual(n, len(self.bus.writes))
        self.tick(3.11)
        self.assertEqual(self.bus.writes[-1], b'\xac\x33\x00')

    def test_calibration(self):
        self.bus.calibrated = False
        self.tick(1)
        self.assertIn(b'\xbe\x08\x00', self.bus.writes)
        self.tick(1.03)
        self.tick(1.04)
        self.assertTrue(self.tick(1.14))

    def test_crc(self):
        self.start()
        self.bus.frame[6] ^= 1
        self.assertFalse(self.tick(1.10))
        self.assertIn('CRC', self.s.hygrometer_error)
        self.assertFalse(self.s.hygrometer_valid)

    def test_missing_and_recovery(self):
        self.bus.connected = False
        self.tick(1)
        self.assertEqual(self.s.hygrometer_status, 'ERROR')
        self.assertIsNone(self.s.fault)
        self.bus.connected = True
        self.tick(6.1)
        self.tick(6.11)
        self.assertTrue(self.tick(6.21))

    def test_motor_pause_and_stale(self):
        self.sample()
        self.s.motor_running = True
        n = self.bus.attempts
        self.tick(10)
        self.assertEqual(n, self.bus.attempts)
        self.assertFalse(self.s.hygrometer_valid)
        self.assertEqual(self.s.hygrometer_status, 'STALE')
        self.s.motor_running = False
        self.tick(10.01)
        self.assertTrue(self.tick(10.11))

    def test_pause_midconversion(self):
        self.start()
        self.s.feeding_active = True
        n = self.bus.attempts
        self.tick(1.12)
        self.assertEqual(n, self.bus.attempts)
        self.s.feeding_active = False
        self.tick(5)
        self.assertEqual(self.bus.writes[-1], b'\xac\x33\x00')
        self.assertTrue(self.tick(5.1))

    def test_busy_timeout(self):
        self.start()
        self.bus.busy = True
        self.tick(1.1)
        self.tick(1.4)
        self.assertIn('timeout', self.s.hygrometer_error)
        self.assertFalse(self.s.hygrometer_valid)

    def test_bus_contention(self):
        self.bus.available = False
        self.assertFalse(self.c.update(1))
        self.assertEqual(self.bus.attempts, 1)
        self.assertEqual(self.bus.reads, 0)
        self.bus.available = True
        self.sample()

    def test_disabled(self):
        with patch.object(config, 'HYGROMETER_ENABLED', False):
            self.tick(10)
            self.assertEqual(self.bus.attempts, 0)
            self.assertEqual(self.s.hygrometer_status, 'DISABLED')

    def test_calibration_loss(self):
        self.start()
        self.bus.frame[0] = 0
        self.tick(1.1)
        self.assertIn('calibration', self.s.hygrometer_error)

    def test_crc_reference(self):
        # AHT20 uses polynomial 0x31, init 0xff, no reflection.
        self.assertEqual(HygrometerController.crc(b'123456789'), 0xF7)


if __name__ == '__main__':
    unittest.main()
