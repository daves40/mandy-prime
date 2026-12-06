"""Exercise recipe handoffs and cycle bookkeeping with simulated hardware."""
import contextlib
import io
import unittest
from unittest.mock import patch

import config
from controllers.load_cell_controller import LoadCellController
from core.feed_runtime import FeedRuntime
from core.fault_recovery import acknowledge, RECOVERABLE
from services.cycle_manager import CycleManager
from services.fermentation import Fermentation
from test_feeding_sim import Rig
from test_load_cell_sim import ADC
from test_fault_recovery_sim import Hardware


class TestFeedTransitions(unittest.TestCase):
    def setUp(self):
        self.r = r = Rig()
        self.s = r.s
        for p in (patch('time.monotonic', r.clock.monotonic),
                  patch.object(config, 'FEEDING_ENABLED', True),
                  patch.object(config, 'PUMP_ENABLED', True),
                  patch.object(config, 'AUGER_ENABLED', True),
                  patch.object(config, 'MIXER_ENABLED', True)):
            p.start()
            self.addCleanup(p.stop)
        self.adc = ADC()
        self.scale = LoadCellController(self.adc, self.s, r.clock.t)
        self.scale.zero, self.scale.factor = 100000, 1000
        self.ferm = Fermentation(self.s)
        self.cycles = CycleManager(self.s, self.ferm)
        self.runtime = FeedRuntime(self.s, self.scale, self.cycles,
                                   r.pump, r.auger, r.feed, auto_tare=False)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__()
        self.addCleanup(out.__exit__, None, None, None)

    def tick(self):
        r, s = self.r, self.s
        r.clock.t += .025
        if r.pump_motor.throttle:
            r.mass += 1.5 * .025
        elif s.pump_status == 'SETTLING' and not r.dripped:
            r.mass += r.residual
            r.dripped = True
        if r.auger_motor.throttle:
            r.mass += r.flour_rate * .025
        self.runtime.update(r.clock.t)
        if self.runtime.is_busy and s.feeding_status != 'MIXING':
            self.adc.raw = 100000 + r.mass * 1000
            self.scale.update(r.clock.t)
        else:
            self.scale.idle()
        self.assertLessEqual(sum(bool(m.throttle) for m in
            (r.pump_motor, r.auger_motor, r.mixer_motor)), 1)

    def until(self, predicate):
        for _ in range(7000):
            if predicate():
                return
            self.tick()
        self.fail('Timed out: ' + self.s.feeding_status)

    def start(self):
        self.assertTrue(self.runtime.start('b'))

    def all_off(self):
        self.assertFalse(any(m.throttle for m in
            (self.r.pump_motor, self.r.auger_motor, self.r.mixer_motor)))
        self.assertFalse(self.s.motor_running)

    def assert_partial(self):
        self.assertTrue(self.cycles.feeding)
        self.assertTrue(self.ferm.feeding)
        self.assertEqual(self.s.cycle_status, 'FEEDING')
        self.assertIsNone(self.s.last_feed_time)
        self.assertIsNone(self.s.cycle_id)
        self.assertFalse(self.runtime.cycle_started)
        self.assertFalse(self.runtime.start('b'))
        self.all_off()

    def test_success_opens_exactly_one_new_cycle_after_mixing(self):
        self.cycles.feeding_started(self.r.clock.t)
        self.cycles.feeding_finished(self.r.clock.t)
        self.assertEqual(self.s.cycle_id, 1)
        self.start()
        self.assertEqual(self.s.cycle_id, 1)  # pre-weigh does not close cycle
        self.until(lambda: self.s.feeding_status == 'MIXING')
        self.assertTrue(self.cycles.feeding)
        self.assertEqual(self.cycles.last_summary['cycle_id'], 1)
        self.assertIsNone(self.s.cycle_id)
        self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.s.feeding_status, 'COMPLETE')
        self.assertEqual(self.s.cycle_id, 2)
        self.assertEqual(self.s.cycle_status, 'SETTLING')
        self.assertFalse(self.ferm.feeding)
        self.assertEqual(self.ferm.settle_until, self.s.last_feed_time + config.FEED_SETTLING_TIME)
        for _ in range(10):
            self.tick()
        self.assertEqual(self.cycles.cycle_counter, 2)
        self.all_off()

    def test_cancel_preparation_preserves_previous_cycle(self):
        self.cycles.feeding_started(self.r.clock.t)
        self.cycles.feeding_finished(self.r.clock.t)
        self.start()
        self.runtime.stop()
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.dispense_preparing)
        self.assertEqual(self.s.cycle_id, 1)
        self.assertFalse(self.cycles.feeding)
        self.assertIsNone(self.s.fault)
        self.all_off()

    def test_cancel_water_preserves_partial_cycle(self):
        self.start()
        self.until(lambda: self.r.pump.is_running)
        self.runtime.stop()
        self.assertEqual(self.s.feeding_status, 'STOPPED')
        self.assertEqual(self.r.auger_motor.starts, 0)
        self.assert_partial()

    def test_cancel_flour_preserves_partial_cycle(self):
        self.start()
        self.until(lambda: self.r.auger.is_running)
        self.runtime.stop()
        self.assertEqual(self.s.feeding_status, 'STOPPED')
        self.assertEqual(self.r.mixer_motor.starts, 0)
        self.assert_partial()

    def test_cancel_mixing_preserves_partial_cycle(self):
        self.start()
        self.until(lambda: self.r.mixer.is_running)
        self.runtime.stop()
        self.assertEqual(self.s.feeding_status, 'STOPPED')
        self.assert_partial()

    def test_jar_change_during_flour_tare_blocks_first_pulse(self):
        self.start()
        self.until(lambda: self.s.feeding_status == 'FLOUR')
        self.assertEqual(self.s.auger_status, 'TARING')
        self.r.mass -= config.AUGER_MASS_LOSS_G + 5
        self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assertIn('during flour tare', self.s.fault)
        self.assertEqual(self.r.auger_motor.starts, 0)
        self.assertEqual(self.r.mixer_motor.starts, 0)
        self.assert_partial()

    def test_total_mass_check_blocks_mixing(self):
        # Inject inconsistent recipe accounting precisely at the handoff,
        # after the real auger has confirmed its own ingredient target.
        self.start()
        original = self.r.auger.update
        def update(now):
            original(now)
            if self.s.auger_status == 'COMPLETE':
                self.s.mass_g -= config.AUGER_MASS_LOSS_G + 5
        with patch.object(self.r.auger, 'update', update):
            self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assertIn('before mixing handoff', self.s.fault)
        self.assertEqual(self.r.mixer_motor.starts, 0)
        self.assert_partial()

    def test_invalid_stage_does_not_update_child(self):
        self.start()
        self.until(lambda: self.r.pump.is_running)
        self.s.feeding_status = 'INVALID'
        with patch.object(self.r.pump, 'update', side_effect=AssertionError('unexpected update')) as update:
            self.tick()
        update.assert_not_called()
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assert_partial()

    def test_mismatched_owner_stops_actual_motor(self):
        self.start()
        self.until(lambda: self.r.pump.is_running)
        self.r.feed.active = self.r.auger
        self.tick()
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assert_partial()

    def test_cancel_mismatched_owner_stops_actual_mixer(self):
        self.start()
        self.until(lambda: self.r.mixer.is_running)
        self.r.feed.active = self.r.auger
        self.runtime.stop()
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assert_partial()

    def test_mixer_stop_failure_keeps_fault_and_cycle_paused(self):
        self.start()
        self.until(lambda: self.r.mixer.is_running)
        self.r.mixer_motor.fail_stop = True
        self.runtime.stop()
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assertEqual(self.s.mixer_status, 'STOP FAILED')
        self.assertTrue(self.s.motor_running)
        self.assertTrue(self.cycles.feeding)
        self.assertIsNone(self.s.cycle_id)
        self.assertFalse(self.runtime.start('b'))
        self.r.mixer_motor.fail_stop = False
        self.r.mixer.stop()  # explicitly reattempt stop, as serial X does
        self.assertIsNotNone(self.s.fault)
        self.assert_partial()

    def test_rejected_handoff_idles_scale_without_main_loop(self):
        self.start()
        for _ in range(50):
            self.r.clock.t += .025
            self.adc.raw = 350000
            self.scale.update(self.r.clock.t)
            if self.s.load_cell_valid:
                break
        self.assertTrue(self.s.load_cell_valid)
        with patch.object(self.r.feed, 'start', return_value=False):
            self.runtime.update(self.r.clock.t)
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.dispense_preparing)
        self.assertFalse(self.s.load_cell_valid)
        self.all_off()

    def test_invalid_mixer_configuration_rejected_before_water(self):
        with patch.object(config, 'MIXER_DURATION_S', config.MIXER_MAX_DURATION_S + 1):
            self.start()
            self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.r.pump_motor.starts, 0)
        self.assertFalse(self.cycles.feeding)
        self.assertFalse(self.s.load_cell_valid)
        self.all_off()

    def test_invalid_auger_throttle_rejected_before_water(self):
        with patch.object(config, 'AUGER_THROTTLE', 0):
            self.start()
            self.until(lambda: not self.runtime.is_busy)
        self.assertEqual(self.r.pump_motor.starts, 0)
        self.assertFalse(self.cycles.feeding)
        self.all_off()

    def test_preparation_display_failure_releases_reservation(self):
        def fail(*args):
            raise OSError('display disconnected')
        self.runtime.screen = fail
        self.assertFalse(self.runtime.start('b'))
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.dispense_preparing)
        self.assertFalse(self.s.load_cell_valid)
        self.assertFalse(self.cycles.feeding)
        self.all_off()

    def test_acknowledgment_does_not_finish_partial_cycle(self):
        self.start()
        self.until(lambda: self.r.pump.is_running)
        self.s.fault = RECOVERABLE[0]
        self.tick()
        self.assert_partial()
        self.r.publish()
        self.assertTrue(acknowledge(self.s, Hardware(), self.r.clock.t))
        self.assertIsNone(self.s.fault)
        self.assert_partial()  # B still blocked; operator must reconcile first
        self.cycles.feeding_finished(self.r.clock.t)  # explicit manual G event
        self.assertEqual(self.s.cycle_status, 'SETTLING')
        self.assertEqual(self.s.cycle_id, 1)
        self.all_off()

    def test_mixer_failure_does_not_complete_cycle(self):
        self.start()
        self.until(lambda: self.r.mixer.is_running)
        self.s.fault = 'External electrical fault'
        self.tick()
        self.assertEqual(self.s.feeding_status, 'FAULT')
        self.assert_partial()

    def test_previous_confirmation_not_carried_into_new_feed(self):
        self.s.pump_mass_confirmed = self.s.auger_mass_confirmed = True
        self.start()
        self.until(lambda: self.s.feeding_status == 'WATER')
        self.assertFalse(self.s.pump_mass_confirmed)
        self.assertFalse(self.s.auger_mass_confirmed)
        self.runtime.stop()
        self.all_off()


if __name__ == '__main__':
    unittest.main()
