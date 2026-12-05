"""Supervised M2 -> M3 timed test; no weighing or automatic feed events.

Call update continuously while busy. No sleeping, TFT or serial output while
energized (except a cut-power warning if stop writes fail).
"""
import math
import time
import config


class TimedFeedController:
    def __init__(self, pump, auger, ina, state):
        self.pump, self.auger, self.ina, self.state = pump, auger, ina, state
        self.status = 'IDLE'
        self.error = None
        self.peak = 0.0
        self.min_bus = 99.0
        self.last_power = 0.0
        self.over_since = None
        self.step = 0
        self.step_at = 0.0
        self.started = 0.0
        self.deadline = 0.0
        self.prime_only = False
        self.auger_prime_only = False
        self.auger_prime_s = 0.0
        self.full_s = 0.0

    @property
    def is_busy(self):
        return self.status in ('PREPARE', 'RAMPING', 'PUMP', 'GAP', 'AUGER', 'STOP FAILED')

    def _off(self):
        # Always attempt both writes, even if the first fails.
        failed = []
        for name, motor in (('M2', self.pump), ('M3', self.auger)):
            try:
                motor.throttle = None
            except Exception:
                failed.append(name)
        if failed:
            self.status = 'STOP FAILED'
            self.error = 'Stop failed: ' + ','.join(failed)
            self.state.fault = self.error
            self.state.motor_running = True
            print('# CUT MOTOR POWER NOW:', self.error)
            return False
        return True

    def _finish(self, status, error=None):
        if not self._off():
            return False
        self.state.motor_running = False
        self.error = error
        if error is not None:
            self.state.fault = self.state.fault or (('Auger prime: ' if self.auger_prime_only else 'Timed feed: ') + str(error))
        self.status = 'FAULT' if self.state.fault is not None else status
        print('# AUGER PRIME' if self.auger_prime_only else ('# PRIME' if self.prime_only else '# TIMED FEED'), self.status, self.state.fault or '',
              'peak {:.1f}mA min {:.3f}V'.format(self.peak, self.min_bus) if self.min_bus < 99 else '')
        return self.status != 'FAULT'

    def stop(self):
        if not self.is_busy:
            return False
        return self._finish('STOPPED')

    def _check_power(self, idle=False, pump=False):
        bus = self.ina.bus_voltage
        shunt = self.ina.shunt_voltage
        current = shunt / config.MOTOR_SHUNT_OHMS * 1000.0
        supply = bus + shunt
        if self.ina.overflow or not all(math.isfinite(x) for x in (bus, current, supply)):
            raise RuntimeError('Invalid INA219 reading')
        self.peak = max(self.peak, current)
        self.min_bus = min(self.min_bus, bus)
        if supply > config.MOTOR_MAX_SUPPLY_V or current < -100:
            raise RuntimeError('Unsafe supply: supply={:.3f}V (max {:.3f}V), bus={:.3f}V, current={:.1f}mA, phase={}'.format(supply, config.MOTOR_MAX_SUPPLY_V, bus, current, self.status))
        if current >= config.MOTOR_SINGLE_MAX_MA:
            raise RuntimeError('High current {:.0f}mA'.format(current))
        if bus < config.MOTOR_MIN_BUS_V:
            raise RuntimeError('Low bus {:.2f}V'.format(bus))
        now = time.monotonic()
        if idle:
            if abs(current) >= config.MOTOR_IDLE_MAX_MA:
                raise RuntimeError('Unexpected idle current')
            self.over_since = None
        else:
            limit = config.PUMP_SUSTAINED_MAX_MA if pump else config.AUGER_SUSTAINED_MAX_MA
            duration = config.PUMP_OVERLOAD_S if pump else config.AUGER_OVERLOAD_S
            if current >= limit:
                if self.over_since is None:
                    self.over_since = now
                elif now - self.over_since >= duration:
                    raise RuntimeError('Sustained overload {:.0f}mA'.format(current))
            else:
                self.over_since = None
        return now

    def _sample(self, pump):
        gap = config.PUMP_MAX_SAMPLE_GAP_S if pump else config.MOTOR_MAX_SAMPLE_GAP_S
        if time.monotonic() - self.last_power > gap:
            raise RuntimeError('Motor monitoring delayed')
        now = self._check_power(pump=pump)
        if now - self.last_power > gap:
            raise RuntimeError('Motor monitoring delayed')
        self.last_power = now
        return now

    def start(self, prime_only=False, auger_prime_only=False):
        s = self.state
        if prime_only and auger_prime_only:
            return False
        enabled = config.AUGER_ENABLED if auger_prime_only else (config.PUMP_ENABLED if prime_only else config.TIMED_FEED_TEST_ENABLED)
        if (not enabled or self.is_busy or s.motor_running
                or s.feeding_active or s.fault is not None or s.tof_sampling or s.overflow_warning):
            print('# Timed feed rejected: disabled, busy, sampling or faulted')
            return False
        if auger_prime_only:
            duration = getattr(config, 'AUGER_PRIME_S', 5.0)
            if not (math.isfinite(duration) and 0 < duration <= 5.0
                    and math.isfinite(config.AUGER_THROTTLE) and 0 < abs(config.AUGER_THROTTLE) <= 1):
                print('# Auger prime rejected: invalid duration or throttle')
                return False
            self.auger_prime_s = duration
            full_s = 0.0
        else:
            steps = config.PUMP_RAMP_STEPS
            full_s = getattr(config, 'PUMP_PRIME_FULL_S', 10.0) if prime_only else config.TIMED_FEED_PUMP_FULL_S
            if not (math.isfinite(full_s) and 0 < full_s <= (10.0 if prime_only else config.TIMED_FEED_MAX_STAGE_S)
                    and steps == (0.65, 0.75, 0.85, 0.95, 1.0)
                    and config.PUMP_RAMP_STEP_S == 0.045 and config.PUMP_RAMP_MAX_S == 0.35):
                print('# Timed pump rejected: invalid test configuration')
                return False
            if not prime_only and not (0 < config.TIMED_FEED_PUMP_FULL_S <= config.TIMED_FEED_MAX_STAGE_S <= 5.0
                    and 0 < config.TIMED_FEED_AUGER_S <= config.TIMED_FEED_MAX_STAGE_S
                    and 0.5 <= config.TIMED_FEED_GAP_S <= 5.0
                    and 0 < abs(config.AUGER_THROTTLE) <= 1):
                print('# Timed feed rejected: invalid configuration')
                return False
        self.prime_only = prime_only
        self.auger_prime_only = auger_prime_only
        self.full_s = full_s
        self.peak, self.min_bus, self.error = 0.0, 99.0, None
        s.motor_running = True  # Reserve during preflight and the entire gap.
        self.status = 'PREPARE'
        try:
            if not self._off():
                return False
            self._check_power(idle=True)
            if self.auger_prime_only:
                print('# AUGER PRIME: M3 {:.1f}s max; X stops; no ingredient mass credited'.format(self.auger_prime_s))
            elif self.prime_only:
                print('# PRIME: M2 ramp + {:.1f}s max; X stops; no ingredient mass credited'.format(self.full_s))
            else:
                print('# TIMED FEED: M2 ramp + {:.1f}s water, then {:.1f}s gap, then M3 {:.1f}s flour; X stops'.format(
                    self.full_s, config.TIMED_FEED_GAP_S, config.TIMED_FEED_AUGER_S))
            self.deadline = time.monotonic() + 0.5
        except Exception as error:
            self._finish('FAULT', error)
            return False
        return True

    def update(self, now):
        if not self.is_busy or self.status == 'STOP FAILED':
            return
        try:
            if self.state.fault is not None or self.state.overflow_warning:
                raise RuntimeError(self.state.fault or 'Overflow warning')
            if self.status == 'PREPARE':
                if now < self.deadline:
                    return
                self._check_power(idle=True)
                if self.auger_prime_only:
                    self.status = 'AUGER'
                    self.started = self.last_power = time.monotonic()
                    self.deadline = self.started + self.auger_prime_s
                    self.auger.throttle = config.AUGER_THROTTLE
                    self._sample(False)
                    return
                self.step = 0
                self.status = 'RAMPING'
                self.started = self.last_power = time.monotonic()
                self.pump.throttle = config.PUMP_RAMP_STEPS[0]
                self.step_at = time.monotonic()
                self._sample(True)
                return
            if self.status == 'GAP':
                if now < self.deadline:
                    return
                self._check_power(idle=True)
                self.status = 'AUGER'
                self.started = self.last_power = time.monotonic()
                self.deadline = self.started + config.TIMED_FEED_AUGER_S
                self.auger.throttle = config.AUGER_THROTTLE
                self._sample(False)
                return
            pump = self.status in ('RAMPING', 'PUMP')
            interval = config.PUMP_SAMPLE_INTERVAL_S if pump else config.MOTOR_SAMPLE_INTERVAL_S
            gap = config.PUMP_MAX_SAMPLE_GAP_S if pump else config.MOTOR_MAX_SAMPLE_GAP_S
            if now - self.last_power > gap:
                raise RuntimeError('Motor monitoring delayed')
            # Also sample before reporting a completed time window or stepping duty.
            due = (now - self.step_at >= config.PUMP_RAMP_STEP_S if self.status == 'RAMPING'
                   else now >= self.deadline)
            if now - self.last_power >= interval or due:
                now = self._sample(pump)
            if self.status == 'RAMPING':
                if now - self.started >= config.PUMP_RAMP_MAX_S:
                    raise RuntimeError('Pump ramp deadline exceeded')
                if now - self.step_at >= config.PUMP_RAMP_STEP_S:
                    self.step += 1
                    self.pump.throttle = config.PUMP_RAMP_STEPS[self.step]
                    self.step_at = time.monotonic()
                    if self.step_at - self.started >= config.PUMP_RAMP_MAX_S:
                        raise RuntimeError('Pump ramp deadline exceeded')
                    self._sample(True)
                    if self.step == len(config.PUMP_RAMP_STEPS) - 1:
                        self.status = 'PUMP'
                        self.deadline = self.step_at + self.full_s
            elif self.status == 'PUMP' and now >= self.deadline:
                if self.prime_only:
                    self._finish('COMPLETE')
                    return
                if not self._off():
                    return
                self.status = 'GAP'
                print('# TIMED FEED: pump stopped; auger next')
                self.deadline = time.monotonic() + config.TIMED_FEED_GAP_S
            elif self.status == 'AUGER' and now >= self.deadline:
                self._finish('COMPLETE')
        except Exception as error:
            self._finish('FAULT', error)
