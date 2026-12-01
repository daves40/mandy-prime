"""M1 gravimetric dispensing. No blocking sleeps; encoder is diagnostic only.

Call update frequently, keep load-cell sampling active, and stop in finally.
Software protection is not a substitute for hardware current limiting.
"""
import math
import time
import config
from controllers.mass_feedback import read_mass, StableMass


class LowBusError(RuntimeError):
    pass


class AugerController:
    def __init__(self, motor, encoder, ina, state):
        self.motor, self.encoder, self.ina, self.state = motor, encoder, ina, state
        self.stable = StableMass()
        self.motor.throttle = None
        self.is_running = False
        self.started = 0.0
        self.on_total = 0.0
        self.last_power = 0.0
        self.over_since = None
        self.pulses = 0
        self.no_flow = 0
        self.previous_mass = None
        self.flow_reference = None
        self.origin = 0
        self.phase_deadline = 0.0
        self.retry_at = 0.0
        self.pulse_started = 0.0
        self.pulse_origin = 0
        self.last_count = 0
        self.last_motion = 0.0
        self.require_motion = False

    @property
    def is_busy(self):
        return self.state.auger_status in (
            "TARING", "COARSE", "FINE", "SETTLING", "RETRY WAIT",
            "RECOVERY CHECK", "STOP FAILED")

    def _power(self, idle=False):
        bus = self.ina.bus_voltage
        shunt = self.ina.shunt_voltage  # volts, Adafruit CircuitPython INA219
        current = shunt / config.MOTOR_SHUNT_OHMS * 1000.0
        supply = bus + shunt
        if self.ina.overflow or not all(math.isfinite(x) for x in (bus, current, supply)):
            raise RuntimeError("Invalid INA219 reading")
        s = self.state
        s.auger_bus_v, s.auger_current_ma = bus, current
        s.auger_peak_ma = max(s.auger_peak_ma, current)
        if supply > config.MOTOR_MAX_SUPPLY_V or current < -100:
            raise RuntimeError("Unsafe supply voltage/current")
        if current >= config.MOTOR_SINGLE_MAX_MA:
            raise RuntimeError("High current {:.0f} mA".format(current))
        if idle and abs(current) >= config.MOTOR_IDLE_MAX_MA:
            raise RuntimeError("Unexpected idle current")
        now = time.monotonic()
        if not idle:
            if current >= config.AUGER_SUSTAINED_MAX_MA:
                if self.over_since is None:
                    self.over_since = now
                elif now - self.over_since >= config.AUGER_OVERLOAD_S:
                    raise RuntimeError("Auger sustained overload")
                if bus < config.MOTOR_MIN_BUS_V:
                    raise RuntimeError("Low bus with elevated current")
            else:
                self.over_since = None
        if bus < config.MOTOR_MIN_BUS_V:
            raise LowBusError("Low bus {:.2f} V".format(bus))

    def _off(self):
        try:
            self.motor.throttle = None
        except Exception as error:
            self.state.auger_status = "STOP FAILED"
            self.state.auger_error = "Stop failed - cut power"
            self.state.fault = "Auger stop failed: {}".format(error)
            self.state.motor_running = True
            print("# CUT MOTOR POWER NOW:", self.state.fault)
            return False
        if self.is_running:
            self.on_total += max(0.0, time.monotonic() - self.pulse_started)
        self.is_running = False
        self.state.auger_throttle = 0.0
        self.over_since = None
        return True

    def _fault(self, error):
        if not self._off():
            return
        s = self.state
        s.auger_status = "FAULT"
        s.auger_error = str(error)
        s.fault = "Auger: {}".format(error)
        s.motor_running = False
        s.auger_retry_wait_s = 0.0
        print("# Auger fault:", s.fault)

    def _retry(self, error):
        if not self._off():
            return
        s = self.state
        if s.auger_retry_count >= config.AUGER_MAX_RETRIES:
            self._fault("Retries exhausted: {}".format(error))
            return
        delay = config.AUGER_RETRY_DELAYS_S[s.auger_retry_count]
        s.auger_retry_count += 1
        s.auger_status = "RETRY WAIT"
        s.auger_error = str(error)
        s.auger_retry_wait_s = delay
        self.retry_at = time.monotonic() + delay
        print("# Auger retry", s.auger_retry_count, str(error))

    def start(self, target_g=None):
        s = self.state
        if self.is_busy or s.motor_running or s.fault is not None or s.tof_sampling:
            return False
        target = config.AUGER_TARGET_G if target_g is None else target_g
        if not (math.isfinite(target) and config.AUGER_TOLERANCE_G < target <= config.AUGER_MAX_TARGET_G):
            raise ValueError("Invalid flour target")
        now = time.monotonic()
        # A missing/unverified load cell must never cause motion.
        try:
            read_mass(s, now)
        except Exception as error:
            print("# Auger start rejected:", error)
            return False
        s.motor_running = True
        s.auger_status = "TARING"
        s.auger_target_g = target
        s.auger_baseline_g = None
        s.auger_added_g = None
        s.auger_remaining_g = target
        s.auger_mass_confirmed = False
        s.auger_error = None
        s.auger_peak_ma = 0.0
        s.auger_retry_count = 0
        s.auger_retry_wait_s = 0.0
        s.auger_encoder_count = 0
        s.auger_rotations = 0.0
        s.flour_added_g = 0.0
        self.started = now
        self.on_total = 0.0
        self.pulses = 0
        self.no_flow = 0
        self.previous_mass = None
        self.flow_reference = None
        self.require_motion = False
        try:
            self.origin = self.encoder.position
            self._power(idle=True)
            self._weigh("TARING")
        except LowBusError as error:
            self._retry(error)
        except Exception as error:
            self._fault(error)
        return self.is_busy and s.fault is None

    def _weigh(self, status):
        now = time.monotonic()
        self.state.auger_status = status
        self.state.auger_retry_wait_s = 0.0
        self.stable.reset(now + config.AUGER_SETTLE_S)
        self.phase_deadline = now + config.AUGER_STABLE_TIMEOUT_S
        self.last_power = now - config.MOTOR_SAMPLE_INTERVAL_S

    def _record_mass(self, value, confirmed):
        s = self.state
        added = value - s.auger_baseline_g
        s.auger_added_g = added
        s.auger_remaining_g = max(0.0, s.auger_target_g - added)
        s.auger_mass_confirmed = confirmed
        # Only publish settled ingredient readings as feeding metrics.
        if confirmed:
            s.flour_added_g = max(0.0, added)
        return added

    def _position(self):
        count = self.encoder.position
        self.state.auger_encoder_count = count - self.origin
        self.state.auger_rotations = abs(count - self.origin) / config.AUGER_COUNTS_PER_REV
        return count

    def _start_pulse(self):
        s = self.state
        if self.pulses >= config.AUGER_MAX_PULSES or self.on_total >= config.AUGER_MAX_ON_S:
            raise RuntimeError("Dispensing pulse/time limit")
        self._power(idle=True)
        read_mass(s, time.monotonic())
        if not (0 < abs(config.AUGER_THROTTLE) <= 1):
            raise RuntimeError("Invalid auger throttle")
        fine = s.auger_remaining_g <= config.AUGER_FINE_ZONE_G
        duration = config.AUGER_FINE_PULSE_S if fine else config.AUGER_COARSE_PULSE_S
        duration = min(duration, config.AUGER_MAX_ON_S - self.on_total)
        self.pulse_origin = self._position()
        self.last_count = self.pulse_origin
        self.pulse_started = time.monotonic()
        self.last_motion = self.pulse_started
        self.last_power = self.pulse_started
        self.phase_deadline = self.pulse_started + duration
        self.is_running = True  # Mark before write for failure cleanup.
        self.require_motion = True
        self.pulses += 1
        self.over_since = None
        s.auger_status = "FINE" if fine else "COARSE"
        s.auger_throttle = config.AUGER_THROTTLE
        s.auger_mass_confirmed = False
        self.motor.throttle = config.AUGER_THROTTLE
        self._power()
        self.last_power = time.monotonic()

    def _settled(self, value):
        s = self.state
        if s.auger_baseline_g is None:
            s.auger_baseline_g = value
            self.previous_mass = value
            self.flow_reference = value
        added = self._record_mass(value, True)
        # A large mass decrease indicates disturbed weighing or removed jar.
        if added < -config.AUGER_MASS_LOSS_G or value < self.previous_mass - config.AUGER_MASS_LOSS_G:
            raise RuntimeError("Mass decreased unexpectedly")
        if self.require_motion:
            if abs(self._position() - self.pulse_origin) < config.AUGER_MIN_ENCODER_COUNTS:
                raise RuntimeError("Auger encoder did not move")
            if value - self.flow_reference < config.AUGER_NO_FLOW_G:
                self.no_flow += 1
            else:
                self.no_flow = 0
                self.flow_reference = value
            self.require_motion = False
        self.previous_mass = value
        if added > s.auger_target_g + config.AUGER_TOLERANCE_G:
            raise RuntimeError("Flour target overshot: {:.2f} g".format(added))
        if added >= s.auger_target_g - config.AUGER_TOLERANCE_G:
            self.stop("COMPLETE")
            return
        if self.no_flow >= config.AUGER_NO_FLOW_PULSES:
            raise RuntimeError("Auger turns but no flour dispensed")
        self._start_pulse()

    def update(self, now):
        s = self.state
        if not self.is_busy or s.auger_status == "STOP FAILED":
            return
        if s.fault is not None:
            self._fault(s.fault)
            return
        try:
            if now - self.started >= config.AUGER_MAX_JOB_S:
                raise RuntimeError("Dispensing job timeout")
            # Never allow stale mass data to leave an energized motor running.
            value, stamp = read_mass(s, now)
            self._position()
            if self.is_running:
                if now - self.last_power > config.MOTOR_MAX_SAMPLE_GAP_S:
                    raise RuntimeError("Auger monitoring delayed")
                if now - self.last_power >= config.MOTOR_SAMPLE_INTERVAL_S or now >= self.phase_deadline:
                    self._power()
                    sampled = time.monotonic()
                    if sampled - self.last_power > config.MOTOR_MAX_SAMPLE_GAP_S:
                        raise RuntimeError("Auger monitoring delayed")
                    self.last_power = sampled
                    now = sampled
                count = self.encoder.position
                if count != self.last_count:
                    self.last_count, self.last_motion = count, now
                if now - self.last_motion >= config.AUGER_STALL_S:
                    raise RuntimeError("Auger encoder stall")
                added = self._record_mass(value, False)
                if added < -config.AUGER_MASS_LOSS_G or value < self.previous_mass - config.AUGER_MASS_LOSS_G:
                    raise RuntimeError("Mass decreased unexpectedly")
                if (now >= self.phase_deadline or added >= s.auger_target_g - config.AUGER_TOLERANCE_G
                        or self.on_total + now - self.pulse_started >= config.AUGER_MAX_ON_S):
                    if self._off():
                        self._weigh("SETTLING")
                return
            if s.auger_status == "RETRY WAIT":
                s.auger_retry_wait_s = max(0.0, self.retry_at - now)
                if now < self.retry_at:
                    return
                self._weigh("RECOVERY CHECK")
                return
            if now >= self.phase_deadline:
                raise RuntimeError("Load cell did not stabilize")
            if now - self.last_power >= config.MOTOR_SAMPLE_INTERVAL_S:
                self._power(idle=True)
                self.last_power = time.monotonic()
            stable = self.stable.update(s, time.monotonic())
            if stable is not None:
                self._settled(stable)
        except LowBusError as error:
            # Motor remains off; preserve the original tare and reweigh before restart.
            # An interrupted pulse shorter than the stall window cannot prove a jam.
            if self.is_running and now - self.pulse_started < config.AUGER_STALL_S:
                self.require_motion = False
            self._retry(error)
        except Exception as error:
            self._fault(error)

    def stop(self, status="STOPPED"):
        if not self.is_busy:
            return False
        if not self._off():
            return False
        s = self.state
        s.motor_running = False
        s.auger_retry_wait_s = 0.0
        if s.fault is not None:
            s.auger_status = "FAULT"
            return False
        s.auger_status = status
        s.auger_error = None
        if status != "COMPLETE":
            s.auger_mass_confirmed = False
        print("# Auger", status, "settled flour g:", s.flour_added_g)
        return True
