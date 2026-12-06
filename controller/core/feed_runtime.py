"""One owner for motor updates; full-feed cycle events only on verified success."""
import time
import math
import config
from core.safety_interlocks import start_block, motion_block
from controllers.mass_feedback import StableMass, read_mass


class FeedRuntime:
    def __init__(self, state, scale, cycles, pump=None, auger=None, feeding=None, auto_tare=False, screen=None):
        self.state, self.scale, self.cycles = state, scale, cycles
        self.pump, self.auger, self.feeding = pump, auger, feeding
        self.cycle_started = False
        self.auto_tare = auto_tare
        self.screen = screen
        self.pending = None
        self.tare_deadline = 0.0
        self.tare_committed = False
        self.tare_samples = StableMass()

    @property
    def pending(self):
        return self._pending

    @pending.setter
    def pending(self, command):
        self._pending = command
        self.state.dispense_preparing = command is not None

    @property
    def preparing(self):
        return self.pending is not None

    @property
    def is_busy(self):
        return (self.preparing or (self.feeding is not None and self.feeding.is_busy)
                or (self.pump is not None and self.pump.is_busy)
                or (self.auger is not None and self.auger.is_busy))

    def start(self, command):
        s = self.state
        if self.is_busy or self.scale.is_busy or start_block(s, "runtime") is not None:
            print('# Dispensing rejected: busy, faulted, overflow or ToF sampling')
            return False
        controller = {'w': self.pump, 'a': self.auger, 'b': self.feeding}.get(command)
        if controller is None:
            print('# Dispensing disabled: check config and hardware')
            return False
        if command == 'b' and self.cycles.feeding:
            print('# Finish/reconcile the previous manual feeding before B')
            return False
        if not getattr(config, {'w': 'PUMP_ENABLED', 'a': 'AUGER_ENABLED', 'b': 'FEEDING_ENABLED'}[command]):
            return False
        if (self.scale.adc is None or self.scale.zero is None or self.scale.factor is None
                or not math.isfinite(self.scale.factor) or self.scale.factor == 0):
            print('# Dispensing rejected: calibrate scale first')
            return False
        now = time.monotonic()
        self.scale.start_acquisition(now)
        self.pending = command
        self.tare_committed = False
        self.tare_deadline = now + 4.0
        self.tare_samples.reset(now + 0.5)
        label = 'AUTO TARE' if self.auto_tare else 'PRE-WEIGH'
        print('# ' + label + ': keep container still; motors off')
        if self.screen is not None:
            try:
                self.screen(label, 'Keep container still', 'Motors off; press to stop')
            except Exception as error:
                self.pending = None
                self.tare_committed = False
                self.scale.idle()
                print('# Dispensing preparation display failed:', error)
                return False
        return True

    def _start_controller(self, command, controller):
        s = self.state
        if start_block(s, 'runtime') is not None or self.scale.is_busy or (command == 'b' and self.cycles.feeding):
            print('# Dispensing start rejected: state changed')
            return False
        try:
            read_mass(s, time.monotonic())
            if self.screen is not None and command in ('w', 'a'):
                # No motor has been energized; keep routine TFT work out of
                # the fast path and show what the accepted job actually does.
                try:
                    self.screen('WEIGHED WATER' if command == 'w' else 'WEIGHED FLOUR',
                                'Target: {:.1f} g'.format(config.PUMP_TARGET_G if command == 'w' else config.AUGER_TARGET_G),
                                'Load cell controls motor',
                                'X / A0 stops' if getattr(config, 'STANDALONE_BUTTON_ENABLED', True) else 'X stops')
                except Exception as error:
                    print('# Dispensing display failed:', error)
                    return False
            started = controller.start()
        except (ValueError, RuntimeError) as error:
            print("# Invalid dispensing configuration:", error)
            return False
        if not started:
            print('# Dispensing start rejected')
            return False
        if command == 'b':
            # Pump start reserves supply and begins taring; no motor energized yet.
            self.cycles.feeding_started(time.monotonic())
            self.cycle_started = True
        return True

    def _handoff(self):
        command = self.pending
        self.pending = None
        self.tare_committed = False
        controller = {'w': self.pump, 'a': self.auger, 'b': self.feeding}[command]
        if not self._start_controller(command, controller):
            # No accepted dispensing job needs live ADC acquisition. A failed
            # motor stop remains reserved by its controller and fault latch.
            self.scale.idle()

    def _abort_tare(self, reason):
        self.pending = None
        self.tare_committed = False
        self.scale.idle()
        print('# PRE-DISPENSE aborted:', reason, '; no motor started')
        if self.screen is not None:
            self.screen('TARE NOT READY', str(reason), 'Check scale; retry when still')

    def _update_tare(self, now):
        s = self.state
        if (s.motor_running or s.feeding_active or motion_block(s, "runtime", allow_preparation=True) is not None
                or self.scale.is_busy or now >= self.tare_deadline):
            self._abort_tare('Unsafe state or unstable scale')
            return
        if not self.tare_committed:
            # An idle scale has no valid live mass. Wait cooperatively for
            # the new acquisition, but never accept stale or invalid data.
            if not s.load_cell_valid:
                if s.load_cell_status != 'ACQUIRING':
                    self._abort_tare('ADC invalid before dispense')
                return
            if not self.auto_tare:
                self._handoff()
                return
        if self.tare_committed:
            # Wait for a NEW ADC conversion calculated with the new offset.
            if not s.load_cell_valid:
                if s.load_cell_status != 'READY':
                    self._abort_tare('ADC invalid after zero')
                return
            try:
                mass, _ = read_mass(s, now)
                if abs(mass) > config.MASS_STABLE_SPAN_G:
                    raise RuntimeError('Mass shifted immediately after tare')
            except RuntimeError as error:
                self._abort_tare(error)
                return
            self._handoff()
            return
        try:
            baseline = self.tare_samples.update(s, now)
        except RuntimeError as error:
            self._abort_tare(error)
            return
        if baseline is None:
            return
        # Offset only, never change the calibrated slope. The existing
        # dispensing controllers still establish their own ingredient baselines.
        new_zero = self.scale.zero + baseline * self.scale.factor
        if not math.isfinite(new_zero) or abs(new_zero) >= 8388600:
            self._abort_tare('Invalid zero offset')
            return
        self.scale.zero = new_zero
        self.scale.zero_span = (max(self.tare_samples.values) - min(self.tare_samples.values)) * abs(self.scale.factor)
        self.scale.invalidate('READY')
        self.tare_committed = True
        print('# AUTO TARE COMPLETE: removed {:.3f} g offset'.format(baseline))

    def update(self, now):
        if self.preparing:
            self._update_tare(now)
            return
        if self.feeding is not None and self.feeding.is_busy:
            self.feeding.update(now)
        else:
            for controller in (self.pump, self.auger):
                if controller is not None and controller.is_busy:
                    controller.update(now)
        if self.cycle_started and not self.feeding.is_busy:
            self.cycle_started = False
            if self.state.feeding_status == 'COMPLETE' and self.state.fault is None:
                self.cycles.feeding_finished(time.monotonic())
            else:
                print('# PARTIAL FEED: fermentation paused; reconcile contents, then G manually')

    def stop(self):
        if self.preparing:
            self.pending = None
            self.tare_committed = False
            self.scale.idle()
            print('# PRE-DISPENSE cancelled; no motor started')
            return
        if self.feeding is not None and self.feeding.is_busy:
            self.feeding.stop()
        # Reattempt a failed stop without releasing fault latch.
        for controller in (self.pump, self.auger):
            if controller is not None and controller.is_busy:
                controller.stop()
        if self.cycle_started:
            self.cycle_started = False
            print('# PARTIAL FEED: fermentation paused; reconcile contents, then G manually')
