"""Cooperative single-channel NAU7802 sampling and session calibration.
No waiting for conversions, no filesystem writes, no bus reset during motion.
Calibration is deliberately manual; startup never assumes an empty platform.
"""
import math
import time
import config


class LoadCellController:
    def __init__(self, adc, state, now):
        self.adc, self.state = adc, state
        self.next_poll = now + config.LOAD_CELL_WARMUP_S
        self.first_deadline = self.next_poll + config.MASS_MAX_AGE_S
        self.zero = None
        self.zero_span = None
        self.factor = config.LOAD_CELL_COUNTS_PER_G
        if self.factor is not None and (not math.isfinite(self.factor) or self.factor == 0):
            self.factor = None
        self.capture = None
        self.values = []
        self.deadline = None
        self.last_raw_at = None
        self.discard_next = False
        self.cal_error = None
        state.load_cell_status = 'WARMUP' if adc is not None else ('UNAVAILABLE' if config.LOAD_CELL_ENABLED else 'DISABLED')

    @property
    def capture(self):
        return self.state.scale_capture

    @capture.setter
    def capture(self, value):
        self.state.scale_capture = value

    @property
    def is_busy(self):
        return self.capture is not None

    def invalidate(self, status, error=None):
        s = self.state
        s.load_cell_valid = False
        s.mass_g = None
        s.last_mass_update = None
        s.load_cell_status = status
        s.load_cell_error = error

    def start_acquisition(self, now):
        # No hardware power cycling: discard the conversion left in the ADC
        # from the idle interval before accepting a new measurement.
        self.last_raw_at = None
        self.state.load_cell_raw = None
        self.next_poll = max(now, self.next_poll)
        self.first_deadline = self.next_poll + config.MASS_MAX_AGE_S
        self.discard_next = True
        self.invalidate('ACQUIRING')

    def idle(self, status=None):
        if self.adc is None:
            return
        self.last_raw_at = None
        self.state.load_cell_raw = None
        if status is not None:
            self.invalidate(status)
        elif self.state.load_cell_status in (
                'OK', 'ACQUIRING', 'WARMUP', 'PAUSED', 'RESUMING'):
            self.invalidate('IDLE')
        else:
            # Preserve calibration results and diagnostic status/error.
            self.invalidate(self.state.load_cell_status, self.state.load_cell_error)

    def begin(self, mode, now):
        s = self.state
        if (self.adc is None or self.is_busy or s.motor_running or s.feeding_active
                or s.dispense_preparing or (s.mode != "MONITORING"
                and not (s.mode == "RESUMING" and mode == "ZERO"))):
            return False
        if mode not in ('ZERO', 'KNOWN', 'READ', 'RECOVER') or (mode == 'KNOWN' and self.zero is None):
            return False
        self.start_acquisition(now)
        if mode in ('READ', 'RECOVER'):
            self.capture = mode
            self.deadline = self.first_deadline
            return True
        self.cal_error = None
        if mode == 'ZERO':
            self.zero = self.zero_span = None
        self.capture = mode
        self.values = []
        self.deadline = now + config.LOAD_CELL_CAL_TIMEOUT_S
        self.invalidate('CAL ' + mode)
        print('# SCALE: hold load still for', mode)
        return True

    def cancel(self):
        if not self.is_busy:
            return False
        if self.capture in ('READ', 'RECOVER'):
            self.capture = None
            self.idle('READ CANCELLED')
            return True
        self.capture = None
        self.values = []
        self.zero = self.zero_span = None
        self.cal_error = None
        self.invalidate('CAL CANCELLED')
        return True

    def _finish(self):
        mode = self.capture
        self.capture = None
        values, self.values = self.values, []
        avg = sum(values) / len(values)
        span = max(values) - min(values)
        # Calibration uses a mean over the entire capture, not a live
        # dispensing reading. Allow a separate provisional noise limit.
        # Do not change MASS_STABLE_SPAN_G (used by dispensing controllers).
        cal_limit = getattr(config, 'LOAD_CELL_CAL_MAX_SPAN_G', 3.0)
        if not math.isfinite(cal_limit) or cal_limit <= 0:
            raise ValueError('Invalid calibration stability limit')
        if mode == 'ZERO':
            if self.factor is not None and span / abs(self.factor) > cal_limit:
                raise ValueError('Zero unstable: span={:.3f} g, limit={:.3f} g; retry Z'.format(span / abs(self.factor), cal_limit))
            self.zero, self.zero_span = avg, span
            self.invalidate('NEED WEIGHT' if self.factor is None else 'READY')
            print('# SCALE ZERO raw={:.2f} span={:.2f}'.format(avg, span))
        else:
            weight = config.LOAD_CELL_CAL_WEIGHT_G
            if not math.isfinite(weight) or weight <= 0 or weight > config.LOAD_CELL_MAX_NET_G:
                raise ValueError('Invalid known weight configuration')
            factor = (avg - self.zero) / weight
            if not math.isfinite(factor) or abs(factor) < 1.0:
                raise ValueError('Known weight produced insufficient change: zero={:.2f}, loaded={:.2f}, weight={:.2f} g'.format(self.zero, avg, weight))
            # Reject a calibration weight response too small relative to the
            # noise, even if the configured gram-span limit would permit it.
            if abs(avg - self.zero) < 20.0 * max(span, self.zero_span):
                raise ValueError('Known weight response too small relative to noise; use a larger known weight and repeat Z and K')
            if max(span, self.zero_span) / abs(factor) > cal_limit:
                raise ValueError('Calibration unstable: zero span={:.3f} g, loaded span={:.3f} g, limit={:.3f} g; repeat Z and K'.format(self.zero_span / abs(factor), span / abs(factor), cal_limit))
            self.factor = factor
            self.invalidate('READY')
            print('# SCALE CAL: LOAD_CELL_COUNTS_PER_G = {:.8f}'.format(factor))
            print('# SCALE CAL: zero={:.2f}, known_raw={:.2f}, zero_span_g={:.3f}, loaded_span_g={:.3f}, limit_g={:.3f}'.format(self.zero, avg, self.zero_span / abs(factor), span / abs(factor), cal_limit))

    def update(self, now):
        s = self.state
        if self.adc is None:
            return False
        if self.is_busy and (s.motor_running or s.feeding_active or now >= self.deadline):
            if self.capture in ('READ', 'RECOVER'):
                self.capture = None
                self.invalidate('READ ERROR', 'Measurement interrupted or timed out')
                return False
            self.cancel()
            self.cal_error = 'Calibration interrupted or timed out'
            self.invalidate('CAL ERROR', self.cal_error)
            print('# SCALE CAL ERROR:', self.cal_error)
            return False
        if s.last_mass_update is not None and now - s.last_mass_update > config.MASS_MAX_AGE_S:
            self.invalidate('STALE', 'No fresh ADC conversion')
        if now < self.next_poll:
            return False
        self.next_poll = now + config.LOAD_CELL_POLL_S
        try:
            if not self.adc.available():
                if not self.is_busy and ((self.last_raw_at is not None and now - self.last_raw_at > config.MASS_MAX_AGE_S) or (self.last_raw_at is None and now >= self.first_deadline)):
                    self.invalidate('STALE', 'No fresh ADC conversion')
                return False
            raw = self.adc.read()
            if self.discard_next:
                self.discard_next = False
                return False
            stamp = time.monotonic()
            if not math.isfinite(raw) or abs(raw) >= 8388600:
                raise ValueError('ADC saturated or invalid')
            self.last_raw_at = stamp
            s.load_cell_raw = raw
            if self.capture in ('READ', 'RECOVER'):
                self.capture = None
            elif self.is_busy:
                self.values.append(raw)
                if len(self.values) >= config.LOAD_CELL_CAL_SAMPLES:
                    self._finish()
                return True
            if self.zero is None or self.factor is None:
                if self.cal_error is not None:
                    self.invalidate('CAL ERROR', self.cal_error)
                else:
                    self.invalidate('NEED ZERO' if self.zero is None else 'NEED WEIGHT')
                return True
            mass = (raw - self.zero) / self.factor
            if not math.isfinite(mass) or abs(mass) > config.LOAD_CELL_MAX_NET_G:
                raise ValueError('Mass outside configured net range')
            s.mass_g = mass
            s.last_mass_update = stamp
            s.load_cell_valid = True
            s.load_cell_status = 'OK'
            s.load_cell_error = None
            return True
        except Exception as error:
            # Failed calibration must not leave an old factor/tare usable.
            if self.capture in ('ZERO', 'KNOWN') or s.load_cell_status in ('CAL ZERO', 'CAL KNOWN'):
                self.zero = self.zero_span = None
                self.factor = None
                self.cal_error = str(error)
                print('# SCALE CAL ERROR:', self.cal_error)
            self.capture = None
            self.values = []
            self.invalidate('CAL ERROR' if self.cal_error is not None else 'ERROR', str(error))
            return False
