"""Desktop simulation with all three real controllers, fake devices and clock."""
import unittest
from unittest.mock import patch
import config
from core.system_state import SystemState
from controllers.pump_controller import PumpController
from controllers.auger_controller import AugerController
from controllers.mixer_controller import MixerController
from services.feeding import FeedingService
from test_pump_sim import Clock, Motor


class INA:
    overflow = False
    bus_voltage = 5.1
    def __init__(self, rig):
        self.rig = rig
    @property
    def shunt_voltage(self):
        r = self.rig
        ma = r.pump_current if r.pump_motor.throttle else (
            60 if r.auger_motor.throttle else (40 if r.mixer_motor.throttle else 3))
        return ma * 0.0001


class Rig:
    def __init__(self):
        self.clock = Clock()
        self.s = SystemState()
        self.s.mode = "MONITORING"
        self.pump_motor, self.auger_motor, self.mixer_motor = Motor(), Motor(), Motor()
        self.ina = INA(self)
        self.pump = PumpController(self.pump_motor, self.ina, self.s)
        self.auger = AugerController(self.auger_motor, self.ina, self.s)
        self.mixer = MixerController(self.mixer_motor, self.ina, self.s)
        self.feed = FeedingService(self.s, self.pump, self.auger, self.mixer)
        self.mass = 250.0
        self.residual = 2.5
        self.dripped = False
        self.pump_current = 500
        self.flour_rate = 6.0
        self.history = []
        self.publish()
    def publish(self):
        self.s.mass_g = self.mass
        self.s.last_mass_update = self.clock.t
        self.s.load_cell_valid = True
    def tick(self):
        self.clock.t += 0.05
        motors = (self.pump_motor, self.auger_motor, self.mixer_motor)
        assert sum(bool(m.throttle) for m in motors) <= 1, 'Overlapping motors'
        if self.pump_motor.throttle:
            self.mass += 1.5 * 0.05
        elif self.s.pump_status == 'SETTLING' and not self.dripped:
            self.mass += self.residual
            self.dripped = True
        if self.auger_motor.throttle:
            self.mass += self.flour_rate * 0.05
        self.publish()
        self.feed.update(self.clock.t)
        assert sum(bool(m.throttle) for m in motors) <= 1, 'Overlapping motors'
        if not self.history or self.history[-1] != self.s.feeding_status:
            self.history.append(self.s.feeding_status)
    def until(self, pred, n=3500):
        for _ in range(n):
            if pred():
                return
            self.tick()
        raise AssertionError('Timed out: ' + self.s.feeding_status)


class TestFeeding(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        for p in (patch('time.monotonic', self.r.clock.monotonic),
                  patch.object(config, 'PUMP_ENABLED', True),
                  patch.object(config, 'AUGER_ENABLED', True),
                  patch.object(config, 'FEEDING_ENABLED', True)):
            p.start(); self.addCleanup(p.stop)
    def finish(self):
        self.assertTrue(self.r.feed.start())
        self.r.until(lambda: not self.r.feed.is_busy)
    def test_water_first_actual_ratio(self):
        self.finish()
        s = self.r.s
        self.assertEqual(self.r.history, ['WATER','FLOUR','MIXING','COMPLETE'])
        self.assertEqual(self.r.pump_motor.starts,1)
        self.assertEqual([x for x in self.r.pump_motor.writes if x], list(config.PUMP_RAMP_STEPS))
        self.assertAlmostEqual(s.water_added_g,config.FEED_WATER_TARGET_G - config.PUMP_CUTOFF_COMPENSATION_G + self.r.residual,delta=0.1)
        self.assertEqual(s.feed_flour_target_g,s.water_added_g)
        self.assertAlmostEqual(s.flour_added_g,s.water_added_g,delta=config.AUGER_TOLERANCE_G)
        self.assertEqual(self.r.mixer_motor.starts,1)
        self.assertFalse(s.motor_running)
    def test_undershoot_adapts(self):
        self.r.residual = 0
        self.finish()
        self.assertEqual(self.r.s.feeding_status,'COMPLETE')
        self.assertAlmostEqual(self.r.s.feed_flour_target_g,config.FEED_WATER_TARGET_G - config.PUMP_CUTOFF_COMPENSATION_G,delta=0.1)
    def test_water_fault_prevents_flour(self):
        self.r.pump_current = 1495
        self.finish()
        self.assertEqual(self.r.s.feeding_status,'FAULT')
        self.assertEqual(self.r.auger_motor.starts,0)
        self.assertEqual(self.r.mixer_motor.starts,0)
    def test_excess_water_prevents_flour(self):
        self.r.residual = 6
        self.finish()
        self.assertEqual(self.r.s.feeding_status,'FAULT')
        self.assertEqual(self.r.auger_motor.starts,0)
    def test_flour_fault_prevents_mixing(self):
        self.r.flour_rate = 0
        self.finish()
        self.assertEqual(self.r.s.feeding_status,'FAULT')
        self.assertEqual(self.r.mixer_motor.starts,0)
    def test_cancel(self):
        self.assertTrue(self.r.feed.start())
        self.r.until(lambda: self.r.pump.is_running)
        self.assertTrue(self.r.feed.stop())
        self.assertIsNone(self.r.pump_motor.throttle)
        self.assertEqual(self.r.s.feeding_status,'STOPPED')
        self.assertFalse(self.r.feed.start())
        self.assertEqual(self.r.auger_motor.starts,0)
    def test_disabled(self):
        with patch.object(config,'FEEDING_ENABLED',False):
            self.assertFalse(self.r.feed.start())
        self.assertEqual(self.r.pump_motor.starts,0)
    def test_unavailable_mass(self):
        self.r.s.load_cell_valid = False
        self.assertFalse(self.r.feed.start())
    def test_flour_target_limits_checked_before_water(self):
        with self.assertRaises(ValueError):
            self.r.feed.start(100)
        self.assertEqual(self.r.pump_motor.starts,0)
    def test_unconfirmed_water_blocks_handoff(self):
        self.assertTrue(self.r.feed.start())
        self.r.until(lambda: self.r.pump.is_running)
        self.r.pump.stop('COMPLETE')  # Even falsely marked complete isn't enough.
        self.r.tick()
        self.assertEqual(self.r.s.feeding_status,'FAULT')
        self.assertEqual(self.r.auger_motor.starts,0)

if __name__ == '__main__':
    unittest.main()
