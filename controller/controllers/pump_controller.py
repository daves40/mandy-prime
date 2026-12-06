"""M2 continuous gravimetric water dispensing with non-blocking soft start.

Call update frequently, keep load-cell sampling active, and stop in finally.
Software protection is not a substitute for hardware current limiting.
"""
import math
import time
import config
from core.safety_interlocks import start_block, motion_block
from controllers.mass_feedback import read_mass, StableMass


class LowBusError(RuntimeError):
    pass


class PumpController:
    def __init__(self, motor, ina, state):
        self.motor, self.ina, self.state = motor, ina, state
        self.stable = StableMass()
        self.motor.throttle = None
        self.is_running = False
        self.started = 0.0
        self.on_total = 0.0
        self.last_power = 0.0
        self.over_since = None
        self.has_started = False
        self.flow_on_reference = 0.0
        self.previous_mass = None
        self.flow_reference = None
        self.phase_deadline = 0.0
        self.retry_at = 0.0
        self.run_started = 0.0
        self.last_mass_stamp = None
        self.ramp_index = 0
        self.ramp_step_at = 0.0

    @property
    def is_busy(self):
        return self.state.pump_status in (
            "TARING", "RAMPING", "DISPENSING", "SETTLING", "RETRY WAIT",
            "RECOVERY CHECK", "STOP FAILED")

    def _power(self, idle=False):
        bus = self.ina.bus_voltage
        shunt = self.ina.shunt_voltage  # volts, Adafruit CircuitPython INA219
        current = shunt / config.MOTOR_SHUNT_OHMS * 1000.0
        supply = bus + shunt
        if self.ina.overflow or not all(math.isfinite(x) for x in (bus, current, supply)):
            raise RuntimeError("Invalid INA219 reading")
        s = self.state
        s.pump_bus_v, s.pump_current_ma = bus, current
        s.pump_peak_ma = max(s.pump_peak_ma, current)
        if supply > config.MOTOR_MAX_SUPPLY_V or current < -100:
            reason = ("Overvoltage and reverse current" if supply > config.MOTOR_MAX_SUPPLY_V and current < -100
                      else "Supply overvoltage" if supply > config.MOTOR_MAX_SUPPLY_V
                      else "Reverse supply current")
            raise RuntimeError(
                "{}: supply={:.3f}V (max {:.3f}V), bus={:.3f}V, "
                "shunt={:.6f}V, current={:.1f}mA (reverse limit -100mA), "
                "phase={}, throttle={}, on_s={:.3f}".format(
                    reason, supply, config.MOTOR_MAX_SUPPLY_V, bus, shunt,
                    current, s.pump_status, s.pump_throttle,
                    max(0.0, time.monotonic() - self.run_started)
                    if self.is_running else self.on_total))
        if current >= config.MOTOR_SINGLE_MAX_MA:
            raise RuntimeError("High current {:.0f} mA".format(current))
        if idle and abs(current) >= config.MOTOR_IDLE_MAX_MA:
            raise RuntimeError("Unexpected idle current")
        now = time.monotonic()
        if not idle:
            if current >= config.PUMP_SUSTAINED_MAX_MA:
                if self.over_since is None:
                    self.over_since = now
                elif now - self.over_since >= config.PUMP_OVERLOAD_S:
                    raise RuntimeError("Pump sustained overload")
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
            self.state.pump_status = "STOP FAILED"
            self.state.pump_mass_confirmed = False
            self.state.pump_error = "Stop failed - cut power"
            self.state.fault = "Pump stop failed: {}".format(error)
            self.state.motor_running = True
            print("# CUT MOTOR POWER NOW:", self.state.fault)
            return False
        if self.is_running:
            self.on_total += max(0.0, time.monotonic() - self.run_started)
        self.is_running = False
        self.state.pump_on_s = self.on_total
        self.state.pump_throttle = 0.0
        self.over_since = None
        return True

    def _fault(self, error):
        if not self._off():
            return
        s = self.state
        s.pump_status = "FAULT"
        s.pump_mass_confirmed = False
        s.pump_error = str(error)
        s.fault = s.fault or "Pump: {}".format(error)
        s.motor_running = False
        s.pump_retry_wait_s = 0.0
        print("# Pump fault:", s.fault)

    def _retry(self, error):
        if not self._off():
            return
        s = self.state
        if self.has_started:
            self._fault(error)
            return
        if s.pump_retry_count >= config.PUMP_MAX_RETRIES:
            self._fault("Retries exhausted: {}".format(error))
            return
        delay = config.PUMP_RETRY_DELAYS_S[s.pump_retry_count]
        s.pump_retry_count += 1
        s.pump_status = "RETRY WAIT"
        s.pump_error = str(error)
        s.pump_retry_wait_s = delay
        self.retry_at = time.monotonic() + delay
        print("# Pump retry", s.pump_retry_count, str(error))

    def start(self, target_g=None):
        s = self.state
        if not config.PUMP_ENABLED:
            print("# Pump disabled: validate live mass feedback and integration first")
            return False
        if self.is_busy or start_block(s, "pump") is not None:
            return False
        target = config.PUMP_TARGET_G if target_g is None else target_g
        compensation = config.PUMP_CUTOFF_COMPENSATION_G
        deviation = config.PUMP_MAX_DEVIATION_G
        if not (math.isfinite(target) and math.isfinite(compensation)
                and math.isfinite(deviation) and 0 <= compensation < target
                and 0 < deviation < target <= config.PUMP_MAX_TARGET_G):
            raise ValueError("Invalid water target or compensation")
        now = time.monotonic()
        # A missing/unverified load cell must never cause motion.
        try:
            read_mass(s, now)
        except Exception as error:
            print("# Pump start rejected:", error)
            return False
        s.motor_running = True
        s.pump_status = "TARING"
        s.pump_target_g = target
        s.pump_cutoff_g = target - compensation
        s.pump_mass_at_stop_g = None
        s.pump_residual_g = None
        s.pump_error_g = None
        s.pump_on_s = 0.0
        s.pump_baseline_g = None
        s.pump_added_g = None
        s.pump_remaining_g = target
        s.pump_mass_confirmed = False
        s.pump_error = None
        s.pump_peak_ma = 0.0
        s.pump_retry_count = 0
        s.pump_retry_wait_s = 0.0
        s.water_added_g = 0.0
        self.started = now
        self.on_total = 0.0
        self.has_started = False
        self.flow_on_reference = 0.0
        self.previous_mass = None
        self.flow_reference = None
        self.last_mass_stamp = None
        try:
            self._power(idle=True)
            self._weigh("TARING")
        except LowBusError as error:
            self._retry(error)
        except Exception as error:
            self._fault(error)
        return self.is_busy and s.fault is None

    def _weigh(self, status):
        now = time.monotonic()
        self.state.pump_status = status
        self.state.pump_retry_wait_s = 0.0
        self.stable.reset(now + config.PUMP_SETTLE_S)
        self.phase_deadline = now + config.PUMP_STABLE_TIMEOUT_S
        self.last_power = now - config.PUMP_SAMPLE_INTERVAL_S

    def _record_mass(self, value, confirmed):
        s = self.state
        added = value - s.pump_baseline_g
        s.pump_added_g = added
        s.pump_remaining_g = max(0.0, s.pump_target_g - added)
        s.pump_mass_confirmed = confirmed
        # Only publish settled ingredient readings as feeding metrics.
        if confirmed:
            s.water_added_g = max(0.0, added)
        return added

    def _start_run(self):
        s = self.state
        if self.has_started:
            raise RuntimeError("Automatic pump restart prohibited")
        self._power(idle=True)
        _, self.last_mass_stamp = read_mass(s, time.monotonic())
        steps = config.PUMP_RAMP_STEPS
        if (config.PUMP_THROTTLE != 1.0 or len(steps) < 2
                or steps[-1] != config.PUMP_THROTTLE
                or not all(math.isfinite(x) and 0 < x <= 1 for x in steps)
                or any(a >= b for a, b in zip(steps, steps[1:]))
                or not 0 < config.PUMP_RAMP_STEP_S < config.PUMP_RAMP_MAX_S
                or not 0 < config.PUMP_SAMPLE_INTERVAL_S < config.PUMP_MAX_SAMPLE_GAP_S):
            raise RuntimeError("Invalid pump ramp configuration")
        self.run_started = time.monotonic()
        self.last_power = self.run_started
        self.flow_on_reference = self.run_started
        self.has_started = True
        self.is_running = True  # Mark before write for failure cleanup.
        self.over_since = None
        s.pump_status = "RAMPING"
        s.pump_mass_confirmed = False
        self.ramp_index = 0
        self.motor.throttle = steps[0]
        self.ramp_step_at = time.monotonic()
        s.pump_throttle = steps[0]
        # Sample immediately after energizing, as in the successful bench test.
        self._sample_active()

    def _sample_active(self):
        before = time.monotonic()
        if before - self.last_power > config.PUMP_MAX_SAMPLE_GAP_S:
            raise RuntimeError("Pump monitoring delayed")
        self._power()
        sampled = time.monotonic()
        if sampled - self.last_power > config.PUMP_MAX_SAMPLE_GAP_S:
            raise RuntimeError("Pump monitoring delayed")
        self.last_power = sampled
        return sampled

    def _advance_ramp(self, now):
        if self.state.pump_status != "RAMPING":
            return
        if now - self.run_started >= config.PUMP_RAMP_MAX_S:
            raise RuntimeError("Pump ramp deadline exceeded")
        if now - self.ramp_step_at < config.PUMP_RAMP_STEP_S:
            return
        # Never skip steps to catch up. Each transition follows a fresh
        # power sample and keeps all active-run protections enabled.
        if now - self.last_power >= config.PUMP_SAMPLE_INTERVAL_S:
            now = self._sample_active()
        if now - self.run_started >= config.PUMP_RAMP_MAX_S:
            raise RuntimeError("Pump ramp deadline exceeded")
        self.ramp_index += 1
        duty = config.PUMP_RAMP_STEPS[self.ramp_index]
        self.motor.throttle = duty
        self.ramp_step_at = time.monotonic()
        self.state.pump_throttle = duty
        if self.ramp_step_at - self.run_started >= config.PUMP_RAMP_MAX_S:
            raise RuntimeError("Pump ramp deadline exceeded")
        self._sample_active()
        if duty == config.PUMP_THROTTLE:
            self.state.pump_status = "DISPENSING"

    def _settled(self, value):
        s = self.state
        if not self.has_started:
            # Establish the baseline only immediately before the single run.
            s.pump_baseline_g = value
            self.previous_mass = value
            self.flow_reference = value
            self._record_mass(value, False)
            self._start_run()
            return
        if s.pump_status != "SETTLING":
            raise RuntimeError("Unexpected pump state after start")
        added = self._record_mass(value, True)
        s.pump_error_g = added - s.pump_target_g
        s.pump_residual_g = added - s.pump_mass_at_stop_g
        if value < self.previous_mass - config.PUMP_MASS_LOSS_G or added < 0:
            raise RuntimeError("Mass decreased unexpectedly")
        if added > s.pump_target_g + config.PUMP_MAX_DEVIATION_G:
            raise RuntimeError("Water target overshot: {:.2f} g".format(added))
        if added < s.pump_target_g - config.PUMP_MAX_DEVIATION_G:
            raise RuntimeError("Water target undershot: {:.2f} g".format(added))
        self.stop("COMPLETE")

    def update(self, now):
        s = self.state
        if not self.is_busy or s.pump_status == "STOP FAILED":
            return
        blocked = motion_block(s, "pump")
        if blocked is not None:
            self._fault(blocked)
            return
        try:
            if now - self.started >= config.PUMP_MAX_JOB_S:
                raise RuntimeError("Dispensing job timeout")
            # Never allow stale mass data to leave an energized motor running.
            value, stamp = read_mass(s, now)
            if self.is_running:
                now = time.monotonic()
                if now - self.last_power > config.PUMP_MAX_SAMPLE_GAP_S:
                    raise RuntimeError("Pump monitoring delayed")
                if now - self.last_power >= config.PUMP_SAMPLE_INTERVAL_S:
                    now = self._sample_active()
                s.pump_on_s = now - self.run_started
                if stamp > self.last_mass_stamp:
                    self.last_mass_stamp = stamp
                    added = self._record_mass(value, False)
                    if value < self.previous_mass - config.PUMP_MASS_LOSS_G:
                        raise RuntimeError("Mass decreased unexpectedly")
                    self.previous_mass = max(self.previous_mass, value)
                    if added > s.pump_target_g + config.PUMP_MAX_DEVIATION_G:
                        raise RuntimeError("Water target overshot: {:.2f} g".format(added))
                    if added >= s.pump_cutoff_g:
                        s.pump_mass_at_stop_g = added
                        if self._off():
                            self._weigh("SETTLING")
                        return
                    if value - self.flow_reference >= config.PUMP_NO_FLOW_G:
                        self.flow_reference = value
                        self.flow_on_reference = now
                if now - self.flow_on_reference >= config.PUMP_NO_FLOW_ON_S:
                    raise RuntimeError("No water dispensed; check priming, reservoir and tubing")
                if s.pump_on_s >= config.PUMP_MAX_ON_S:
                    raise RuntimeError("Pump energized time limit")
                self._advance_ramp(now)
                return
            if s.pump_status == "RETRY WAIT":
                s.pump_retry_wait_s = max(0.0, self.retry_at - now)
                if now < self.retry_at:
                    return
                self._weigh("RECOVERY CHECK")
                return
            if now >= self.phase_deadline:
                raise RuntimeError("Load cell did not stabilize")
            if now - self.last_power >= config.PUMP_SAMPLE_INTERVAL_S:
                self._power(idle=True)
                self.last_power = time.monotonic()
            stable = self.stable.update(s, time.monotonic())
            if stable is not None:
                self._settled(stable)
        except LowBusError as error:
            # Do not automatically restart after any energized fault.
            # Only preflight undervoltage may retry.
            if self.has_started:
                self._fault(error)
            else:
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
        s.pump_retry_wait_s = 0.0
        if s.fault is not None:
            s.pump_status = "FAULT"
            return False
        s.pump_status = status
        s.pump_error = None
        if status != "COMPLETE":
            s.pump_mass_confirmed = False
        print("# Pump", status, "settled water g:", s.water_added_g)
        return True
