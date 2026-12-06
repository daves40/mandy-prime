"""Sensor scheduling and interrupted-conversion regression tests (host only)."""
import contextlib
import io
import sys
import types
import unittest
from unittest.mock import patch

import config
from controllers.hygrometer_controller import HygrometerController
from core.sensor_manager import SensorManager
from core.system_state import SystemState
from services.cycle_manager import CycleManager
from services.fermentation import Fermentation
from test_environment_integration_sim import load_source, module
from test_hygrometer_sim import FakeI2C
from test_load_cell_sim import ADC


class FakeToF:
    def __init__(self):
        self.ready = True
        self.error = False
        self.clear_error = False
        self.distance = 12.0
        self.range_status = 0
        self.polls = self.clears = 0

    @property
    def data_ready(self):
        self.polls += 1
        if self.error:
            raise OSError('ToF disconnected')
        return self.ready

    def clear_interrupt(self):
        if self.clear_error:
            raise OSError('ToF clear failed')
        self.clears += 1


class TestToFScheduling(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.s = SystemState()
        self.s.mode = 'MONITORING'
        self.hw = types.SimpleNamespace(tof=FakeToF())
        self.manager = SensorManager(self.hw, self.s, self.now)
        p = patch('time.monotonic', lambda: self.now)
        p.start(); self.addCleanup(p.stop)

    def tick(self, now):
        self.now = now
        return self.manager.update(now)

    def test_normal_batch_discards_first_conversion_and_keeps_schedule(self):
        self.hw.tof.distance = 25.0
        self.assertFalse(self.tick(0))
        self.assertEqual(self.hw.tof.clears, 1)
        self.assertEqual(self.s.tof_samples_taken, 0)
        self.hw.tof.distance = 12.0
        for i in range(config.TOF_NUM_SAMPLES):
            done = self.tick((i+1)*(config.TOF_SAMPLE_DELAY+.001))
            self.assertEqual(done, i == config.TOF_NUM_SAMPLES-1)
        self.assertTrue(self.s.tof_valid)
        self.assertAlmostEqual(self.s.distance_mm, 120+config.TOF_CALIBRATION_OFFSET)
        self.assertEqual(self.s.tof_sample_count, config.TOF_NUM_SAMPLES)
        self.assertFalse(self.s.tof_sampling)
        self.assertEqual(self.s.next_tof_update, config.TOF_INTERVAL)

    def test_no_initial_conversion_releases_reservation_at_timeout(self):
        self.hw.tof.ready = False
        self.assertFalse(self.tick(0))
        self.assertTrue(self.tick(config.TOF_TIMEOUT))
        self.assertFalse(self.s.tof_sampling)
        self.assertFalse(self.s.tof_valid)
        self.assertIsNone(self.s.distance_mm)

    def test_failed_initial_clear_never_accepts_stale_batch(self):
        self.hw.tof.clear_error = True
        self.assertFalse(self.tick(0))
        self.assertFalse(self.tick(config.TOF_TIMEOUT/2))
        self.assertTrue(self.tick(config.TOF_TIMEOUT))
        self.assertEqual(self.s.tof_sample_count, 0)
        self.assertFalse(self.s.tof_valid)
        self.assertFalse(self.s.tof_sampling)

    def test_disconnected_sensor_recovers_at_next_scheduled_batch(self):
        self.hw.tof.error = True
        self.tick(0)
        self.assertTrue(self.tick(config.TOF_TIMEOUT))
        self.hw.tof.error = False
        self.assertFalse(self.tick(config.TOF_INTERVAL-1))
        self.assertFalse(self.s.tof_sampling)
        self.assertFalse(self.tick(config.TOF_INTERVAL))
        self.assertTrue(self.s.tof_sampling)
        self.assertEqual(self.hw.tof.clears, 1)

    def test_invalid_batch_ends_when_minimum_valid_count_impossible(self):
        self.tick(0)
        self.hw.tof.distance = None
        attempts = config.TOF_NUM_SAMPLES-config.TOF_MIN_VALID_SAMPLES+1
        for i in range(attempts):
            done = self.tick((i+1)*(config.TOF_SAMPLE_DELAY+.001))
            self.assertEqual(done, i == attempts-1)
        self.assertFalse(self.s.tof_valid)
        self.assertFalse(self.s.tof_sampling)
        self.assertEqual(self.s.tof_samples_taken, attempts)

    def test_scale_capture_cancels_partial_batch_and_restarts_fresh(self):
        self.tick(0)
        self.tick(.2)
        self.assertEqual(self.s.tof_samples_taken, 1)
        self.s.scale_capture = 'ZERO'
        polls = self.hw.tof.polls
        self.assertFalse(self.tick(.3))
        self.assertFalse(self.s.tof_sampling)
        self.assertEqual(self.s.tof_samples_taken, 0)
        self.assertFalse(self.tick(1))
        self.assertEqual(self.hw.tof.polls, polls)
        self.s.scale_capture = None
        self.assertFalse(self.tick(2))
        self.assertTrue(self.s.tof_sampling)
        self.assertEqual(self.s.tof_samples_taken, 0)
        self.assertEqual(self.hw.tof.clears, 3)

    def test_motor_and_preparation_never_poll_tof(self):
        for name in ('motor_running','feeding_active','dispense_preparing'):
            with self.subTest(name=name):
                setattr(self.s, name, True)
                self.assertFalse(self.tick(0))
                self.assertEqual(self.hw.tof.polls, 0)
                setattr(self.s, name, False)
        for mode in ('STANDBY','RESUMING','STOPPED'):
            self.s.mode = mode
            self.assertFalse(self.tick(0))
        self.assertEqual(self.hw.tof.polls, 0)

    def test_manual_cycle_transition_discards_partial_batch(self):
        stubs = {'supervisor': module('supervisor', runtime=types.SimpleNamespace(serial_bytes_available=1)),
                 'hardware': module('hardware', Hardware=object),
                 'controllers.display_controller': module('controllers.display_controller', DisplayController=object)}
        with patch.dict(sys.modules, stubs):
            main = load_source('sensor_command_main', 'main.py')
        cycles = CycleManager(self.s, Fermentation(self.s))
        with patch.object(config, 'CYCLE_MANUAL_CONTROL', True):
            for command, now in [('f', 0), ('g', 1)]:
                self.tick(now)
                self.assertTrue(self.s.tof_sampling)
                with patch.object(sys, 'stdin', io.StringIO(command)):
                    main.handle_serial_commands(cycles, sensors=self.manager)
                self.assertFalse(self.s.tof_sampling)
        self.assertTrue(cycles.active)


class TestEnvironmentScheduling(unittest.TestCase):
    def setUp(self):
        self.s = SystemState()
        self.s.mode = 'MONITORING'
        self.bus = FakeI2C()
        self.c = HygrometerController(self.bus, self.s, 0)

    def test_short_pause_discards_inflight_environment_conversion(self):
        self.c.update(1)
        self.c.update(1.01)
        self.assertEqual(self.c.phase, 'READ')
        n = self.bus.attempts
        self.c.pause(1.03)
        self.assertEqual(self.bus.attempts, n)
        self.assertEqual(self.c.phase, 'TRIGGER')
        self.assertFalse(self.c.update(1.11))
        self.assertFalse(self.s.hygrometer_valid)
        self.assertEqual(self.bus.writes.count(b'\xac\x33\x00'), 2)
        self.assertTrue(self.c.update(1.21))

    def test_long_pause_expires_environment_without_bus_access(self):
        self.c.update(1)
        self.c.update(1.01)
        self.assertTrue(self.c.update(1.11))
        n = self.bus.attempts
        self.c.pause(1.12+config.HYGROMETER_MAX_AGE_S)
        self.assertFalse(self.s.hygrometer_valid)
        self.assertEqual(self.s.hygrometer_status, 'STALE')
        self.assertEqual(self.bus.attempts, n)

    def test_calibration_verify_restarts_after_pause_without_false_timeout(self):
        self.bus.calibrated = False
        self.c.update(1)
        self.assertEqual(self.c.phase, 'VERIFY')
        self.c.pause(1.01)
        self.assertEqual(self.c.phase, 'STATUS')
        self.c.update(5)
        self.c.update(5.01)
        self.assertTrue(self.c.update(5.11))
        self.assertIsNone(self.s.hygrometer_error)

    def test_no_environment_i2c_during_explicit_capture_or_preparation(self):
        for name, value in [('scale_capture','READ'), ('dispense_preparing', True)]:
            setattr(self.s, name, value)
            self.assertFalse(self.c.update(2))
            setattr(self.s, name, None if name=='scale_capture' else False)
        self.assertEqual(self.bus.attempts, 0)
        self.c.update(3)
        self.c.update(3.01)
        self.assertTrue(self.c.update(3.11))

    def test_main_scale_capture_preempts_real_tof_and_hygrometer(self):
        clock = types.SimpleNamespace(now=0., state=None, sent=False)
        tof, bus, adc = FakeToF(), FakeI2C(), ADC()
        observed = {'captures': 0}
        class EndLoop(Exception): pass
        class Hardware:
            def __init__(self):
                self.tof, self.i2c, self.load_adc = tof, bus, adc
                self.display = self.ina = None
            def stop_motors(self): pass
        class Sensors(SensorManager):
            def __init__(self, hw, state, now):
                super().__init__(hw, state, now)
                clock.state = state
            def cancel_batch(self, now):
                observed['captures'] += 1
                super().cancel_batch(now)
        class Display:
            def __init__(self, d): pass
            def update(self, s, now): pass
        class Serial:
            @property
            def serial_bytes_available(self):
                return int(clock.now>1.05 and not clock.sent and clock.state is not None)
            def read(self, n):
                clock.sent = True
                return 'l'
        serial = Serial()
        def sleep(dt):
            clock.now += dt
            if clock.now > 4: raise EndLoop()
        orig_try = bus.try_lock
        def guarded_try():
            assert clock.state.scale_capture is None
            return orig_try()
        bus.try_lock = guarded_try
        stubs = {'supervisor': module('supervisor', runtime=serial),
                 'hardware': module('hardware', Hardware=Hardware),
                 'core.sensor_manager': module('core.sensor_manager', SensorManager=Sensors),
                 'controllers.display_controller': module('controllers.display_controller', DisplayController=Display)}
        with patch.dict(sys.modules, stubs), patch('time.monotonic', lambda:clock.now), patch.object(config, 'STANDALONE_BUTTON_ENABLED', False, create=True), patch.object(config,'PUMP_ENABLED',False), patch.object(config,'AUGER_ENABLED',False), patch.object(config,'MIXER_ENABLED',False), patch.object(config,'FEEDING_ENABLED',False), patch.object(config,'TIMED_FEED_TEST_ENABLED',False):
            main = load_source('sensor_integration_main','main.py')
            main.time = types.SimpleNamespace(monotonic=lambda:clock.now,sleep=sleep)
            main.sys = types.SimpleNamespace(stdin=serial)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(EndLoop):
                main.main()
        self.assertTrue(clock.sent)
        self.assertEqual(observed['captures'], 1)
        self.assertGreater(adc.reads, 0)
        self.assertIn('# SCALE,',out.getvalue())
        self.assertIn('# ENV,',out.getvalue())
        self.assertTrue(clock.state.tof_sampling)
        self.assertFalse(clock.state.load_cell_valid)
        self.assertIsNone(clock.state.fault)


if __name__ == '__main__':
    unittest.main()
