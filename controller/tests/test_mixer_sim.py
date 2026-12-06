"""Desktop-only fault injection for M1. No physical hardware accessed."""
import unittest
from unittest.mock import patch
from controllers.mixer_controller import MixerController
from core.system_state import SystemState
from tests.test_pump_sim import Clock, Motor, INA


class Rig:
    def __init__(self):
        self.clock = Clock()
        self.motor = Motor()
        self.s = SystemState()
        self.s.mode = "MONITORING"
        self.ina = INA(self)
        self.idle_bus = 5.1
        self.active_bus = 5.0
        self.current = 300
        self.c = MixerController(self.motor, self.ina, self.s)

    def tick(self, dt=.05):
        self.clock.t += dt
        self.c.update(self.clock.t)

    def until(self, predicate, n=500):
        for _ in range(n):
            if predicate():
                return
            self.tick()
        raise AssertionError('Timed out: ' + self.s.mixer_status)


class TestMixerSafety(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        p = patch('controllers.mixer_controller.time.monotonic', self.r.clock.monotonic)
        p.start()
        self.addCleanup(p.stop)

    def start(self):
        self.assertTrue(self.r.c.start(5))

    def off(self):
        self.assertIsNone(self.r.motor.throttle)
        self.assertFalse(self.r.s.motor_running)

    def latched(self, reason):
        self.off()
        self.assertEqual(self.r.s.mixer_status, 'FAULT')
        self.assertIn(reason, self.r.s.fault)
        starts = self.r.motor.starts
        for _ in range(200):
            self.r.tick()
        self.assertFalse(self.r.c.start(5))
        self.assertEqual(self.r.motor.starts, starts)
        self.off()

    def test_normal_completion(self):
        self.start()
        self.r.until(lambda: not self.r.c.is_busy)
        self.off()
        self.assertEqual(self.r.s.mixer_status, 'COMPLETE')
        self.assertIsNone(self.r.s.fault)

    def test_cancel(self):
        self.start()
        self.assertTrue(self.r.c.stop())
        self.off()
        self.assertEqual(self.r.s.mixer_status, 'STOPPED')

    def test_high_current(self):
        self.start()
        self.r.current = 950
        self.r.tick()
        self.latched('High current')

    def test_sustained_overload(self):
        self.start()
        self.r.current = 700
        self.r.until(lambda: not self.r.c.is_busy)
        self.latched('Sustained overload')

    def test_high_voltage(self):
        self.start()
        self.r.active_bus = 6.0
        self.r.tick()
        self.latched('High supply')

    def test_reverse_current(self):
        self.start()
        self.r.current = -150
        self.r.tick()
        self.latched('Reverse supply current')

    def test_invalid_ina(self):
        self.start()
        self.r.ina.overflow = True
        self.r.tick()
        self.latched('Invalid INA219')

    def test_ina_read_error(self):
        self.start()
        self.r.ina.fail = True
        self.r.tick()
        self.latched('simulated INA failure')

    def test_monitor_gap(self):
        self.start()
        self.r.tick(.30)
        self.latched('monitoring delayed')

    def test_low_bus_and_overload_no_retry(self):
        self.start()
        self.r.current = 700
        self.r.active_bus = 4.0
        self.r.tick()
        self.latched('Low bus with elevated current')
        self.assertEqual(self.r.s.mixer_retry_count, 0)

    def test_low_bus_recovers_after_stable_idle(self):
        self.start()
        self.r.active_bus = 4.0
        self.r.tick()
        self.assertEqual(self.r.s.mixer_status, 'RETRY WAIT')
        self.assertIsNone(self.r.motor.throttle)
        self.assertTrue(self.r.s.motor_running)
        self.r.active_bus = 5.0
        self.r.until(lambda: self.r.c.is_running)
        self.assertEqual(self.r.motor.starts, 2)
        self.r.until(lambda: not self.r.c.is_busy)
        self.off()
        self.assertEqual(self.r.s.mixer_status, 'COMPLETE')

    def test_persistent_low_bus_retries_exhausted(self):
        self.r.idle_bus = 4.0
        self.assertTrue(self.r.c.start(5))
        self.r.until(lambda: not self.r.c.is_busy)
        self.latched('Retries exhausted')
        self.assertEqual(self.r.motor.starts, 0)

    def test_cancel_during_retry_never_restarts(self):
        self.start()
        self.r.active_bus = 4.0
        self.r.tick()
        self.assertEqual(self.r.s.mixer_status, 'RETRY WAIT')
        self.assertTrue(self.r.c.stop())
        self.r.active_bus = 5.0
        for _ in range(200):
            self.r.tick()
        self.off()
        self.assertEqual(self.r.motor.starts, 1)

    def test_failed_stop_retains_reservation_and_fault(self):
        self.start()
        self.r.motor.fail_stop = True
        self.assertFalse(self.r.c.stop())
        self.assertEqual(self.r.s.mixer_status, 'STOP FAILED')
        self.assertTrue(self.r.s.motor_running)
        self.assertTrue(self.r.c.is_busy)
        self.assertFalse(self.r.c.start(5))
        self.r.motor.fail_stop = False
        self.assertFalse(self.r.c.stop())
        self.latched('stop failed')

    def test_interlocks(self):
        self.r.s.motor_running = True
        self.assertFalse(self.r.c.start(5))
        self.r.s.motor_running = False
        self.r.s.tof_sampling = True
        self.assertFalse(self.r.c.start(5))
        self.r.s.tof_sampling = False
        self.r.s.fault = 'existing fault'
        self.assertFalse(self.r.c.start(5))
        self.assertEqual(self.r.motor.starts, 0)
        self.off()

    def test_fault_at_completion_not_success(self):
        self.assertTrue(self.r.c.start(.1))
        self.r.tick(.05)
        self.r.current = 950
        self.r.tick(.06)
        self.latched('High current')
