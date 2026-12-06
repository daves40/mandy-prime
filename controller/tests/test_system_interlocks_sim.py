"""Cross-controller regression tests; no physical hardware is used."""
import contextlib
import io
import types
import sys
import unittest
from unittest.mock import patch
import config
from controllers.timed_feed_controller import TimedFeedController
from controllers.load_cell_controller import LoadCellController
from core.feed_runtime import FeedRuntime
from core.fault_recovery import RECOVERABLE
from services.fermentation import Fermentation
from services.cycle_manager import CycleManager
from test_feeding_sim import Rig
from test_load_cell_sim import ADC
from test_environment_integration_sim import load_source, module
from test_mixer_sim import Rig as MixerRig
from test_fault_recovery_sim import Hardware


class TestSystemInterlocks(unittest.TestCase):
    def setUp(self):
        self.r = r = Rig()
        self.s = r.s
        for p in (patch('time.monotonic', r.clock.monotonic),
                  patch.object(config, 'PUMP_ENABLED', True),
                  patch.object(config, 'AUGER_ENABLED', True),
                  patch.object(config, 'MIXER_ENABLED', True),
                  patch.object(config, 'MIXER_MANUAL_CONTROL', True),
                  patch.object(config, 'FEEDING_ENABLED', True),
                  patch.object(config, 'TIMED_FEED_TEST_ENABLED', True)):
            p.start(); self.addCleanup(p.stop)
        self.timed = TimedFeedController(r.pump_motor, r.auger_motor, r.ina, self.s)
        self.adc = ADC()
        self.scale = LoadCellController(self.adc, self.s, r.clock.t)
        self.scale.zero, self.scale.factor = 100000, 1000
        self.scale.next_poll = r.clock.t
        self.cycles = CycleManager(self.s, Fermentation(self.s))
        self.runtime = FeedRuntime(self.s, self.scale, self.cycles,
                                   r.pump, r.auger, r.feed, auto_tare=True)
        self.hw = Hardware()
        stubs = {
            'supervisor': module('supervisor', runtime=types.SimpleNamespace(serial_bytes_available=1)),
            'hardware': module('hardware', Hardware=Hardware),
            'core.sensor_manager': module('core.sensor_manager', SensorManager=object),
            'controllers.display_controller': module('controllers.display_controller', DisplayController=object),
        }
        with patch.dict(sys.modules, stubs):
            self.main = load_source('interlock_main', 'main.py')
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__(); self.addCleanup(out.__exit__, None, None, None)

    def command(self, char):
        with patch.object(sys, 'stdin', io.StringIO(char)):
            self.main.handle_serial_commands(self.cycles, self.r.mixer, self.timed,
                                             self.scale, self.runtime, self.hw)

    def capture_tick(self, dt=.05):
        self.r.clock.t += dt
        if self.scale.is_busy:
            self.main.update_scale_capture(self.scale, self.hw, self.r.clock.t)

    def finish_capture(self):
        for _ in range(500):
            if not self.scale.is_busy:
                return
            self.capture_tick()
        self.fail('Capture did not finish')

    def starts(self):
        r = self.r
        return (r.mixer_motor.starts, r.pump_motor.starts, r.auger_motor.starts)

    def all_off(self):
        r = self.r
        self.assertFalse(any(m.throttle for m in (r.mixer_motor,r.pump_motor,r.auger_motor)))

    def all_rejected(self):
        r = self.r
        self.assertFalse(r.mixer.start())
        self.assertFalse(r.pump.start())
        self.assertFalse(r.auger.start())
        self.assertFalse(self.timed.start())
        self.assertFalse(self.timed.start(prime_only=True))
        self.assertFalse(self.timed.start(auger_prime_only=True))
        self.assertFalse(r.feed.start())
        for command in 'wab':
            self.assertFalse(self.runtime.start(command))

    def test_all_paths_reject_non_operational_modes(self):
        for mode in ('INITIALIZING', 'STANDBY', 'RESUMING', 'STOPPED'):
            with self.subTest(mode=mode):
                self.s.mode = mode
                self.all_rejected()
                self.assertEqual(self.starts(), (0,0,0))
        self.all_off()

    def test_serial_commands_discarded_in_standby_and_resume(self):
        for mode in ('STANDBY','RESUMING'):
            self.s.mode = mode
            for command in 'mwjualzkrb':
                self.command(command)
            self.assertFalse(self.runtime.is_busy)
            self.assertFalse(self.scale.is_busy)
            self.assertFalse(self.timed.is_busy)
            self.assertEqual(self.starts(), (0,0,0))

    def test_all_paths_reject_overflow(self):
        self.s.overflow_warning = True
        self.all_rejected()
        self.assertEqual(self.starts(), (0,0,0))
        self.all_off()

    def test_all_paths_reject_existing_fault(self):
        self.s.fault = 'existing electrical fault'
        self.all_rejected()
        self.assertEqual(self.starts(), (0,0,0))

    def test_all_paths_reject_tof_sampling(self):
        self.s.tof_sampling = True
        self.all_rejected()
        self.assertEqual(self.starts(), (0,0,0))

    def test_scale_capture_blocks_direct_motor_requests(self):
        for mode in ('READ','ZERO','KNOWN','RECOVER'):
            with self.subTest(mode=mode):
                self.scale.zero = 100000
                self.assertTrue(self.scale.begin(mode, self.r.clock.t))
                self.all_rejected()
                self.assertTrue(self.scale.cancel())
                self.assertIsNone(self.s.scale_capture)
        self.assertEqual(self.starts(), (0,0,0))

    def test_manual_mixer_reserves_all_other_paths(self):
        self.assertTrue(self.r.mixer.start(5))
        self.all_rejected()
        self.assertFalse(self.scale.begin('ZERO', self.r.clock.t))
        self.assertEqual(self.starts(), (1,0,0))
        self.command('x')
        self.all_off()
        self.assertFalse(self.s.motor_running)

    def test_preparation_reserves_all_other_paths_and_x_releases(self):
        self.command('w')
        self.assertTrue(self.runtime.preparing)
        self.assertTrue(self.s.dispense_preparing)
        self.all_rejected()
        self.assertFalse(self.scale.begin('READ', self.r.clock.t))
        self.command('x')
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.dispense_preparing)
        self.assertFalse(self.s.load_cell_valid)
        self.r.clock.t += 10
        self.runtime.update(self.r.clock.t)
        self.assertEqual(self.starts(), (0,0,0))

    def test_overflow_during_preparation_aborts_without_motion(self):
        self.assertTrue(self.runtime.start('a'))
        self.s.overflow_warning = True
        self.runtime.update(self.r.clock.t)
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.dispense_preparing)
        self.assertFalse(self.s.load_cell_valid)
        self.assertEqual(self.starts(), (0,0,0))

    def test_mode_change_during_preparation_aborts(self):
        self.assertTrue(self.runtime.start('w'))
        self.s.mode = 'STANDBY'
        self.runtime.update(self.r.clock.t)
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.dispense_preparing)
        self.all_off()

    def test_overflow_stops_running_mixer(self):
        self.assertTrue(self.r.mixer.start(5))
        self.s.overflow_warning = True
        self.r.mixer.update(self.r.clock.t)
        self.all_off()
        self.assertIn('Overflow warning', self.s.fault)
        self.all_rejected()

    def test_overflow_stops_running_pump(self):
        self.assertTrue(self.r.pump.start())
        for _ in range(200):
            if self.r.pump.is_running: break
            self.r.clock.t += .025; self.r.publish(); self.r.pump.update(self.r.clock.t)
        self.assertTrue(self.r.pump.is_running)
        self.s.overflow_warning = True
        self.r.pump.update(self.r.clock.t)
        self.all_off()
        self.assertIn('Overflow warning', self.s.fault)
        self.all_rejected()

    def test_overflow_stops_running_auger(self):
        self.assertTrue(self.r.auger.start())
        for _ in range(200):
            if self.r.auger.is_running: break
            self.r.clock.t += .025; self.r.publish(); self.r.auger.update(self.r.clock.t)
        self.assertTrue(self.r.auger.is_running)
        self.s.overflow_warning = True
        self.r.auger.update(self.r.clock.t)
        self.all_off()
        self.assertIn('Overflow warning', self.s.fault)
        self.all_rejected()

    def test_overflow_during_timed_prepare_never_energizes(self):
        self.assertTrue(self.timed.start())
        self.s.overflow_warning = True
        self.r.clock.t += 1
        self.timed.update(self.r.clock.t)
        self.assertEqual(self.timed.status,'FAULT')
        self.assertEqual(self.starts(), (0,0,0))

    def test_overflow_during_timed_gap_prevents_auger(self):
        self.assertTrue(self.timed.start())
        for _ in range(3000):
            if self.timed.status == 'GAP': break
            self.r.clock.t += .005
            self.timed.update(self.r.clock.t)
        self.assertEqual(self.timed.status, 'GAP')
        self.assertTrue(self.s.motor_running)
        self.all_rejected()
        self.s.overflow_warning = True
        self.r.clock.t += config.TIMED_FEED_GAP_S + 1
        self.timed.update(self.r.clock.t)
        self.assertEqual(self.timed.status, 'FAULT')
        self.assertEqual(self.starts(), (0,1,0))
        self.all_off()

    def test_full_feed_stage_owns_supply_even_between_motors(self):
        self.s.feeding_active = True
        self.s.feeding_status = 'WATER'
        self.assertFalse(self.s.motor_running)
        self.assertFalse(self.r.mixer.start())
        self.assertFalse(self.r.auger.start())
        self.assertFalse(self.timed.start())
        self.assertFalse(self.runtime.start('a'))
        self.assertFalse(self.scale.begin('READ', self.r.clock.t))
        self.assertEqual(self.starts(), (0,0,0))

    def test_overflow_during_full_feed_prevents_handoff(self):
        self.assertTrue(self.r.feed.start())
        self.r.until(lambda: self.r.pump.is_running)
        self.s.overflow_warning = True
        self.r.tick()
        self.all_off()
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assertEqual(self.starts(), (0,1,0))

    def test_stop_failed_blocks_every_start(self):
        self.assertTrue(self.r.mixer.start())
        self.r.mixer_motor.fail_stop = True
        self.command('x')
        self.assertTrue(self.s.motor_running)
        self.assertEqual(self.s.mixer_status, 'STOP FAILED')
        self.all_rejected()
        self.assertEqual(self.starts(), (1,0,0))
        self.r.mixer_motor.fail_stop = False
        self.command('x')
        self.all_off()
        self.assertIsNotNone(self.s.fault)
        self.all_rejected()

    def test_serial_r_discards_old_conversion_then_acknowledges(self):
        self.s.fault = RECOVERABLE[0]
        self.s.pump_status = 'FAULT'
        self.adc.raw = 8000000
        self.command('r')
        self.assertEqual(self.scale.capture,'RECOVER')
        self.assertFalse(self.s.load_cell_valid)
        self.capture_tick()
        self.assertEqual(self.hw.stops,0)
        self.assertEqual(self.s.fault,RECOVERABLE[0])
        self.adc.raw = 100000
        self.finish_capture()
        self.assertIsNone(self.s.fault)
        self.assertEqual(self.hw.stops,1)
        self.assertFalse(self.s.load_cell_valid)
        self.assertEqual(self.starts(), (0,0,0))
        self.all_off()

    def test_serial_r_timeout_leaves_fault_latched(self):
        self.s.fault = RECOVERABLE[0]
        self.adc.ready = False
        self.command('r')
        self.finish_capture()
        self.assertEqual(self.s.fault,RECOVERABLE[0])
        self.assertEqual(self.hw.stops,0)
        self.all_off()

    def test_serial_r_cancellation_never_acknowledges(self):
        self.s.fault = RECOVERABLE[0]
        self.command('r'); self.command('x')
        self.assertFalse(self.scale.is_busy)
        self.capture_tick()
        self.assertEqual(self.s.fault,RECOVERABLE[0])
        self.assertEqual(self.hw.stops,0)

    def test_serial_r_new_overflow_rejects_acknowledgment(self):
        self.s.fault = RECOVERABLE[0]
        self.command('r')
        self.s.overflow_warning = True
        self.finish_capture()
        self.assertEqual(self.s.fault,RECOVERABLE[0])
        self.assertEqual(self.hw.stops,0)

    def test_serial_r_electrical_fault_does_not_poll_adc(self):
        self.s.fault = 'Mixer: High current 950 mA'
        self.command('r')
        self.assertFalse(self.scale.is_busy)
        self.assertEqual(self.adc.reads,0)
        self.assertEqual(self.hw.stops,0)

    def test_serial_r_unsafe_supply_leaves_fault_latched(self):
        self.s.fault = RECOVERABLE[0]
        self.hw.ina.bus_voltage = 6.0
        self.command('r'); self.finish_capture()
        self.assertEqual(self.s.fault, RECOVERABLE[0])
        self.assertEqual(self.hw.stops,1)
        self.assertEqual(self.starts(), (0,0,0))


class TestRetryInterlock(unittest.TestCase):
    def test_overflow_during_retry_never_restarts(self):
        r = MixerRig()
        with patch('time.monotonic',r.clock.monotonic):
            self.assertTrue(r.c.start(5))
            r.active_bus = 4.0
            r.tick()
            self.assertEqual(r.s.mixer_status,'RETRY WAIT')
            self.assertTrue(r.s.motor_running)
            r.s.overflow_warning = True
            r.active_bus = 5.0
            for _ in range(200): r.tick()
            self.assertEqual(r.motor.starts,1)
            self.assertIsNone(r.motor.throttle)
            self.assertIn('Overflow warning',r.s.fault)
            self.assertFalse(r.s.motor_running)

    def test_original_external_fault_is_preserved(self):
        r = MixerRig()
        with patch('time.monotonic',r.clock.monotonic):
            self.assertTrue(r.c.start(5))
            r.s.fault = 'External supply fault'
            r.tick()
            self.assertEqual(r.s.fault,'External supply fault')
            self.assertIsNone(r.motor.throttle)


if __name__ == '__main__':
    unittest.main()
