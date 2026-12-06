"""Non-blocking M1 mixing with bounded undervoltage retries.

Software monitoring is not hardware current limiting.
"""
import math
import time
import config
from core.safety_interlocks import start_block, motion_block


class LowBusError(RuntimeError):
    pass


class MixerController:
    def __init__(self, motor, ina, state):
        self.motor = motor
        self.ina = ina
        self.state = state
        self.is_running = False
        self.started_at = 0.0
        self.last_sample = 0.0
        self.over_since = None
        self.completed_s = 0.0
        self.duration = 0.0
        self.throttle = 0.0
        self.retry_at = 0.0
        self.recovery_deadline = 0.0
        self.stable_since = None
        self.motor.throttle = None

    @property
    def is_busy(self):
        return self.is_running or self.state.mixer_status in (
            "RETRY WAIT", "RECOVERY CHECK", "STOP FAILED")

    def _read_power(self):
        bus = self.ina.bus_voltage
        shunt = self.ina.shunt_voltage
        current = shunt / config.MOTOR_SHUNT_OHMS * 1000.0
        supply = bus + shunt
        if self.ina.overflow or not all(math.isfinite(x) for x in (bus, current, supply)):
            raise RuntimeError("Invalid INA219 reading")
        self.state.mixer_current_ma = current
        self.state.mixer_bus_v = bus
        self.state.mixer_peak_ma = max(self.state.mixer_peak_ma, current)
        # Serious conditions always take precedence over low voltage.
        if supply > config.MOTOR_MAX_SUPPLY_V:
            raise RuntimeError("High supply {:.2f} V".format(supply))
        if current < -100:
            raise RuntimeError("Reverse supply current")
        if current >= config.MOTOR_SINGLE_MAX_MA:
            raise RuntimeError("High current {:.0f} mA".format(current))
        return bus, current

    def _check_idle(self):
        bus, current = self._read_power()
        if abs(current) >= config.MOTOR_IDLE_MAX_MA:
            raise RuntimeError("Unexpected idle current")
        if bus < config.MOTOR_MIN_BUS_V:
            raise LowBusError("Low bus {:.2f} V".format(bus))
        return bus

    def start(self, duration=None, throttle=None):
        blocked = start_block(self.state, "mixer")
        if self.is_busy or blocked is not None:
            print("# Mixer start rejected:", blocked or "busy")
            return False
        duration = config.MIXER_DURATION_S if duration is None else duration
        throttle = config.MIXER_THROTTLE if throttle is None else throttle
        if not (math.isfinite(duration) and 0 < duration <= config.MIXER_MAX_DURATION_S):
            raise ValueError("Invalid mixer duration")
        if not (math.isfinite(throttle) and 0 < abs(throttle) <= 1.0):
            raise ValueError("Invalid mixer throttle")
        self.duration = duration
        self.throttle = throttle
        self.completed_s = 0.0
        self.state.mixer_elapsed_s = 0.0
        self.state.mixer_remaining_s = duration
        self.state.mixer_peak_ma = 0.0
        self.state.mixer_retry_count = 0
        self.state.mixer_retry_wait_s = 0.0
        self.state.mixer_error = None
        # Reserve the shared motor supply during the entire job, including retries.
        self.state.motor_running = True
        self._attempt_start()
        return self.is_busy and self.state.fault is None

    def _attempt_start(self):
        try:
            self._check_idle()
            self.over_since = None
            self.started_at = time.monotonic()
            self.last_sample = self.started_at
            self.is_running = True  # Set before write, for failure cleanup.
            self.state.mixer_status = "RUNNING"
            self.state.mixer_throttle = self.throttle
            self.state.mixer_retry_wait_s = 0.0
            self.motor.throttle = self.throttle
            self.update(time.monotonic(), force=True)
        except LowBusError as error:
            self._schedule_retry(error)
        except Exception as error:
            self._latch(error)
        if self.is_running and self.state.fault is None:
            print("# Mixer running: {:.2f}s remaining, retry {}/{}".format(
                self.state.mixer_remaining_s, self.state.mixer_retry_count,
                config.MIXER_MAX_RETRIES))

    def _progress(self, now):
        elapsed = self.completed_s
        if self.is_running:
            elapsed += max(0.0, now - self.started_at)
        self.state.mixer_elapsed_s = min(self.duration, elapsed)
        self.state.mixer_remaining_s = max(0.0, self.duration - elapsed)

    def _off(self):
        """Stop first; preserve progress. A failed write is never retryable."""
        was_running = self.is_running
        try:
            self.motor.throttle = None
        except Exception as error:
            self.state.fault = "Mixer stop failed: {}".format(error)
            self.state.mixer_error = "Stop failed - cut power"
            self.state.mixer_status = "STOP FAILED"
            self.state.motor_running = True  # Output state unknown; keep reserved.
            print("# CUT MOTOR POWER NOW:", self.state.fault)
            return False
        if was_running:
            self._progress(time.monotonic())
            self.completed_s = self.state.mixer_elapsed_s
        self.is_running = False
        self.state.mixer_throttle = 0.0
        self.over_since = None
        return True

    def _latch(self, error):
        if not self._off():
            return
        self.state.fault = self.state.fault or "Mixer: {}".format(error)
        self.state.mixer_error = str(error)
        self.state.mixer_status = "FAULT"
        self.state.motor_running = False
        self.state.mixer_retry_wait_s = 0.0
        print("# Mixer fault latched:", self.state.fault)

    def _schedule_retry(self, error):
        if not self._off():
            return
        if self.state.mixer_retry_count >= config.MIXER_MAX_RETRIES:
            self._latch("Retries exhausted: {}".format(error))
            return
        # A trip at the end of the run is still a fault, not a success.
        if self.state.mixer_remaining_s <= 0.0:
            self._latch(error)
            return
        delay = config.MIXER_RETRY_DELAYS_S[self.state.mixer_retry_count]
        self.state.mixer_retry_count += 1
        self.state.mixer_error = str(error)
        self.state.mixer_status = "RETRY WAIT"
        self.state.motor_running = True
        self.state.mixer_retry_wait_s = delay
        self.retry_at = time.monotonic() + delay
        self.stable_since = None
        print("# Mixer retry {}/{} in {:.1f}s: {}".format(
            self.state.mixer_retry_count, config.MIXER_MAX_RETRIES, delay, error))

    def _recover(self, now):
        if self.state.mixer_status == "RETRY WAIT":
            self.state.mixer_retry_wait_s = max(0.0, self.retry_at - now)
            if now < self.retry_at:
                return
            self.state.mixer_status = "RECOVERY CHECK"
            self.recovery_deadline = now + config.MIXER_RECOVERY_TIMEOUT_S
            self.last_sample = now - config.MIXER_RECOVERY_SAMPLE_S
            self.stable_since = None
        if now >= self.recovery_deadline:
            self._schedule_retry("Recovery voltage not stable")
            return
        if now - self.last_sample < config.MIXER_RECOVERY_SAMPLE_S:
            return
        # A gap in observations breaks the stability window.
        if now - self.last_sample > config.MOTOR_MAX_SAMPLE_GAP_S:
            self.stable_since = None
        try:
            self._check_idle()
        except LowBusError:
            self.stable_since = None
            self.last_sample = time.monotonic()
            return
        except Exception as error:
            self._latch(error)
            return
        self.last_sample = time.monotonic()
        if self.last_sample >= self.recovery_deadline:
            self._schedule_retry("Recovery voltage not stable")
            return
        if self.stable_since is None:
            self.stable_since = self.last_sample
        elif self.last_sample - self.stable_since >= config.MIXER_RECOVERY_STABLE_S:
            self._attempt_start()

    def update(self, now, force=False):
        if self.state.mixer_status == "STOP FAILED":
            return
        if self.is_busy:
            blocked = motion_block(self.state, "mixer")
            if blocked is not None:
                self._latch(blocked)
                return
        if self.state.mixer_status in ("RETRY WAIT", "RECOVERY CHECK"):
            self._recover(now)
            return
        if not self.is_running or self.state.fault is not None:
            return
        self._progress(now)
        try:
            if now - self.last_sample > config.MOTOR_MAX_SAMPLE_GAP_S:
                raise RuntimeError("Mixer monitoring delayed")
            # Check power even when duration expires, before reporting success.
            if not force and self.state.mixer_remaining_s > 0 and now - self.last_sample < config.MOTOR_SAMPLE_INTERVAL_S:
                return
            bus, current = self._read_power()
            sampled_at = time.monotonic()
            if sampled_at - self.last_sample > config.MOTOR_MAX_SAMPLE_GAP_S:
                raise RuntimeError("Mixer monitoring delayed")
            self.last_sample = sampled_at
            if current >= config.MIXER_SUSTAINED_MAX_MA:
                if self.over_since is None:
                    self.over_since = sampled_at
                elif sampled_at - self.over_since >= config.MIXER_OVERLOAD_S:
                    raise RuntimeError("Sustained overload {:.0f} mA".format(current))
                # Never automatically restart a low-voltage, high-current event.
                if bus < config.MOTOR_MIN_BUS_V:
                    raise RuntimeError("Low bus with elevated current")
            else:
                self.over_since = None
                if bus < config.MOTOR_MIN_BUS_V:
                    raise LowBusError("Low bus {:.2f} V".format(bus))
            self._progress(sampled_at)
            if self.state.mixer_remaining_s <= 0:
                self.stop("COMPLETE")
        except LowBusError as error:
            self._schedule_retry(error)
        except Exception as error:
            self._latch(error)

    def stop(self, status="STOPPED"):
        if not self._off():
            return False
        self.state.motor_running = False
        self.state.mixer_retry_wait_s = 0.0
        if self.state.fault is not None:
            self.state.mixer_status = "FAULT"
            return False  # Never clear a latched fault on stop.
        self.state.mixer_status = status
        self.state.mixer_error = None
        if status == "COMPLETE":
            self.state.mixer_remaining_s = 0.0
        print("# Mixer {}: {:.2f}s, peak {:.1f}mA, retries {}".format(
            status, self.state.mixer_elapsed_s, self.state.mixer_peak_ma,
            self.state.mixer_retry_count))
        if status == "COMPLETE":
            self.state.mixer_retry_count = 0
        return True
