"""TFT state and control input regressions; no display or motors required."""
import io
import sys
import types
import unittest
from unittest.mock import patch
from core.system_state import SystemState
from core.standalone import Gesture
from test_environment_integration_sim import module, load_source
import test_standalone_sim
import test_system_interlocks_sim


class FakeDisplay:
    def __init__(self):
        self._root = None
        self.changes = []

    @property
    def root_group(self):
        return self._root

    @root_group.setter
    def root_group(self, group):
        self._root = group
        self.changes.append(group)


class FakeLabel:
    def __init__(self, font, **kwargs):
        self.__dict__.update(kwargs)


class TestDisplay(unittest.TestCase):
    def setUp(self):
        stubs = {'displayio': module('displayio', Group=list),
                 'terminalio': module('terminalio', FONT=object()),
                 'adafruit_display_text': module('adafruit_display_text', label=types.SimpleNamespace(Label=FakeLabel))}
        with patch.dict(sys.modules, stubs):
            m = load_source('display_under_test', 'controllers/display_controller.py')
        self.hw = FakeDisplay()
        self.d = m.DisplayController(self.hw)
        self.s = SystemState()
        self.s.mode = 'MONITORING'

    def test_repeated_fault_does_not_flip_root(self):
        self.s.fault = 'Low bus voltage'
        self.d.update(self.s, 1)
        self.d.update(self.s, 2)
        self.assertEqual(len(self.hw.changes), 2)
        self.assertEqual(self.d.op_title.text, 'CHECK MAIN UNIT')
        self.assertIn('Low bus', self.d.op_line1.text)

    def test_stop_failed_overrides_generic_fault(self):
        for name in ('mixer_status', 'pump_status', 'auger_status'):
            self.s.fault = 'Stop failed'
            setattr(self.s, name, 'STOP FAILED')
            self.d.update(self.s, 1)
            self.assertEqual(self.d.op_title.text, 'CUT MOTOR POWER')
            self.assertEqual(self.d.op_title.color, self.d.RED)
            self.assertIn('Isolate', self.d.op_line3.text)
            setattr(self.s, name, 'IDLE')

    def test_operating_to_motor_and_back_is_single_switch(self):
        self.d.operating_screen('STANDBY')
        self.s.mixer_status = 'RUNNING'
        self.d.update(self.s, 1)
        self.d.update(self.s, 2)
        self.assertIs(self.hw.root_group, self.d.motor_screen)
        self.assertEqual(len(self.hw.changes), 3)
        self.s.mixer_status = 'IDLE'
        self.d.update(self.s, 3)
        self.assertIs(self.hw.root_group, self.d.screen)
        self.assertEqual(len(self.hw.changes), 4)

    def test_completion_screen_times_out_without_root_churn(self):
        self.s.feeding_status = 'COMPLETE'
        self.d.update(self.s, 1)
        self.d.update(self.s, 2)
        self.assertEqual(self.d.op_title.text, 'FEED COMPLETE')
        self.assertEqual(len(self.hw.changes), 2)
        self.d.update(self.s, 9.1)
        self.assertIs(self.hw.root_group, self.d.screen)
        self.assertEqual(len(self.hw.changes), 3)

    def test_fault_and_mixer_take_priority_over_completion(self):
        self.s.feeding_status = 'COMPLETE'
        self.d.update(self.s, 1)
        self.s.mixer_status = 'RUNNING'
        self.d.update(self.s, 2)
        self.assertIs(self.hw.root_group, self.d.motor_screen)
        self.s.fault = 'Power error'
        self.d.update(self.s, 3)
        self.assertEqual(self.d.op_title.text, 'CHECK MAIN UNIT')

    def test_scale_capture_status_and_snapshot(self):
        self.s.scale_capture = 'READ'
        self.d.update(self.s, 1)
        self.assertEqual(self.d.op_title.text, 'READING SCALE')
        self.s.scale_capture = None
        self.s.load_cell_valid = True
        self.s.mass_g = 12.345
        self.d.record_scale_result(self.s, 2)
        self.s.load_cell_valid = False
        self.s.mass_g = None
        self.d.update(self.s, 2.2)
        self.assertEqual(self.d.op_title.text, 'SCALE RESULT')
        self.assertEqual(self.d.op_line1.text, 'Last read: 12.345 g')
        self.assertIn('not live', self.d.op_line2.text)
        self.assertIsNone(self.s.mass_g)
        self.assertFalse(self.s.load_cell_valid)
        self.d.update(self.s, 5.1)
        self.assertEqual(self.d.mass.text, 'Mass: --')
        self.assertIs(self.hw.root_group, self.d.screen)

    def test_failed_read_does_not_display_previous_mass(self):
        self.s.mass_g = 55
        self.s.load_cell_valid = False
        self.d.record_scale_result(self.s, 1)
        self.d.update(self.s, 1.1)
        self.assertEqual(self.d.op_line1.text, 'Reading unavailable')

    def test_new_operation_discards_snapshot(self):
        self.s.load_cell_valid, self.s.mass_g = True, 10
        self.d.record_scale_result(self.s, 1)
        self.d.operating_screen('AUTO TARE')
        self.assertIsNone(self.d.scale_result)

    def test_missing_sampling_deadline_clears_countdown(self):
        self.s.next_tof_update = 60
        self.d.update(self.s, 1)
        self.assertEqual(self.d.status.text, 'Next sample: 59s')
        self.s.next_tof_update = None
        self.d.update(self.s, 2)
        self.assertEqual(self.d.status.text, 'Next sample: --')

    def test_overflow_warning_overrides_dashboard(self):
        self.s.overflow_warning = True
        self.d.update(self.s, 1)
        self.assertEqual(self.d.op_title.text, 'CHECK MAIN UNIT')
        self.assertEqual(self.d.op_line1.text, 'Overflow warning')


class TestGestureEdges(unittest.TestCase):
    def test_late_second_press_cannot_extend_single_click(self):
        g = Gesture()
        for pressed, now in ((True, 1), (True, 1.03), (False, 1.1), (False, 1.14), (True, 1.4)):
            self.assertIsNone(g.update(pressed, now, False, False))
        self.assertEqual(g.update(True, 1.45, False, False), 'standby')
        self.assertIsNone(g.pending)

    def test_pending_single_stops_if_operation_becomes_busy(self):
        g = Gesture()
        g.update(True, 1, False, False)
        g.update(True, 1.03, False, False)
        self.assertEqual(g.update(True, 1.1, False, True), 'standby')
        self.assertIsNone(g.pending)


class TestControls(unittest.TestCase):
    def setUp(self):
        f = test_system_interlocks_sim.TestSystemInterlocks()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f

    def send(self, chars):
        f = self.f
        serial = io.StringIO(chars)
        with patch.object(f.main.supervisor.runtime, 'serial_bytes_available', len(chars)), patch.object(sys, 'stdin', serial):
            f.main.handle_serial_commands(f.cycles, f.r.mixer, f.timed, f.scale, f.runtime, f.hw)
        self.assertEqual(serial.read(), '')

    def test_busy_batch_prioritizes_stop_and_discards_start(self):
        f = self.f
        self.assertTrue(f.r.mixer.start(5))
        self.send('mmwxm')
        self.assertFalse(f.r.mixer.is_busy)
        self.assertFalse(f.runtime.is_busy)
        self.assertEqual(f.r.mixer_motor.starts, 1)
        self.assertFalse(f.s.motor_running)

    def test_calibration_rejects_buffered_motor_commands(self):
        f = self.f
        self.assertTrue(f.scale.begin('ZERO', f.r.clock.t))
        self.send('mwab')
        self.assertTrue(f.scale.is_busy)
        self.assertEqual(f.starts(), (0, 0, 0))
        self.send('mxw')
        self.assertFalse(f.scale.is_busy)
        self.assertEqual(f.starts(), (0, 0, 0))

    def test_discard_buffer_during_pause(self):
        f = self.f
        for mode in ('STANDBY', 'RESUMING'):
            f.s.mode = mode
            self.send('mwab')
        self.assertEqual(f.starts(), (0, 0, 0))
        serial = io.StringIO('mwb')
        with patch.object(f.main.supervisor.runtime, 'serial_bytes_available', 3), patch.object(sys, 'stdin', serial):
            f.main.discard_serial_input()
        self.assertEqual(serial.read(), '')

    def test_main_records_manual_measurement_before_scale_idle(self):
        f = self.f
        observed = []
        def record(state, now):
            observed.append((state.load_cell_valid, state.mass_g))
        display = types.SimpleNamespace(record_scale_result=record)
        self.assertTrue(f.scale.begin('READ', f.r.clock.t))
        f.adc.raw = 112000
        for _ in range(20):
            f.r.clock.t += .05
            f.main.update_scale_capture(f.scale, f.hw, f.r.clock.t, display)
            if not f.scale.is_busy:
                break
        self.assertEqual(observed, [(True, 12.0)])
        self.assertFalse(f.s.load_cell_valid)
        self.assertIsNone(f.s.mass_g)

    def test_single_weighed_operation_screen_before_motion(self):
        f = self.f
        screens = []
        def screen(*args):
            f.all_off()
            screens.append(args[0])
        f.runtime.screen = screen
        self.assertTrue(f.runtime.start('w'))
        for _ in range(300):
            f.r.clock.t += .1
            f.adc.raw = 100000
            f.scale.update(f.r.clock.t)
            f.runtime.update(f.r.clock.t)
            if not f.runtime.preparing:
                break
        self.assertFalse(f.runtime.preparing)
        self.assertEqual(screens, ['AUTO TARE', 'WEIGHED WATER'])
        self.assertEqual(f.r.pump_motor.starts, 0)


class TestStandaloneDisplay(unittest.TestCase):
    def setUp(self):
        f = test_standalone_sim.TestStandalone()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.f = f

    def test_resume_failure_stays_standby_and_reports_error(self):
        f = self.f
        def fail():
            raise OSError('ToF disconnected')
        f.hw.tof.start_ranging = fail
        f.ctrl.resume(f.r.clock.t)
        self.assertTrue(f.ctrl.standby)
        self.assertEqual(f.s.mode, 'STANDBY')
        self.assertEqual(f.screens[-1][0], 'CHECK MAIN UNIT')
        self.assertIn('ToF disconnected', f.screens[-1][1])

    def test_enter_standby_clears_old_notice(self):
        f = self.f
        f.resume()
        f.ctrl.notice_until = 1000
        f.ctrl.enter(f.r.clock.t)
        self.assertEqual(f.ctrl.notice_until, 0)
        self.assertEqual(f.screens[-1][0], 'STANDBY')


if __name__ == '__main__':
    unittest.main()
