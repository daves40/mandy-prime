import unittest
from unittest.mock import patch
import config
from core.system_state import SystemState
from controllers.load_cell_controller import LoadCellController
from controllers.mass_feedback import read_mass
from core.feed_runtime import FeedRuntime
from services.fermentation import Fermentation
from services.cycle_manager import CycleManager
from test_feeding_sim import Rig


class ADC:
    def __init__(self):
        self.raw = 100000
        self.ready = True
        self.error = False
        self.reads = 0
    def available(self):
        if self.error:
            raise OSError('ADC disconnected')
        return self.ready
    def read(self):
        self.reads += 1
        return self.raw


class TestScale(unittest.TestCase):
    def setUp(self):
        self.t = 1.0
        self.adc = ADC()
        self.s = SystemState()
        self.s.mode = "MONITORING"
        for p in (patch('time.monotonic', lambda: self.t), patch.object(config, 'LOAD_CELL_COUNTS_PER_G', None)):
            p.start(); self.addCleanup(p.stop)
        self.c = LoadCellController(self.adc, self.s, self.t)
        self.t += 1.1
        self.c.idle()
    def tick(self, n=1):
        for _ in range(n):
            self.t += 0.025
            if self.c.is_busy:
                self.c.update(self.t)
    def read(self):
        self.assertTrue(self.c.begin('READ', self.t))
        self.tick(2)
        self.assertFalse(self.c.is_busy)
    def calibrate(self, signed=1):
        self.assertTrue(self.c.begin('ZERO', self.t))
        self.tick(config.LOAD_CELL_CAL_SAMPLES + 1)
        self.assertFalse(self.s.load_cell_valid)
        self.adc.raw += signed * 100000
        self.assertTrue(self.c.begin('KNOWN', self.t))
        self.tick(config.LOAD_CELL_CAL_SAMPLES + 1)
        self.assertFalse(self.s.load_cell_valid)
        self.assertEqual(self.s.load_cell_status, 'READY')
        self.read()
        self.assertAlmostEqual(self.s.mass_g, config.LOAD_CELL_CAL_WEIGHT_G)
        self.c.idle()
    def test_raw_not_mass(self):
        self.assertIsNone(self.s.load_cell_raw)
        self.read()
        self.assertEqual(self.s.load_cell_raw, 100000)
        self.assertFalse(self.s.load_cell_valid)
        with self.assertRaises(RuntimeError): read_mass(self.s, self.t)
    def test_first_conversion_discarded_and_idle_invalidates(self):
        self.c.zero = 100000
        self.c.factor = 1000
        self.adc.raw = 900000  # Old conversion left in ADC while idle.
        self.assertTrue(self.c.begin('READ', self.t))
        self.tick()
        self.assertEqual(self.adc.reads, 1)
        self.assertTrue(self.c.is_busy)
        self.assertFalse(self.s.load_cell_valid)
        self.assertIsNone(self.s.load_cell_raw)
        self.adc.raw = 125000
        self.tick()
        self.assertEqual(self.adc.reads, 2)
        self.assertFalse(self.c.is_busy)
        self.assertAlmostEqual(read_mass(self.s, self.t)[0], 25)
        self.c.idle()
        self.assertFalse(self.s.load_cell_valid)
        self.assertIsNone(self.s.mass_g)
        self.assertIsNone(self.s.last_mass_update)
        self.assertEqual(self.c.factor, 1000)
        self.assertEqual(self.c.zero, 100000)
        with self.assertRaises(RuntimeError):
            read_mass(self.s, self.t)

    def test_cancel_read_preserves_calibration(self):
        self.c.zero = 100000
        self.c.factor = 1000
        self.assertTrue(self.c.begin('READ', self.t))
        self.tick()
        self.assertTrue(self.c.cancel())
        self.assertFalse(self.c.is_busy)
        self.assertFalse(self.s.load_cell_valid)
        self.assertEqual(self.c.zero, 100000)
        self.assertEqual(self.c.factor, 1000)

    def test_calibration_and_mass(self):
        self.calibrate()
        self.adc.raw = 130000
        self.read()
        self.assertAlmostEqual(read_mass(self.s, self.t)[0], config.LOAD_CELL_CAL_WEIGHT_G * .3)
    def test_negative_factor(self):
        self.calibrate(-1)
        self.adc.raw = 70000
        self.read()
        self.assertAlmostEqual(self.s.mass_g, config.LOAD_CELL_CAL_WEIGHT_G * .3)
    def test_stale(self):
        self.calibrate()
        self.adc.ready = False
        self.assertTrue(self.c.begin('READ', self.t))
        self.tick(25)
        self.assertFalse(self.s.load_cell_valid)
        self.assertEqual(self.s.load_cell_status, 'READ ERROR')
    def test_disconnect(self):
        self.calibrate()
        self.adc.error = True
        self.read()
        self.assertFalse(self.s.load_cell_valid)
        self.assertEqual(self.s.load_cell_status, 'ERROR')
    def test_saturation(self):
        self.calibrate()
        self.adc.raw = 8388607
        self.read()
        self.assertFalse(self.s.load_cell_valid)
    def test_busy_rejects_cal(self):
        self.s.motor_running = True
        self.assertFalse(self.c.begin('ZERO', self.t))
    def test_known_requires_zero(self):
        self.assertFalse(self.c.begin('KNOWN', self.t))
    def test_failed_calibration(self):
        self.assertTrue(self.c.begin('ZERO', self.t))
        self.tick(config.LOAD_CELL_CAL_SAMPLES + 1)
        self.assertTrue(self.c.begin('KNOWN', self.t))
        self.tick(config.LOAD_CELL_CAL_SAMPLES + 1)
        self.assertFalse(self.s.load_cell_valid)
        self.assertIsNone(self.c.factor)
        self.assertFalse(self.c.is_busy)
        self.assertEqual(self.s.load_cell_status, 'CAL ERROR')
    def test_cancel_needs_zero(self):
        self.calibrate()
        self.c.begin('ZERO', self.t)
        self.c.cancel()
        self.tick()
        self.assertFalse(self.s.load_cell_valid)
        self.assertIsNone(self.c.zero)
    def test_stored_factor_requires_new_zero(self):
        with patch.object(config, 'LOAD_CELL_COUNTS_PER_G', 1000):
            self.c = LoadCellController(self.adc, self.s, self.t)
            self.t += 1.1
            self.tick()
            self.assertFalse(self.s.load_cell_valid)
            self.c.begin('ZERO', self.t)
            self.tick(config.LOAD_CELL_CAL_SAMPLES+1)
            self.assertFalse(self.s.load_cell_valid)
            self.assertEqual(self.s.load_cell_status, 'READY')
            self.read()
            self.assertTrue(self.s.load_cell_valid)
            self.assertEqual(self.s.mass_g, 0)


class TestIntegratedFeed(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        for p in (patch('time.monotonic', self.r.clock.monotonic), patch.object(config, 'PUMP_ENABLED', True), patch.object(config, 'AUGER_ENABLED', True), patch.object(config, 'FEEDING_ENABLED', True), patch.object(config, 'LOAD_CELL_COUNTS_PER_G', 1000)):
            p.start(); self.addCleanup(p.stop)
        r = self.r
        self.adc = ADC()
        self.scale = LoadCellController(self.adc, r.s, r.clock.t)
        self.scale.zero = 100000
        self.scale.next_poll = r.clock.t
        self.fermentation = Fermentation(r.s)
        self.cycles = CycleManager(r.s, self.fermentation)
        self.runtime = FeedRuntime(r.s, self.scale, self.cycles, r.pump, r.auger, r.feed)
        self.scale.idle()
    def publish(self):
        self.adc.raw = 100000 + self.r.mass * 1000
        self.scale.update(self.r.clock.t)
    def tick(self):
        r = self.r
        r.clock.t += 0.025
        if r.pump_motor.throttle:
            r.mass += 1.5 * 0.025
        elif r.s.pump_status == 'SETTLING' and not r.dripped:
            r.mass += r.residual
            r.dripped = True
        if r.auger_motor.throttle:
            r.mass += 6 * 0.025
        self.runtime.update(r.clock.t)
        if self.runtime.is_busy and r.s.feeding_status != 'MIXING':
            self.publish()
        else:
            self.scale.idle()
        self.assertLessEqual(sum(bool(m.throttle) for m in (r.pump_motor,r.auger_motor,r.mixer_motor)),1)
    def until(self, predicate):
        for _ in range(6000):
            if predicate(): return
            self.tick()
        self.fail('timeout')
    def test_complete_from_adc_to_cycle(self):
        self.assertTrue(self.runtime.start('b'))
        self.assertFalse(self.cycles.feeding)
        self.assertEqual(self.r.pump_motor.starts, 0)
        self.until(lambda: not self.runtime.preparing)
        self.assertTrue(self.cycles.feeding)
        self.until(lambda: not self.runtime.is_busy)
        s = self.r.s
        self.assertEqual(s.feeding_status, 'COMPLETE')
        self.assertEqual(s.cycle_status, 'SETTLING')
        self.assertFalse(self.cycles.feeding)
        self.assertEqual(s.feed_flour_target_g, s.water_added_g)
        self.assertAlmostEqual(s.flour_added_g, s.water_added_g, delta=0.5)
    def test_adc_loss_stops_water(self):
        self.assertTrue(self.runtime.start('b'))
        self.until(lambda: self.r.pump.is_running)
        self.adc.error = True
        self.until(lambda: not self.runtime.is_busy)
        self.assertIsNone(self.r.pump_motor.throttle)
        self.assertEqual(self.r.auger_motor.starts, 0)
        self.assertTrue(self.cycles.feeding)
        self.assertEqual(self.r.s.feeding_status, 'FAULT')
    def test_cancel_partial(self):
        self.assertTrue(self.runtime.start('b'))
        self.until(lambda: self.r.pump.is_running)
        self.runtime.stop()
        self.assertIsNone(self.r.pump_motor.throttle)
        self.assertTrue(self.cycles.feeding)
        self.assertIsNotNone(self.r.s.fault)
    def test_auto_tare_full_feed_preserves_slope_and_ingredient_totals(self):
        self.runtime.auto_tare = True
        self.assertTrue(self.runtime.start('b'))
        self.assertTrue(self.runtime.preparing)
        self.assertFalse(self.cycles.feeding)
        self.assertEqual(self.r.pump_motor.starts, 0)
        self.until(lambda: not self.runtime.preparing)
        self.assertEqual(self.scale.zero, 350000)
        self.assertEqual(self.scale.factor, 1000)
        self.assertTrue(self.cycles.feeding)
        self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.r.s.feeding_status, 'COMPLETE')
        self.assertAlmostEqual(self.r.s.water_added_g, self.r.s.flour_added_g, delta=config.AUGER_TOLERANCE_G)
        self.assertEqual(self.scale.zero, 350000)
        self.assertEqual(self.r.mixer_motor.starts, 1)
    def test_auto_tare_individual_water_and_flour(self):
        self.runtime.auto_tare = True
        for cmd, motor in [('w', self.r.pump_motor), ('a', self.r.auger_motor)]:
            expected = 100000 + self.r.mass * 1000
            self.assertTrue(self.runtime.start(cmd))
            self.until(lambda: not self.runtime.preparing)
            self.assertAlmostEqual(self.scale.zero, expected)
            self.until(lambda: not self.runtime.is_busy)
            self.assertGreater(motor.starts, 0)
            self.assertIsNone(self.r.s.fault)
    def test_auto_tare_cancel_no_motion_no_cycle(self):
        self.runtime.auto_tare = True
        self.assertTrue(self.runtime.start('b'))
        self.runtime.stop()
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.cycles.feeding)
        self.assertIsNone(self.r.s.fault)
        self.assertEqual(self.scale.zero, 100000)
        self.assertEqual(self.r.pump_motor.starts, 0)
    def test_auto_tare_unstable_no_motion_no_latch(self):
        self.runtime.auto_tare = True
        self.assertTrue(self.runtime.start('b'))
        for i in range(200):
            self.r.mass = 250 + (i % 2) * 2
            self.tick()
            if not self.runtime.is_busy:
                break
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.cycles.feeding)
        self.assertIsNone(self.r.s.fault)
        self.assertEqual(self.scale.zero, 100000)
        self.assertEqual(self.scale.factor, 1000)
        self.assertEqual(self.r.pump_motor.starts, 0)
    def test_auto_tare_adc_failure_no_motion(self):
        self.runtime.auto_tare = True
        self.assertTrue(self.runtime.start('a'))
        self.adc.error = True
        self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.r.auger_motor.starts, 0)
        self.assertEqual(self.scale.factor, 1000)
        self.assertIsNone(self.r.s.fault)
    def test_auto_tare_new_sample_shift_rejected(self):
        self.runtime.auto_tare = True
        self.assertTrue(self.runtime.start('w'))
        self.until(lambda: self.runtime.tare_committed)
        self.r.mass += 2
        self.publish()
        self.r.clock.t += .025
        self.publish()
        self.runtime.update(self.r.clock.t)
        self.assertFalse(self.runtime.is_busy)
        self.assertEqual(self.r.pump_motor.starts, 0)
        self.assertEqual(self.scale.factor, 1000)

    def test_stale_mass_never_starts_motor_without_fresh_conversion(self):
        self.r.publish()
        self.r.clock.t += 1
        self.adc.ready = False
        self.assertTrue(self.runtime.start('b'))
        self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.r.pump_motor.starts, 0)
        self.assertEqual(self.r.auger_motor.starts, 0)
        self.assertFalse(self.cycles.feeding)
    def test_disabled_auger(self):
        with patch.object(config, 'AUGER_ENABLED', False):
            self.assertFalse(self.runtime.start('a'))
        self.assertEqual(self.r.auger_motor.starts, 0)

class TestMainWeighedIntegration(unittest.TestCase):
    def test_actual_main_dispatches_B_and_cancels_X(self):
        import contextlib
        import io
        import sys
        import types
        from test_environment_integration_sim import module, load_source
        from test_timed_feed_sim import Motor
        clock = types.SimpleNamespace(t=0.0)
        observed = types.SimpleNamespace(state=None, stopped=False, displays=0, sensors=0, pauses=0)
        adc = ADC()
        motors = [Motor() for _ in range(4)]
        class EndLoop(Exception): pass
        def monotonic():
            clock.t += .001
            assert sum(bool(m.throttle) for m in motors) <= 1
            if motors[1].throttle:
                adc.raw += 2
            return clock.t
        def sleep(dt):
            assert not any(m.throttle for m in motors)
            clock.t += dt
            if clock.t > 15:
                raise EndLoop()
        class Hardware:
            def __init__(self):
                self.i2c = self.display = None
                self.mixer_motor, self.pump_motor, self.auger_motor = motors[:3]
                self.load_adc = adc
                self.ina = types.SimpleNamespace(bus_voltage=5.1, shunt_voltage=.0003, overflow=False)
            def stop_motors(self):
                for m in motors: m.throttle = None
                observed.stopped = True
        class Sensors:
            def __init__(self, hw, state, now): observed.state = state
            def update(self, now):
                assert not observed.state.motor_running
                observed.sensors += 1
                return False
        class Display:
            def __init__(self, d): pass
            def update(self, s, now):
                assert not s.motor_running
                observed.displays += 1
        class Env:
            def pause(self, now):
                if observed.state.motor_running:
                    observed.pauses += 1
            def __init__(self, *args): pass
            def update(self, now):
                assert not observed.state.motor_running
                return False
        class Serial:
            def __init__(self): self.sent = []
            @property
            def serial_bytes_available(self):
                s = observed.state
                if s is None: return 0
                if not self.sent: return 1
                if self.sent == ['z'] and s.load_cell_status == 'READY': return 1
                if self.sent == ['z','b'] and motors[1].throttle: return 1
                return 0
            def read(self, n):
                c = ['z','b','x'][len(self.sent)]
                self.sent.append(c)
                return c
        serial = Serial()
        stubs = {'supervisor':module('supervisor',runtime=serial), 'hardware':module('hardware',Hardware=Hardware), 'core.sensor_manager':module('core.sensor_manager',SensorManager=Sensors), 'controllers.display_controller':module('controllers.display_controller',DisplayController=Display), 'controllers.hygrometer_controller':module('controllers.hygrometer_controller',HygrometerController=Env)}
        with patch.dict(sys.modules,stubs), patch.object(config, "STANDALONE_BUTTON_ENABLED", False, create=True), patch('time.monotonic',monotonic), patch.object(config,'PUMP_ENABLED',True), patch.object(config,'AUGER_ENABLED',True), patch.object(config,'FEEDING_ENABLED',True), patch.object(config,'LOAD_CELL_COUNTS_PER_G',1000), patch.object(config,'TIMED_FEED_TEST_ENABLED',False):
            m = load_source('main_weighed_smoke','main.py')
            m.time = types.SimpleNamespace(monotonic=monotonic,sleep=sleep)
            m.sys = types.SimpleNamespace(stdin=serial)
            with contextlib.redirect_stdout(io.StringIO()), self.assertRaises(EndLoop):
                m.main()
        self.assertEqual(serial.sent,['z','b','x'])
        self.assertTrue(observed.stopped)
        self.assertGreater(observed.pauses, 0)
        self.assertGreater(observed.displays,0)
        self.assertEqual(motors[1].starts,1)
        self.assertEqual(motors[0].starts,0)
        self.assertEqual(motors[2].starts,0)
        self.assertEqual(observed.state.feeding_status,'STOPPED')
        self.assertTrue(all(m.throttle is None for m in motors))
