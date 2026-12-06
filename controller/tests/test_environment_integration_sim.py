"""Host-side smoke tests of the actual main and display code with hardware stubs."""
import contextlib
import config
import importlib.util
import io
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
from test_hygrometer_sim import FakeI2C
from core.system_state import SystemState

ROOT = Path(__file__).resolve().parents[1]


def module(name, **attrs):
    m = types.ModuleType(name)
    m.__dict__.update(attrs)
    return m


def load_source(name, file):
    spec = importlib.util.spec_from_file_location(name, ROOT / file)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class TestEnvironmentIntegration(unittest.TestCase):
    def test_tft_environment_and_motor_priority(self):
        class Label:
            def __init__(self, font, **kw):
                self.__dict__.update(kw)
        with patch.dict(sys.modules, {
            'displayio': module('displayio', Group=list),
            'terminalio': module('terminalio', FONT=object()),
            'adafruit_display_text': module('adafruit_display_text', label=types.SimpleNamespace(Label=Label)),
        }):
            m = load_source('display_smoke', 'controllers/display_controller.py')
            d = types.SimpleNamespace(root_group=None)
            ctrl = m.DisplayController(d)
            s = SystemState()
            s.hygrometer_valid = True
            s.temperature_c = 25
            s.humidity_pct = 50
            ctrl.update(s, 1)
            self.assertEqual(ctrl.env_temp.text, '25.0C/77F')
            self.assertEqual(ctrl.env_rh.text, 'RH: 50.0%')
            self.assertIs(d.root_group, ctrl.screen)
            s.mixer_status = 'RUNNING'
            ctrl.update(s, 2)
            self.assertIs(d.root_group, ctrl.motor_screen)
            s.mixer_status = 'IDLE'
            s.hygrometer_valid = False
            s.hygrometer_status = 'STALE'
            ctrl.update(s, 3)
            self.assertIs(d.root_group, ctrl.screen)
            self.assertEqual(ctrl.env_rh.text, 'RH: STALE')

    def test_main_environment_and_tof_output(self):
        # Isolate environmental scheduling from unrelated dispensing jobs.
        clock = types.SimpleNamespace(now=0.0)
        observed = types.SimpleNamespace(state=None, stopped=False, tof=0, mixer=0, displays=0)
        bus = FakeI2C()
        adc_calls = []
        class IdleADC:
            def available(self):
                adc_calls.append('available')
                return True
            def read(self):
                adc_calls.append('read')
                return 100000
        class EndLoop(Exception):
            pass
        def sleep(s):
            clock.now += s
            if clock.now > 6:
                raise EndLoop()
        class Hardware:
            def __init__(self):
                self.i2c = bus
                self.load_adc = IdleADC()
                self.display = self.mixer_motor = self.ina = None
            def stop_motors(self):
                observed.stopped = True
        class Mixer:
            is_busy = False
            def __init__(self, motor, ina, state):
                observed.state = state
            def update(self, now):
                observed.mixer += 1
                observed.state.motor_running = 2 < now < 3
        class Sensors:
            def __init__(self, hardware, state, start):
                self.s = state
            def update(self, now):
                assert not self.s.motor_running
                observed.tof += 1
                if self.s.last_tof_update is None:
                    self.s.last_tof_update = now
                    return True
                return False
        class Service:
            def __init__(self, *args):
                pass
            def update(self):
                pass
        class Display:
            def __init__(self, display):
                pass
            def update(self, s, now):
                observed.displays += 1
        class Timer:
            def __init__(self, interval, start):
                self.interval, self.next = interval, start
            def ready(self, now):
                return now >= self.next
            def advance(self, now):
                self.next = now + self.interval
        # Check the main loop actually respects the bus pause.
        original_try = bus.try_lock
        def guarded_try():
            assert not observed.state.motor_running
            return original_try()
        bus.try_lock = guarded_try
        stubs = {
            'supervisor': module('supervisor', runtime=types.SimpleNamespace(serial_bytes_available=0)),
            'hardware': module('hardware', Hardware=Hardware),
            'core.sensor_manager': module('core.sensor_manager', SensorManager=Sensors),
            'core.scheduler': module('core.scheduler', PeriodicTimer=Timer),
            'controllers.display_controller': module('controllers.display_controller', DisplayController=Display),
            'controllers.mixer_controller': module('controllers.mixer_controller', MixerController=Mixer),
            'services.fermentation': module('services.fermentation', Fermentation=Service),
            'services.cycle_manager': module('services.cycle_manager', CycleManager=Service),
        }
        with patch.dict(sys.modules, stubs), patch.object(config, "STANDALONE_BUTTON_ENABLED", False, create=True), patch.object(config, "PUMP_ENABLED", False), patch.object(config, "AUGER_ENABLED", False), patch.object(config, "TIMED_FEED_TEST_ENABLED", False), patch.object(config, "FEEDING_ENABLED", False):
            main = load_source('main_smoke', 'main.py')
            main.time = types.SimpleNamespace(monotonic=lambda: clock.now, sleep=sleep)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                with self.assertRaises(EndLoop):
                    main.main()
        self.assertTrue(observed.stopped)
        self.assertGreater(observed.tof, 0)
        self.assertGreater(observed.mixer, 0)
        self.assertGreater(observed.displays, 0)
        self.assertIn('# ENV,', out.getvalue())
        self.assertIn('# AHT20: OK', out.getvalue())
        self.assertTrue(observed.state.hygrometer_valid)
        self.assertEqual(adc_calls, [], "Idle main loop must not poll the load cell")
        self.assertFalse(observed.state.load_cell_valid)

if __name__ == '__main__':
    unittest.main()
