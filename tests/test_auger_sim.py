"""Desktop-only simulation, run from repository root: python3 -m unittest discover -s tests -p test_auger_sim.py"""
import unittest
from unittest.mock import patch
import config
from core.system_state import SystemState
from controllers.auger_controller import AugerController


class Clock:
    t = 1.0
    def monotonic(self):
        return self.t


class Motor:
    throttle = None


class Encoder:
    position = 0


class INA:
    bus_voltage = 5.1
    shunt_voltage = 0.0003
    overflow = False


class Rig:
    def __init__(self):
        self.clock = Clock()
        self.motor, self.encoder, self.ina = Motor(), Encoder(), INA()
        self.s = SystemState()
        self.c = AugerController(self.motor, self.encoder, self.ina, self.s)
        self.mass = 250.0
        self.publish()
        self.move = True
        self.rate = 6.0
        self.fresh = True
        self.bus = 5.1
        self.current = 60
        self.phases = set()

    def publish(self):
        self.s.mass_g = self.mass
        self.s.last_mass_update = self.clock.t
        self.s.load_cell_valid = True

    def tick(self):
        self.clock.t += 0.05
        if self.motor.throttle:
            if self.move:
                self.encoder.position += 50
                self.mass += self.rate * 0.05
            self.ina.shunt_voltage = self.current * 0.0001
        else:
            self.ina.shunt_voltage = 0.0003
        self.ina.bus_voltage = self.bus
        if self.fresh:
            self.publish()
        self.c.update(self.clock.t)
        self.phases.add(self.s.auger_status)

    def until(self, pred, n=2000):
        for _ in range(n):
            if pred():
                return
            self.tick()
        raise AssertionError("Timed out: " + self.s.auger_status)


class TestAuger(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        p = patch('controllers.auger_controller.time.monotonic', self.r.clock.monotonic)
        p.start()
        self.addCleanup(p.stop)

    def start(self):
        self.assertTrue(self.r.c.start(30))

    def run_job(self):
        self.r.until(lambda: not self.r.c.is_busy)

    def test_target(self):
        self.start(); self.run_job()
        self.assertEqual(self.r.s.auger_status, 'COMPLETE')
        self.assertAlmostEqual(self.r.s.flour_added_g, 30, delta=config.AUGER_TOLERANCE_G)
        self.assertIn('COARSE', self.r.phases); self.assertIn('FINE', self.r.phases)
        self.assertIsNone(self.r.motor.throttle)
        self.assertFalse(self.r.s.motor_running)

    def test_no_cell(self):
        self.r.s.load_cell_valid = False
        self.assertFalse(self.r.c.start(30)); self.assertIsNone(self.r.motor.throttle)

    def test_busy(self):
        self.r.s.motor_running = True
        self.assertFalse(self.r.c.start(30))

    def test_stale(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.fresh = False; self.run_job()
        self.assertIn('stale', self.r.s.fault); self.assertIsNone(self.r.motor.throttle)

    def test_jam(self):
        self.r.move = False; self.start(); self.run_job()
        self.assertIn('encoder', self.r.s.fault); self.assertIsNone(self.r.motor.throttle)

    def test_empty(self):
        self.r.rate = 0; self.start(); self.run_job()
        self.assertIn('no flour', self.r.s.fault)

    def test_overcurrent(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.current = 950; self.run_job()
        self.assertIn('High current', self.r.s.fault); self.assertEqual(self.r.s.auger_retry_count, 0)

    def test_retry(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        baseline = self.r.s.auger_baseline_g
        self.r.bus = 4.3; self.r.until(lambda: self.r.s.auger_status == 'RETRY WAIT')
        self.assertIsNone(self.r.motor.throttle)
        self.r.bus = 5.1; self.run_job()
        self.assertEqual(self.r.s.auger_status, 'COMPLETE')
        self.assertEqual(self.r.s.auger_baseline_g, baseline)
        self.assertAlmostEqual(self.r.s.flour_added_g, 30, delta=config.AUGER_TOLERANCE_G)

    def test_persistent_low(self):
        self.r.bus = 4.2; self.start(); self.run_job()
        self.assertIn('Retries exhausted', self.r.s.fault)
        self.assertEqual(self.r.s.auger_retry_count, 2)
        self.assertIsNone(self.r.motor.throttle)

    def test_cancel_retry(self):
        self.r.bus = 4.2; self.start()
        self.assertTrue(self.r.c.stop()); self.r.bus = 5.1
        for _ in range(200): self.r.tick()
        self.assertIsNone(self.r.motor.throttle); self.assertFalse(self.r.s.motor_running)

    def test_overshoot(self):
        self.r.rate = 70; self.start(); self.run_job()
        self.assertIn('overshot', self.r.s.fault)
        self.assertIsNone(self.r.motor.throttle)


if __name__ == '__main__':
    unittest.main()
