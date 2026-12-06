"""Host simulation of the timed test with mocked motors, clock, INA and encoder."""
import contextlib
import io
import types
import unittest
from unittest.mock import patch
import config
from core.system_state import SystemState
import controllers.timed_feed_controller as module

class Motor:
    def __init__(self):
        self._throttle = None
        self.fail_stop = False
        self.starts = 0
        self.writes = []
    @property
    def throttle(self):
        return self._throttle
    @throttle.setter
    def throttle(self, value):
        if value is None and self.fail_stop:
            raise OSError('simulated stop failure')
        if value and not self._throttle:
            self.starts += 1
        self.writes.append(value)
        self._throttle = value



class Rig:
    def __init__(self):
        self.now = 1.0
        self.pump, self.auger = Motor(), Motor()
        self.encoder = types.SimpleNamespace(position=0)
        self.ina = types.SimpleNamespace(bus_voltage=5.1, shunt_voltage=0.0003, overflow=False)
        self.s = SystemState()
        self.s.mode = "MONITORING"
        self.c = module.TimedFeedController(self.pump, self.auger, self.ina, self.s)
        self.motion = True
        self.trace = []
    def tick(self, dt=0.005):
        self.now += dt
        if self.auger.throttle and self.motion:
            self.encoder.position += 2
        self.c.update(self.now)
        assert not (self.pump.throttle and self.auger.throttle)
        self.trace.append((self.now, self.pump.throttle, self.auger.throttle, self.c.status))
    def until(self, status):
        for _ in range(3000):
            if self.c.status == status:
                return
            self.tick()
        raise AssertionError(self.c.status)


@patch.object(config, "TIMED_FEED_TEST_ENABLED", True)
class TestTimedFeed(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.clock = patch.object(module, 'time', types.SimpleNamespace(monotonic=lambda: self.r.now))
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__()
        self.addCleanup(self.output.__exit__, None, None, None)
    def start(self, status='RAMPING'):
        self.assertTrue(self.r.c.start())
        self.r.until(status)
    def assert_off(self):
        self.assertIsNone(self.r.pump.throttle)
        self.assertIsNone(self.r.auger.throttle)
    def test_sequence_no_mass_and_durations(self):
        r = self.r
        self.start('COMPLETE')
        self.assert_off()
        self.assertFalse(r.s.motor_running)
        self.assertEqual([v for v in r.pump.writes if v], list(config.PUMP_RAMP_STEPS))
        self.assertEqual([v for v in r.auger.writes if v], [1.0])
        self.assertEqual(r.pump.starts, 1)
        self.assertEqual(r.auger.starts, 1)
        self.assertIsNone(r.s.mass_g)
        self.assertFalse(r.s.load_cell_valid)
        self.assertEqual(r.s.water_added_g, 0)
        self.assertEqual(r.s.flour_added_g, 0)
        self.assertEqual(r.s.feeding_status, 'IDLE')
        self.assertEqual(r.s.cycle_status, 'UNTRACKED')
        full = [t for t,p,a,s in r.trace if p == 1.0]
        auger = [t for t,p,a,s in r.trace if a]
        self.assertAlmostEqual(full[-1]-full[0], 3, delta=0.02)
        self.assertAlmostEqual(auger[-1]-auger[0], 3, delta=0.02)
        self.assertGreaterEqual(auger[0]-full[-1], 1)
    def test_cancel_ramp(self):
        self.start()
        self.assertTrue(self.r.c.stop())
        self.r.tick()
        self.assert_off()
        self.assertEqual(self.r.c.status, 'STOPPED')
        self.assertEqual(self.r.auger.starts, 0)
    def test_cancel_gap(self):
        self.start('GAP')
        self.r.c.stop()
        self.r.tick(2)
        self.assert_off()
        self.assertEqual(self.r.auger.starts, 0)
    def test_cancel_auger(self):
        self.start('AUGER')
        self.r.c.stop()
        self.assert_off()
    def test_busy_and_disabled_rejections(self):
        for attr in ('motor_running', 'feeding_active', 'tof_sampling', 'overflow_warning', 'fault'):
            setattr(self.r.s, attr, True)
            self.assertFalse(self.r.c.start())
            setattr(self.r.s, attr, None if attr == 'fault' else False)
        with patch.object(config, 'TIMED_FEED_TEST_ENABLED', False):
            self.assertFalse(self.r.c.start())
        self.assert_off()
    def test_low_bus_latches_no_restart(self):
        self.start()
        self.r.ina.bus_voltage = 4.3
        self.r.tick(0.01)
        self.assertEqual(self.r.c.status, 'FAULT')
        self.assert_off()
        self.assertFalse(self.r.c.start())
        self.assertEqual(self.r.auger.starts, 0)
    def test_high_current(self):
        self.start()
        self.r.ina.shunt_voltage = 0.10
        self.r.tick(0.01)
        self.assertEqual(self.r.c.status, 'FAULT')
        self.assert_off()
    def test_sustained_auger_overload(self):
        self.start('AUGER')
        self.r.ina.shunt_voltage = 0.020
        self.r.until('FAULT')
        self.assertIn('overload', self.r.s.fault)
        self.assert_off()
    def test_sustained_pump_overload(self):
        self.start()
        self.r.ina.shunt_voltage = 0.070
        self.r.until('FAULT')
        self.assertIn('overload', self.r.s.fault)
        self.assert_off()
        self.assertEqual(self.r.auger.starts, 0)
    def test_pump_monitor_gap(self):
        self.start()
        self.r.tick(0.080)
        self.assertIn('monitoring delayed', self.r.s.fault)
        self.assert_off()
    def test_no_encoder_bounded_timed_run(self):
        self.r.motion = False
        self.start('COMPLETE')
        self.assertIsNone(self.r.s.fault)
        self.assert_off()
    def test_stop_failure_keeps_reservation(self):
        self.start()
        self.r.pump.fail_stop = True
        self.assertFalse(self.r.c.stop())
        self.assertTrue(self.r.c.is_busy)
        self.assertTrue(self.r.s.motor_running)
        self.assertEqual(self.r.c.status, 'STOP FAILED')
        self.assertIsNone(self.r.auger.throttle)
        self.r.pump.fail_stop = False
        self.r.c.stop()
        self.assert_off()
        self.assertEqual(self.r.c.status, 'FAULT')
        self.assertFalse(self.r.c.start())
    def test_invalid_duration(self):
        with patch.object(config, 'TIMED_FEED_AUGER_S', 6):
            self.assertFalse(self.r.c.start())
        self.assert_off()
    def test_idle_current_preflight(self):
        self.r.ina.shunt_voltage = 0.02
        self.assertFalse(self.r.c.start())
        self.assert_off()
        self.assertEqual(self.r.c.status, 'FAULT')
    def test_recheck_before_auger(self):
        self.start('GAP')
        self.r.ina.bus_voltage = 4.2
        self.r.until('FAULT')
        self.assert_off()
        self.assertEqual(self.r.auger.starts, 0)

@patch.object(config, "TIMED_FEED_TEST_ENABLED", True)
class TestMainTimedFeed(unittest.TestCase):
    def exercise(self, cancel, fail_stop=False):
        import sys
        import importlib.util
        from pathlib import Path
        from core.scheduler import PeriodicTimer
        r = Rig()
        observed = types.SimpleNamespace(state=None, stopped=False, sensors=0, displays=0, env=0, pauses=0, screens=[], warnings=[])
        class EndLoop(Exception):
            pass
        def monotonic():
            r.now += 0.001
            if r.auger.throttle:
                r.encoder.position += 1
            assert not (r.pump.throttle and r.auger.throttle)
            return r.now
        def sleep(delay):
            if fail_stop and observed.state and observed.state.fault:
                # A failed stop can still leave the simulated motor on. The
                # warning must be visible before simulated physical isolation.
                if observed.warnings:
                    r.pump.fail_stop = False
                    r.pump.throttle = None
                    raise EndLoop()
                r.now += delay
                return
            assert not r.pump.throttle and not r.auger.throttle
            r.now += delay
            if r.now > 11:
                raise EndLoop()
        class Hardware:
            def __init__(self):
                self.i2c = self.display = None
                self.motors = [Motor(), r.pump, r.auger, Motor()]
                self.mixer_motor, self.pump_motor, self.auger_motor = self.motors[:3]
                self.auger_encoder, self.ina = r.encoder, r.ina
            def stop_motors(self):
                for m in self.motors:
                    m.throttle = None
                observed.stopped = True
                assert self.mixer_motor.starts == 0
                assert self.motors[3].starts == 0
        class Sensors:
            def __init__(self, hw, state, now):
                observed.state = state
            def update(self, now):
                assert not observed.state.motor_running
                observed.sensors += 1
                return False
        class Display:
            def __init__(self, display):
                pass
            def operating_screen(self, *args):
                assert not r.pump.throttle and not r.auger.throttle
                observed.screens.append(args)
            def shutdown_warning(self, state):
                self_state = observed.state
                assert state is self_state and state.motor_running
                observed.warnings.append(state.fault)
            def update(self, state, now):
                assert not state.motor_running
                observed.displays += 1
        class Env:
            def pause(self, now):
                if observed.state.motor_running:
                    observed.pauses += 1
            def __init__(self, *args):
                pass
            def update(self, now):
                assert not observed.state.motor_running
                observed.env += 1
                return False
        class Service:
            def __init__(self, *args):
                pass
        class Serial:
            sent = []
            @property
            def serial_bytes_available(self):
                return int(not self.sent or (cancel and self.sent == ['t'] and bool(r.pump.throttle)))
            def read(self, n):
                command = 't' if not self.sent else 'x'
                self.sent.append(command)
                if fail_stop and command == 'x':
                    r.pump.fail_stop = True
                return command
        serial = Serial()
        def stub(name, **attrs):
            m = types.ModuleType(name)
            m.__dict__.update(attrs)
            return m
        stubs = {
            'supervisor': stub('supervisor', runtime=serial),
            'hardware': stub('hardware', Hardware=Hardware),
            'core.sensor_manager': stub('core.sensor_manager', SensorManager=Sensors),
            'controllers.display_controller': stub('controllers.display_controller', DisplayController=Display),
            'controllers.hygrometer_controller': stub('controllers.hygrometer_controller', HygrometerController=Env),
            'services.fermentation': stub('services.fermentation', Fermentation=Service),
            'services.cycle_manager': stub('services.cycle_manager', CycleManager=Service),
        }
        clock = types.SimpleNamespace(monotonic=monotonic, sleep=sleep)
        with patch.dict(sys.modules, stubs), patch.object(config, "STANDALONE_BUTTON_ENABLED", False, create=True), patch.object(config, 'MIXER_ENABLED', False), patch.object(module, 'time', clock):
            spec = importlib.util.spec_from_file_location('timed_main_smoke', Path(__file__).resolve().parents[1] / 'main.py')
            main = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(main)
            main.time = clock
            main.sys = types.SimpleNamespace(stdin=serial)
            out = io.StringIO()
            with contextlib.redirect_stdout(out), self.assertRaises(EndLoop):
                main.main()
        self.assertTrue(observed.stopped)
        if fail_stop:
            self.assertEqual(len(observed.warnings), 1)
            self.assertIn('Stop failed', observed.warnings[0])
            self.assertEqual(r.auger.starts, 0)
            self.assertEqual(len(observed.screens), 1)
            self.assertIn('CUT MOTOR POWER', out.getvalue())
            return
        self.assertGreater(observed.pauses, 0)
        self.assertGreater(observed.sensors, 0)
        self.assertGreater(observed.env, 0)
        self.assertGreater(observed.displays, 0)
        self.assertEqual(len(observed.screens), 1)
        self.assertEqual(observed.screens[0][0], 'TIMED FEED')
        self.assertIn('No mass confirmation', observed.screens[0])
        self.assertEqual(r.pump.starts, 1)
        self.assertEqual(r.auger.starts, 0 if cancel else 1)
        self.assertIn('# TIMED FEED ' + ('STOPPED' if cancel else 'COMPLETE'), out.getvalue())
        self.assertFalse(observed.state.motor_running)
        self.assertIsNone(observed.state.fault)
    def test_main_runs_sequence_and_pauses_other_tasks(self):
        self.exercise(False)
    def test_main_x_cancels(self):
        self.exercise(True)
    def test_main_failed_stop_warns_once_during_fast_path(self):
        self.exercise(True, fail_stop=True)

@patch.object(config, "TIMED_FEED_TEST_ENABLED", True)
class TestPhysicalMotorMapping(unittest.TestCase):
    def test_hardware_assigns_m1_mixer_m2_pump_m3_auger(self):
        import sys
        import importlib.util
        from pathlib import Path
        motors = [Motor() for _ in range(4)]
        kit = types.SimpleNamespace(**{f'motor{i+1}': m for i, m in enumerate(motors)})
        bus = object()
        display = types.SimpleNamespace(width=240, height=135)
        ina = types.SimpleNamespace(set_calibration_32V_2A=lambda: None)
        tof = types.SimpleNamespace(start_ranging=lambda: None)
        encoder = object()
        a0, a1 = object(), object()
        def make_encoder(pin_a, pin_b, divisor):
            self.assertIs(pin_a, a0)
            self.assertIs(pin_b, a1)
            self.assertEqual(divisor, 1)
            raise AssertionError("Encoder must not be initialized")
        stubs = {
            'board': types.SimpleNamespace(STEMMA_I2C=lambda: bus, DISPLAY=display, A0=a0, A1=a1),
            'adafruit_vl53l4cd': types.SimpleNamespace(VL53L4CD=lambda *a, **kw: tof),
            'adafruit_motorkit': types.SimpleNamespace(MotorKit=lambda **kw: kit),
            'adafruit_ina219': types.SimpleNamespace(INA219=lambda *a, **kw: ina),
            'rotaryio': types.SimpleNamespace(IncrementalEncoder=make_encoder),
        }
        with patch.dict(sys.modules, stubs), contextlib.redirect_stdout(io.StringIO()):
            spec = importlib.util.spec_from_file_location('mapped_hardware', Path(__file__).resolve().parents[1] / 'hardware.py')
            hardware = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(hardware)
            hw = hardware.Hardware()
        self.assertIs(hw.mixer_motor, motors[0])
        self.assertIs(hw.pump_motor, motors[1])
        self.assertIs(hw.auger_motor, motors[2])
        self.assertFalse(hasattr(hw, "auger_encoder"))
        self.assertEqual(hw.motors, motors)
        self.assertTrue(all(m.throttle is None for m in motors))
        # Check stop still reaches every physical output.
        for m in motors:
            m.throttle = 1
        hw.stop_motors()
        self.assertTrue(all(m.throttle is None for m in motors))

if __name__ == '__main__':
    unittest.main()
