"""One-button operational mode; no independent motor-driving path."""
import time
import math
import config


class Gesture:
    """Debounced edges; only idle ACTIVE accepts double click. Busy stops win."""
    def __init__(self, window=.40, debounce=.025):
        self.window, self.debounce = window, debounce
        self.raw = self.down = False
        self.changed = 0.0
        self.pending = None
        self.guard_until = 0.0

    def update(self, pressed, now, standby, busy):
        if pressed != self.raw:
            self.raw, self.changed = pressed, now
        edge = False
        if self.raw != self.down and now - self.changed >= self.debounce:
            self.down = self.raw
            edge = self.down
        # An overdue single click must not become a new double-click window.
        if self.pending is not None and (busy or now > self.pending):
            self.pending = None
            self.guard_until = now + self.window
            return 'standby'
        if edge:
            if busy and not standby:
                self.pending = None
                self.guard_until = now + self.window
                return 'standby'
            if now < self.guard_until:
                return None
            if standby:
                self.pending = None
                self.guard_until = now + self.window
                return 'resume'
            if self.pending is not None and now <= self.pending:
                self.pending = None
                self.guard_until = now + self.window
                return 'demo'
            self.pending = now + self.window
        if self.pending is not None and now >= self.pending:
            self.pending = None
            self.guard_until = now + self.window
            return 'standby'
        return None


class Standalone:
    def __init__(self, state, hardware, sensors, scale, hygrometer, fermentation,
                 cycles, runtime, mixer, timed, display, wireless):
        import board
        import digitalio
        self.pin = digitalio.DigitalInOut(board.A0)
        self.pin.switch_to_input(pull=digitalio.Pull.UP)
        self.gesture = Gesture()
        # A held button at boot must be released before it can resume.
        self.gesture.raw = self.gesture.down = not self.pin.value
        self.state, self.hardware, self.sensors, self.scale = state, hardware, sensors, scale
        self.hygrometer, self.fermentation, self.cycles = hygrometer, fermentation, cycles
        self.runtime, self.mixer, self.timed = runtime, mixer, timed
        self.display, self.wireless = display, wireless
        self.standby = False
        self.initial = True
        self.resume_at = None
        self.auto_zero = False
        self.next_power = 0.0
        self.stop_unknown = False
        self.notice = ''
        self.notice_until = 0.0
        self.enter(time.monotonic())

    @property
    def busy(self):
        return (self.runtime.is_busy or self.state.motor_running or self.state.feeding_active
                or self.scale.is_busy or (self.mixer is not None and self.mixer.is_busy)
                or (self.timed is not None and self.timed.is_busy) or self.resume_at is not None)

    def discard_tof(self, now):
        t, s = self.sensors.tof, self.state
        t.sampling = False
        t.samples = []
        t.samples_taken = 0
        t.discard_pending = True
        s.tof_sampling = False
        s.tof_samples_taken = s.tof_sample_count = 0
        s.tof_valid = False
        s.height_mm = s.distance_mm = s.last_tof_update = None
        self.sensors.tof_timer.next_run = now
        s.next_tof_update = now

    def enter(self, now):
        self.standby = True
        self.resume_at = None
        self.auto_zero = False
        self.state.mode = 'STANDBY'
        # Cancel all jobs/retries, not merely their current output. Do this
        # before any display, sensor or radio work.
        failed = False
        interrupted_dispense = self.runtime.is_busy and not self.runtime.preparing
        for controller in (self.runtime, self.timed, self.mixer):
            try:
                if controller is not None and controller.is_busy:
                    controller.stop()
            except Exception as error:
                failed = True
                self.state.fault = self.state.fault or 'Standby cancellation failed: ' + str(error)
        try:
            self.hardware.stop_motors()
        except Exception as error:
            failed = True
            self.state.fault = 'Standby motor stop failed: ' + str(error)
        # Never clear existing faults or pretend an unknown stop succeeded.
        self.stop_unknown = failed or self.runtime.is_busy or (self.timed is not None and self.timed.is_busy) or (self.mixer is not None and self.mixer.is_busy)
        if self.stop_unknown:
            self.state.motor_running = True
        else:
            self.state.motor_running = False
        if interrupted_dispense and self.state.fault is None:
            self.state.fault = "Standby interrupted dispense; reconcile ingredients"
        if self.scale.is_busy:
            self.scale.cancel()
        self.scale.idle()
        self.scale.invalidate('STANDBY')
        self.state.hygrometer_valid = False
        self.state.hygrometer_status = 'STANDBY'
        self.state.last_humidity_update = None
        self.discard_tof(now)
        if not self.stop_unknown:
            try:
                self.hardware.tof.stop_ranging()
            except Exception as error:
                self.state.fault = self.state.fault or 'ToF stop failed: ' + str(error)
        self.wireless.pause()
        self.wireless.next_snapshot = now
        self.notice = ''
        self.notice_until = 0.0
        self.display.operating_screen('CUT MOTOR POWER' if self.stop_unknown else 'STANDBY',
                                      'Stop not confirmed' if self.stop_unknown else (str(self.state.fault) if self.state.fault else 'Operations paused'),
                                      'Cut motor supply' if self.stop_unknown else 'Press to resume',
                                      'Inspect before restart' if self.state.fault else '')
        print('# STANDBY; cut motor power' if self.stop_unknown else '# STANDBY; motors disabled')

    def resume(self, now):
        if self.stop_unknown:
            return
        # No automatic re-energizing or fault acknowledgement.
        try:
            self.hardware.tof.start_ranging()
        except Exception as error:
            self.state.fault = self.state.fault or 'ToF resume failed: ' + str(error)
            self.display.operating_screen('CHECK MAIN UNIT', str(self.state.fault),
                                          'Still in standby', 'Inspect before retry')
            return
        self.standby = False
        self.state.mode = 'RESUMING'
        self.resume_at = now + 2.0
        self.discard_tof(self.resume_at)
        self.hygrometer.phase = 'STATUS'
        self.hygrometer.next_action = self.resume_at
        self.hygrometer.deadline = None
        self.scale.last_raw_at = None
        self.scale.next_poll = self.resume_at
        self.scale.first_deadline = self.resume_at + config.MASS_MAX_AGE_S
        self.scale.invalidate('RESUMING')
        # First deliberate resume establishes a tare using the saved slope.
        # Later maintenance preserves the tare; a missing tare is also restored.
        self.auto_zero = self.scale.factor is not None and self.scale.zero is None
        if not self.initial:
            # Every maintenance interval is a possible discontinuity. Preserve
            # the prior profile, but never regress across the gap or claim a feed.
            self.cycles.close_cycle(now)
            self.fermentation.reset_analysis()
            if not self.cycles.feeding:
                self.fermentation.feeding = False
                self.fermentation.settle_until = now + config.FEED_SETTLING_TIME
                self.state.fermentation_phase = 'SETTLING'
                self.cycles.start_cycle(now)
        self.initial = False
        self.display.operating_screen('RESUMING', 'Keep jar still', 'Scale settling')
        self.wireless.pause()
        self.wireless.next_snapshot = now

    def demo(self, now):
        if self.busy or self.standby or self.state.fault or self.cycles.feeding or self.state.overflow_warning:
            self.message(now, 'DEMO BLOCKED', 'Check fault / partial feed')
            return
        if self.runtime.feeding is None:
            self.message(now, 'DEMO DISABLED', 'Enable full feed in config')
            return
        # Discard any incomplete height batch, then reuse the B command's guards.
        self.discard_tof(now)
        self.sensors.tof_timer.next_run = now + config.TOF_INTERVAL
        if not self.runtime.start('b'):
            self.message(now, 'DEMO NOT READY', 'Check scale / hardware')

    def message(self, now, title, detail):
        self.notice, self.notice_until = title, now + 2.0
        if self.state.fault is not None or self.state.overflow_warning:
            self.notice_until = now
            self.display.update(self.state, now)
        else:
            self.display.operating_screen(title, detail, 'No motor started')

    def poll(self, now):
        # Called before *all* main-loop job updates, including retry paths.
        action = self.gesture.update(not self.pin.value, now, self.standby, self.busy)
        if action == 'standby':
            self.enter(now)
        elif action == 'resume':
            self.resume(now)
        elif action == 'demo':
            self.demo(now)
        return action

    def paused(self, now):
        """True means main must not run normal sensors/jobs/serial commands."""
        if self.standby:
            if self.stop_unknown:
                # Do not permit resume after uncertain cancellation; require
                # physical isolation/inspection and restart. Reattempt all-off.
                if now >= self.next_power:
                    self.next_power = now + .5
                    try:
                        self.hardware.stop_motors()
                    except Exception:
                        pass
                return True
            if now >= self.next_power and self.hardware.ina is not None:
                self.next_power = now + .5
                try:
                    ina = self.hardware.ina
                    bus, shunt = ina.bus_voltage, ina.shunt_voltage
                    current = shunt / config.MOTOR_SHUNT_OHMS * 1000.0
                    if ina.overflow or not all(math.isfinite(x) for x in (bus, shunt, current)) or abs(current) >= config.MOTOR_IDLE_MAX_MA or bus + shunt > config.MOTOR_MAX_SUPPLY_V:
                        self.state.fault = self.state.fault or 'Unsafe standby supply/current'
                        self.display.operating_screen('STANDBY', 'Check motor supply', 'Motors disabled')
                except Exception as error:
                    self.state.fault = self.state.fault or 'Standby power read failed: ' + str(error)
            return True
        if self.resume_at is not None:
            if now < self.resume_at:
                return True
            if self.auto_zero:
                if self.scale.begin('ZERO', time.monotonic()):
                    self.auto_zero = False
                elif now < self.resume_at + 3.0:
                    return True
                else:
                    self.auto_zero = False
            if self.scale.is_busy:
                self.scale.update(time.monotonic())
                if self.scale.is_busy:
                    return True
            self.scale.idle()
            self.resume_at = None
            self.state.mode = 'MONITORING'
            self.wireless.pause()
            self.wireless.next_snapshot = now
            self.display.update(self.state, now)
            return False
        return self.gesture.pending is not None

    def close(self):
        self.pin.deinit()
