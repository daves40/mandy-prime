"""Desktop-only tests. No hardware is accessed."""
import unittest
from unittest.mock import patch
import config
from core.system_state import SystemState
from controllers.pump_controller import PumpController


class Clock:
    t = 1.0
    def monotonic(self):
        return self.t


class Motor:
    def __init__(self):
        self._throttle = None
        self.fail_stop = False
        self.fail_duty = None
        self.starts = 0
        self.writes = []
    @property
    def throttle(self):
        return self._throttle
    @throttle.setter
    def throttle(self, value):
        if value is None and self.fail_stop:
            raise OSError('simulated stop failure')
        if value is not None and value == self.fail_duty:
            raise OSError('simulated throttle failure')
        if value and not self._throttle:
            self.starts += 1
        self.writes.append(value)
        self._throttle = value


class INA:
    def __init__(self, rig):
        self.rig = rig
        self.overflow = False
        self.fail = False
    @property
    def bus_voltage(self):
        if self.fail:
            raise OSError('simulated INA failure')
        return self.rig.active_bus if self.rig.motor.throttle else self.rig.idle_bus
    @property
    def shunt_voltage(self):
        return (self.rig.current if self.rig.motor.throttle else 3) * 0.0001


class Rig:
    def __init__(self):
        self.clock = Clock()
        self.motor = Motor()
        self.s = SystemState()
        self.s.mode = "MONITORING"
        self.ina = INA(self)
        self.c = PumpController(self.motor, self.ina, self.s)
        self.mass = 280.0
        self.rate = 1.5
        self.residual = 1.0
        self.dripped = False
        self.fresh = True
        self.idle_bus = 5.1
        self.active_bus = 5.0
        self.current = 500
        self.phases = set()
        self.publish()
    def publish(self):
        self.s.mass_g = self.mass
        self.s.last_mass_update = self.clock.t
        self.s.load_cell_valid = True
    def tick(self):
        self.clock.t += 0.05
        if self.motor.throttle:
            self.mass += self.rate * 0.05
        if self.s.pump_status == "SETTLING" and not self.dripped:
            self.mass += self.residual
            self.dripped = True
        if self.fresh:
            self.publish()
        self.c.update(self.clock.t)
        self.phases.add(self.s.pump_status)
    def until(self, pred, n=3000):
        for _ in range(n):
            if pred():
                return
            self.tick()
        raise AssertionError('Timed out: ' + self.s.pump_status)


class TestPump(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        for p in (patch('controllers.pump_controller.time.monotonic', self.r.clock.monotonic),
                  patch.object(config, 'PUMP_ENABLED', True)):
            p.start(); self.addCleanup(p.stop)
    def start(self):
        self.assertTrue(self.r.c.start(30))
    def finish(self):
        self.r.until(lambda: not self.r.c.is_busy)
    def assert_off(self):
        self.assertIsNone(self.r.motor.throttle)
        self.assertFalse(self.r.s.motor_running)
    def test_target(self):
        self.r.s.flour_added_g = 30
        self.start(); self.finish()
        self.assertEqual(self.r.s.pump_status, 'COMPLETE')
        self.assertAlmostEqual(self.r.s.water_added_g, 30, delta=0.1)
        self.assertEqual(self.r.s.flour_added_g, 30)
        self.assertIn('RAMPING', self.r.phases)
        self.assertIn('DISPENSING', self.r.phases)
        self.assertEqual([x for x in self.r.motor.writes if x], list(config.PUMP_RAMP_STEPS))
        self.assertEqual(self.r.motor.starts, 1)
        self.assertAlmostEqual(self.r.s.pump_residual_g, 1.0, delta=0.01)
        self.assertTrue(self.r.s.pump_mass_confirmed); self.assert_off()
    def test_disabled(self):
        with patch.object(config,'PUMP_ENABLED',False):
            self.assertFalse(self.r.c.start(30)); self.assert_off()
    def test_no_cell(self):
        self.r.s.load_cell_valid = False
        self.assertFalse(self.r.c.start(30)); self.assert_off()
    def test_busy(self):
        self.r.s.motor_running = True
        self.assertFalse(self.r.c.start(30)); self.assertIsNone(self.r.motor.throttle)
    def test_stale(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.fresh = False; self.finish()
        self.assertIn('stale', self.r.s.fault); self.assert_off()
    def test_no_flow(self):
        self.r.rate = 0; self.start(); self.finish()
        self.assertIn('No water', self.r.s.fault); self.assert_off()
    def test_startup_fault(self):
        self.r.current = 1494.9; self.r.active_bus = 4.212
        self.start(); self.finish()
        self.assertIn('High current', self.r.s.fault)
        self.assertEqual(self.r.s.pump_retry_count, 0); self.assertEqual(self.r.motor.starts, 1); self.assert_off()
    def test_active_low_voltage(self):
        self.r.active_bus = 4.2; self.start(); self.finish()
        self.assertIn('Low bus', self.r.s.fault); self.assertEqual(self.r.s.pump_retry_count, 0); self.assert_off()
    def test_idle_retry(self):
        self.r.idle_bus = 4.2; self.start()
        self.assertEqual(self.r.s.pump_status,'RETRY WAIT'); self.assertIsNone(self.r.motor.throttle)
        self.r.idle_bus = 5.1; self.finish()
        self.assertEqual(self.r.s.pump_status,'COMPLETE'); self.assert_off()
    def test_post_run_low_voltage_latches(self):
        self.start(); self.r.until(lambda: self.r.s.pump_status == 'SETTLING')
        self.r.idle_bus = 4.2; self.finish()
        self.assertEqual(self.r.s.pump_status,'FAULT')
        self.assertEqual(self.r.motor.starts,1); self.assert_off()
    def test_accepted_overshoot(self):
        self.r.residual = 2.5
        self.start(); self.finish()
        self.assertEqual(self.r.s.pump_status,'COMPLETE')
        self.assertAlmostEqual(self.r.s.water_added_g,31.5,delta=0.1)
        self.assertEqual(self.r.motor.starts,1)
    def test_accepted_undershoot_no_topup(self):
        self.r.residual = 0
        self.start(); self.finish()
        self.assertEqual(self.r.s.pump_status,'COMPLETE')
        self.assertAlmostEqual(self.r.s.water_added_g,29,delta=0.1)
        self.assertEqual(self.r.motor.starts,1)
    def test_excessive_residual(self):
        self.r.residual = 5
        self.start(); self.finish()
        self.assertIn('overshot',self.r.s.fault)
        self.assertFalse(self.r.s.pump_mass_confirmed); self.assert_off()
    def test_undershoot_fault(self):
        with patch.object(config,'PUMP_CUTOFF_COMPENSATION_G',5):
            self.r.residual = 0
            self.start(); self.finish()
        self.assertIn('undershot',self.r.s.fault)
        self.assertEqual(self.r.motor.starts,1); self.assert_off()
    def test_on_time_limit(self):
        self.r.rate = 0.5
        self.start(); self.finish()
        self.assertIn('energized time limit',self.r.s.fault); self.assert_off()
    def test_persistent_idle_low(self):
        self.r.idle_bus = 4.2; self.start(); self.finish()
        self.assertIn('Retries exhausted',self.r.s.fault); self.assertEqual(self.r.motor.starts,0); self.assert_off()
    def test_cancel_retry(self):
        self.r.idle_bus = 4.2; self.start(); self.assertTrue(self.r.c.stop())
        self.r.idle_bus = 5.1
        for _ in range(200): self.r.tick()
        self.assertEqual(self.r.motor.starts,0); self.assert_off()
    def test_overshoot(self):
        self.r.rate = 140; self.start(); self.finish()
        self.assertIn('overshot',self.r.s.fault); self.assertFalse(self.r.s.pump_mass_confirmed); self.assert_off()
    def test_sustained_overload(self):
        self.r.current = 700; self.start(); self.finish()
        self.assertIn('sustained overload',self.r.s.fault); self.assert_off()
    def test_sensor_failure(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.ina.fail = True; self.finish(); self.assertIn('INA failure',self.r.s.fault); self.assert_off()
    def test_stop_failure(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.motor.fail_stop = True; self.assertFalse(self.r.c.stop())
        self.assertEqual(self.r.s.pump_status,'STOP FAILED'); self.assertTrue(self.r.s.motor_running)
        self.assertFalse(self.r.c.start(30))
    def test_mass_loss(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.mass -= 10; self.finish(); self.assertIn('Mass decreased',self.r.s.fault); self.assert_off()
    def test_monitor_gap(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.clock.t += 0.3; self.r.publish(); self.r.c.update(self.r.clock.t)
        self.assertIn('monitoring delayed',self.r.s.fault); self.assert_off()


    def test_ramp_dwell_and_single_start(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.assertEqual(self.r.s.pump_status, 'RAMPING')
        self.assertEqual(self.r.motor.throttle, 0.65)
        start = self.r.clock.t
        for _ in range(4):
            self.r.clock.t += 0.01
            self.r.publish(); self.r.c.update(self.r.clock.t)
            self.assertEqual(self.r.motor.throttle, 0.65)
        self.r.clock.t += 0.006
        self.r.publish(); self.r.c.update(self.r.clock.t)
        self.assertEqual(self.r.motor.throttle, 0.75)
        self.r.until(lambda: self.r.s.pump_status == 'DISPENSING')
        self.assertLess(self.r.clock.t - start, config.PUMP_RAMP_MAX_S)
        self.assertEqual(self.r.motor.starts, 1)
        self.assertEqual([x for x in self.r.motor.writes if x], list(config.PUMP_RAMP_STEPS))
        self.finish(); self.assert_off()

    def test_ramp_overcurrent_no_restart(self):
        self.start(); self.r.until(lambda: self.r.motor.throttle == 0.75)
        self.r.current = 920
        self.finish(); self.assertIn('High current', self.r.s.fault)
        self.assertEqual(self.r.motor.starts, 1)
        self.assertEqual(self.r.s.pump_retry_count, 0); self.assert_off()

    def test_ramp_gap_above_75ms(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.clock.t += 0.08; self.r.publish(); self.r.c.update(self.r.clock.t)
        self.assertIn('monitoring delayed', self.r.s.fault)
        self.assertEqual(self.r.motor.starts, 1); self.assert_off()

    def test_ramp_deadline(self):
        with patch.object(config, 'PUMP_RAMP_MAX_S', 0.12):
            self.start(); self.finish()
        self.assertIn('ramp deadline', self.r.s.fault)
        self.assertNotIn(1.0, self.r.motor.writes); self.assert_off()

    def test_cutoff_during_ramp(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.r.mass = self.r.s.pump_baseline_g + 29.0
        self.r.rate = 0.0
        self.r.tick(); self.assertEqual(self.r.s.pump_status, 'SETTLING')
        self.finish(); self.assertEqual(self.r.s.pump_status, 'COMPLETE')
        self.assertNotIn(1.0, self.r.motor.writes)
        self.assertEqual(self.r.motor.starts, 1); self.assert_off()

    def test_cancel_during_ramp(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        self.assertTrue(self.r.c.stop())
        for _ in range(20): self.r.tick()
        self.assertEqual(self.r.s.pump_status, 'STOPPED')
        self.assertEqual([x for x in self.r.motor.writes if x], [0.65]); self.assert_off()

    def test_ramp_write_failure(self):
        self.r.motor.fail_duty = 0.85
        self.start(); self.finish()
        self.assertIn('throttle failure', self.r.s.fault)
        self.assertEqual([x for x in self.r.motor.writes if x], [0.65, 0.75])
        self.assertEqual(self.r.s.pump_retry_count, 0); self.assert_off()

    def test_invalid_ramp_config(self):
        with patch.object(config, 'PUMP_RAMP_STEPS', (0.65, 1.0, 0.95)):
            self.start(); self.finish()
        self.assertIn('Invalid pump ramp', self.r.s.fault)
        self.assertEqual(self.r.motor.starts, 0); self.assert_off()

    def test_slow_power_read_during_ramp(self):
        self.start(); self.r.until(lambda: self.r.c.is_running)
        original = self.r.c._power
        def slow_power(idle=False):
            self.r.clock.t += 0.08
            return original(idle)
        with patch.object(self.r.c, '_power', slow_power):
            self.r.tick()
        self.assertIn('monitoring delayed', self.r.s.fault)
        self.assertEqual([x for x in self.r.motor.writes if x], [0.65]); self.assert_off()

if __name__ == '__main__':
    unittest.main()
