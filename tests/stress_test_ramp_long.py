"""Mandy Prime motor power test. Import and call run() from the REPL.

run()                         # unloaded, sequential, default
run(mode="mixer_loaded")      # mixer only, with realistic load
run(mode="auger_loaded")      # auger only, with realistic load
run(mode="pump_water")        # pump only, with open water lines
run(mode="pump_startup")      # single protected M2 startup, buffered fast trace
run(mode="pump_ramp")         # single guarded ramp, then 3 s continuous at full speed
run(mode="pump_ramp", full_seconds=10)  # supervised 10 s at full speed
run(mode="pump_ramp", full_seconds=20)  # only after successful 10 s test
run(combined=True)             # OPTIONAL unloaded overlap after individual tests

Assumes a 0.100-ohm INA219 shunt (R100), 5 V / 2 A motor supply,
and verified M1/M2/M3 wiring. Software trips are not hardware protection.
Do not edit files, reset, disconnect USB, or leave the bench during a run.
Keep a physical motor-power disconnect within reach. No deliberate stalls.
"""
import time
import math
import board
import rotaryio
import displayio
import terminalio
from adafruit_display_text import label
from adafruit_motorkit import MotorKit
from adafruit_ina219 import INA219

SHUNT_OHMS = 0.100                 # VERIFY breakout marking R100 first
COUNTS_PER_REV = 1400              # provisional physical calibration
SAMPLE_S = 0.025                    # target interval, not a real-time guarantee
UI_S = 0.25
MAX_SAMPLE_GAP_S = 0.25
MIN_BUS_V = 4.50                    # at FeatherWing, after shunt
MAX_SUPPLY_V = 5.50                 # before shunt
TOTAL_HARD_MA = 1500
SINGLE_HARD_MA = 900
IDLE_MAX_MA = 100
REVERSE_MAX_MA = 100                # unexpected reverse supply current
# Conservative sustained SUPPLY-current thresholds, including idle load.
# Not winding-current limits. Mixer rating is unknown: verify its datasheet.
SUSTAINED_MA = (180, 650, 600)       # M1, M2, M3
SUSTAINED_S = 0.25
STALL_S = 0.50                     # no encoder movement for this long
MIN_ENCODER_STEP = 3
REST_S = 3.0
COMBINED_ESTIMATE_MAX_MA = 1000      # sum of observed individual peaks + margin
COMBINED_MARGIN = 1.30
PUMP_DIAG_S = 1.5                  # maximum commanded-on diagnostic window
PUMP_POST_S = 0.5                  # recovery trace, motor commanded off
PUMP_RAMP_STEPS = (0.65, 0.75, 0.85, 0.95, 1.0)
PUMP_RAMP_STEP_S = 0.045
PUMP_RAMP_MAX_S = 0.35
PUMP_RAMP_FULL_S = 3.0
PUMP_RAMP_MAX_GAP_S = 0.075
PUMP_LONG_TRACE_INTERVAL_S = 0.10  # logging only, NOT safety sampling
PUMP_TRACE_MAX = 768               # bounded trace; stop if buffer fills

OFF = (0.0, 0.0, 0.0)


class Trip(Exception):
    pass


class Screen:
    def __init__(self):
        self.display = board.DISPLAY
        self.group = displayio.Group()
        self.lines = []
        for y in (9, 29, 48, 67, 86, 105, 124):
            line = label.Label(terminalio.FONT, text=" ", color=0xFFFFFF,
                               x=4, y=y)
            self.group.append(line)
            self.lines.append(line)
        self.display.root_group = self.group

    def show(self, lines, color=0xFFFFFF):
        for i, item in enumerate(self.lines):
            msg = lines[i] if i < len(lines) else " "
            msg = msg[:38]
            if item.text != msg:
                item.text = msg
            item.color = color if i == 0 else 0xFFFFFF


def stop_all(motors):
    """Attempt every output even if one write fails; report failed writes."""
    failed = []
    for i, motor in enumerate(motors):
        try:
            motor.throttle = None
        except Exception:
            failed.append(i + 1)
    return failed


def check_stop(motors):
    failed = stop_all(motors)
    if failed:
        raise Trip("STOP WRITE FAILED M{}".format(failed))


def read_power(ina):
    # Use signed shunt voltage in VOLTS, not the library's mA current register.
    # Independent of the INA219 current-register calibration constant.
    bus = ina.bus_voltage
    shunt = ina.shunt_voltage
    if ina.overflow:
        raise Trip("INA219 overflow")
    ma = shunt / SHUNT_OHMS * 1000.0
    supply = bus + shunt
    watts = supply * ma / 1000.0
    if not all(math.isfinite(x) for x in (bus, shunt, ma, supply, watts)):
        raise Trip("Invalid INA219 reading")
    return bus, supply, ma, watts


def active_count(cmd):
    return sum(1 for x in cmd if x != 0)


def current_limit(cmd):
    n = active_count(cmd)
    if n == 0:
        return IDLE_MAX_MA
    if n == 1:
        return SINGLE_HARD_MA
    return TOTAL_HARD_MA


def sustained_limit(cmd):
    return sum(SUSTAINED_MA[i] for i in range(3) if cmd[i] != 0)


class Bench:
    def __init__(self, motors, ina, encoder, screen):
        self.motors = motors
        self.ina = ina
        self.encoder = encoder
        self.screen = screen
        self.start = time.monotonic()
        self.peak = 0.0
        self.min_v = 99.0
        self.energy_wh = 0.0
        self.last_t = self.start
        self.last = (0.0, 0.0, 0.0, 0.0)
        self.stage_name = "Preflight"
        self.cmd = OFF
        self.stage_peak = 0.0
        self.stage_min = 99.0
        self.summaries = []
        self.full_peaks = [0.0, 0.0, 0.0]
        self.pump_diag = None

    def check(self, reading, cmd):
        bus, supply, ma, _ = reading
        if bus < MIN_BUS_V:
            raise Trip("Low bus {:.2f} V".format(bus))
        if supply > MAX_SUPPLY_V:
            raise Trip("High supply {:.2f} V".format(supply))
        if ma < -REVERSE_MAX_MA:
            raise Trip("Reverse current {:.0f} mA".format(ma))
        if ma >= TOTAL_HARD_MA:
            raise Trip("Total current {:.0f} mA".format(ma))
        if ma >= current_limit(cmd):
            raise Trip("Stage current {:.0f} mA".format(ma))

    def read(self):
        reading = read_power(self.ina)
        now = time.monotonic()
        dt = now - self.last_t
        self.energy_wh += max(0.0, reading[3]) * dt / 3600.0
        self.last_t = now
        self.last = reading
        self.peak = max(self.peak, reading[2])
        self.min_v = min(self.min_v, reading[0])
        self.stage_peak = max(self.stage_peak, reading[2])
        self.stage_min = min(self.stage_min, reading[0])
        return now, reading, dt

    def report(self, now, elapsed, duration, rpm, count, status="RUN"):
        bus, supply, ma, watts = self.last
        a, p, m = (int(x * 100) for x in self.cmd)
        print("{:.3f},{},{},{},{},{:.3f},{:.3f},{:.1f},{:.3f},"
              "{:.1f},{:.3f},{:.5f},{},{:.1f},{}".format(
                  now - self.start, self.stage_name, a, p, m, bus, supply,
                  ma, watts, self.peak, self.min_v, self.energy_wh, count,
                  rpm, status))
        self.screen.show((
            "MANDY PRIME | " + status,
            "{} {:4.1f}/{:.0f}s".format(self.stage_name, elapsed, duration),
            "M1:{:3d}% M2:{:3d}% M3:{:3d}%".format(a, p, m),
            "Bus:{:.2f}V In:{:.2f}V".format(bus, supply),
            "I:{:5.0f}mA P:{:.2f}W".format(ma, watts),
            "Peak:{:.0f}mA Min:{:.2f}V".format(self.peak, self.min_v),
            "RPM:{:.0f} C:{} E:{:.1f}mWh".format(rpm, count,
                                                 self.energy_wh * 1000),
        ), 0x44DD88 if ma < 0.8 * current_limit(self.cmd) else 0xFFCC44)

    def stage(self, name, cmd, duration):
        self.stage_name = name
        self.cmd = cmd
        self.stage_peak = 0.0
        self.stage_min = 99.0
        # Every stage begins from OFF; verify idle before energizing.
        check_stop(self.motors)
        _, initial, _ = self.read()
        self.check(initial, OFF)
        self.stage_peak = 0.0
        self.stage_min = 99.0
        start = time.monotonic()
        self.last_t = start
        last_ui = start - UI_S
        last_enc_t = start
        last_count = self.encoder.position
        last_move_t = start
        move_count = last_count
        over_since = None
        rpm = 0.0
        sum_ma = 0.0
        sum_w = 0.0
        samples = 0
        n = active_count(cmd)
        try:
            # No direct reversal; each stage has a monitored rest before next.
            started = [0.0, 0.0, 0.0]
            for i, throttle in enumerate(cmd):
                if throttle != 0:
                    self.motors[i].throttle = throttle
                    started[i] = throttle
                    # For optional overlap, check after EACH new motor starts.
                    now, reading, dt = self.read()
                    self.check(reading, started)
                    if dt > MAX_SAMPLE_GAP_S:
                        raise Trip("Monitoring gap {:.2f}s".format(dt))
            while True:
                tick = time.monotonic()
                now, reading, dt = self.read()
                self.check(reading, cmd)
                if n and dt > MAX_SAMPLE_GAP_S:
                    raise Trip("Monitoring gap {:.2f}s".format(dt))
                bus, supply, ma, watts = reading
                if n and ma >= sustained_limit(cmd):
                    if over_since is None:
                        over_since = now
                    elif now - over_since >= SUSTAINED_S:
                        raise Trip("Sustained current {:.0f}mA".format(ma))
                else:
                    over_since = None
                count = self.encoder.position
                if cmd[0] != 0:
                    if abs(count - move_count) >= MIN_ENCODER_STEP:
                        last_move_t = now
                        move_count = count
                    if now - last_move_t >= STALL_S:
                        raise Trip("M1 encoder no movement")
                samples += 1
                sum_ma += ma
                sum_w += watts
                if now - last_ui >= UI_S:
                    enc_dt = now - last_enc_t
                    if enc_dt > 0:
                        rpm = (count - last_count) * 60.0 / (COUNTS_PER_REV * enc_dt)
                    last_count = count
                    last_enc_t = now
                    last_ui = now
                    self.report(now, now - start, duration, rpm, count)
                if now - start >= duration:
                    break
                delay = SAMPLE_S - (time.monotonic() - tick)
                if delay > 0:
                    time.sleep(delay)
        finally:
            # Remove drive before summary printing, UI changes, or another stage.
            check_stop(self.motors)
        row = (name, sum_ma / max(1, samples), self.stage_peak,
               self.stage_min, sum_w / max(1, samples))
        self.summaries.append(row)
        print("# STAGE {}, avg {:.1f}mA, peak {:.1f}mA, min {:.3f}V, avg {:.3f}W".format(*row))
        if n == 1:
            for i in range(3):
                if cmd[i] == 1.0:
                    self.full_peaks[i] = max(self.full_peaks[i], self.stage_peak)

    def pump_startup(self, ramp=False, full_seconds=PUMP_RAMP_FULL_S):
        """One start, optionally ramped; never relax existing safety limits.

        Buffer readings in RAM so TFT/serial work cannot delay active sampling.
        Time zero is just BEFORE the I2C command to turn M2 on. The INA219
        bus and shunt conversions are not simultaneous; this is not a scope.
        """
        cmd = (0.0, 1.0, 0.0)
        self.stage_name = "Pump ramp" if ramp else "Pump startup"
        self.cmd = OFF
        check_stop(self.motors)
        _, baseline, _ = self.read()
        self.check(baseline, OFF)
        self.screen.show(("PUMP RAMP | READY" if ramp else "PUMP STARTUP | READY",
                          "M2 only; 65% to 100%" if ramp else "M2 only; 100% throttle",
                          "Fast capture; screen paused",
                          "Idle bus:{:.3f}V".format(baseline[0]),
                          "Idle I:{:.1f}mA".format(baseline[2]),
                          "Limits unchanged", "Keep power cut-off ready"), 0xFFCC44)
        # Preallocate trace slots before energizing the pump.
        trace = [None] * PUMP_TRACE_MAX
        used = 0
        active_samples = 0
        last_logged = -1.0
        last_record = None
        high_start = None
        high_end = None
        sum_ma = 0.0
        sum_w = 0.0
        over_since = None
        max_gap = 0.0
        last_active_t = 0.0
        stop_requested = None
        stopped_at = None
        fault_reading = None
        fault_time = None
        outcome = "INCOMPLETE"
        error = None
        self.stage_peak = 0.0
        self.stage_min = 99.0
        # Recheck idle immediately before the command, after display setup.
        _, baseline, _ = self.read()
        self.check(baseline, OFF)
        start = time.monotonic()
        self.last_t = start
        try:
            step = 0
            duty = PUMP_RAMP_STEPS[step] if ramp else 1.0
            self.cmd = (0.0, duty, 0.0)
            self.motors[1].throttle = duty
            step_at = time.monotonic()
            full_at = None if ramp else step_at
            while True:
                now, reading, gap = self.read()
                elapsed = now - start
                max_gap = max(max_gap, gap)
                # For extended runs retain dense startup data, then log at 10 Hz.
                # Every reading still goes through the unchanged safety checks.
                last_record = (elapsed, "ON", reading, duty)
                if (not ramp or full_seconds <= PUMP_RAMP_FULL_S
                        or elapsed <= 0.5
                        or elapsed - last_logged >= PUMP_LONG_TRACE_INTERVAL_S):
                    trace[used] = last_record
                    used += 1
                    last_logged = elapsed
                if high_start is None and reading[2] >= SUSTAINED_MA[1]:
                    high_start = elapsed
                elif high_start is not None and high_end is None and reading[2] < SUSTAINED_MA[1]:
                    high_end = elapsed
                active_samples += 1
                sum_ma += reading[2]
                sum_w += reading[3]
                last_active_t = elapsed
                fault_reading = reading
                fault_time = elapsed
                self.check(reading, cmd)
                if gap > (PUMP_RAMP_MAX_GAP_S if ramp else MAX_SAMPLE_GAP_S):
                    raise Trip("Monitoring gap {:.3f}s".format(gap))
                if reading[2] >= sustained_limit(cmd):
                    if over_since is None:
                        over_since = now
                    elif now - over_since >= SUSTAINED_S:
                        raise Trip("Sustained current {:.0f}mA".format(reading[2]))
                else:
                    over_since = None
                fault_reading = None
                fault_time = None
                if ramp:
                    if full_at is None:
                        if elapsed >= PUMP_RAMP_MAX_S:
                            raise Trip("Ramp deadline exceeded")
                        if now - step_at >= PUMP_RAMP_STEP_S:
                            step += 1
                            duty = PUMP_RAMP_STEPS[step]
                            self.cmd = (0.0, duty, 0.0)
                            self.motors[1].throttle = duty
                            step_at = time.monotonic()
                            if step_at - start >= PUMP_RAMP_MAX_S:
                                raise Trip("Ramp deadline exceeded")
                            if duty == 1.0:
                                full_at = step_at
                    elif now - full_at >= full_seconds:
                        outcome = "WINDOW COMPLETE"
                        break
                elif elapsed >= PUMP_DIAG_S:
                    outcome = "WINDOW COMPLETE"
                    break
                # Reserve space for recovery samples; never run unlogged.
                if used >= PUMP_TRACE_MAX - 64:
                    raise Trip("Pump trace buffer full")
                # No artificial delay, print, or display refresh here.
        except BaseException as exc:
            error = exc
            raise
        finally:
            # STOP FIRST; no serial output or screen updates before stop.
            stop_requested = time.monotonic() - start
            failed = stop_all(self.motors)
            stopped_at = time.monotonic() - start
            self.cmd = OFF
            # Preserve the final active sample, including a trip between log points.
            if last_record is not None and last_record[0] != last_logged:
                trace[used] = last_record
                used += 1
            if error is not None:
                outcome = "{}: {}".format(type(error).__name__, error)
            self.pump_diag = (fault_reading, fault_time, active_samples,
                              baseline, stop_requested)
            # Observe recovery only after all stop writes succeeded. No retries
            # or restart. Keep any original trip reason; log recovery faults.
            recovery_note = ""
            if not failed:
                try:
                    until = time.monotonic() + PUMP_POST_S
                    while used < PUMP_TRACE_MAX:
                        reading = read_power(self.ina)
                        now = time.monotonic()
                        trace[used] = (now - start, "OFF", reading, 0.0)
                        used += 1
                        # During coast do not apply the 100 mA idle threshold.
                        if (reading[0] < MIN_BUS_V or reading[1] > MAX_SUPPLY_V
                                or abs(reading[2]) >= TOTAL_HARD_MA):
                            recovery_note = "Unsafe recovery sample (outputs already commanded off)"
                        if now >= until:
                            break
                        time.sleep(0.01)
                except Exception as exc:
                    recovery_note = "Recovery read failed: {}".format(exc)
            else:
                print("# CUT MOTOR POWER NOW: stop write failed M{}".format(failed))
            print("# PUMP {} TRACE: {}".format("RAMP" if ramp else "STARTUP", outcome))
            if ramp:
                print("# Requested full-speed duration {:.1f}s".format(full_seconds))
                if full_seconds > PUMP_RAMP_FULL_S:
                    print("# Dense first 0.5s; then 10Hz trace plus final sample. Safety and summary use all active readings.")
            print("# Baseline bus {:.3f}V, input {:.3f}V, current {:.1f}mA".format(*baseline[:3]))
            print("# pump_t_ms,phase,bus_v,input_v,shunt_mv,current_ma,supply_w,input_drop_v,throttle_pct")
            for i in range(used):
                elapsed, phase, r, duty = trace[i]
                print("{:.2f},{},{:.3f},{:.3f},{:.2f},{:.1f},{:.3f},{:.3f},{:.0f}".format(
                    elapsed * 1000, phase, r[0], r[1], (r[1] - r[0]) * 1000,
                    r[2], r[3], baseline[1] - r[1], duty * 100))
            print("# Active samples {}; max read gap {:.2f}ms; last active sample {:.2f}ms".format(
                active_samples, max_gap * 1000, last_active_t * 1000))
            print("# Stop requested {:.2f}ms; stop writes returned {:.2f}ms".format(
                stop_requested * 1000, stopped_at * 1000))
            if fault_reading is not None:
                print("# Trip sample {:.2f}ms: bus {:.3f}V, input {:.3f}V, current {:.1f}mA".format(
                    fault_time * 1000, *fault_reading[:3]))
            # High-current episode tracked from every active reading.
            if high_start is not None:
                if high_end is not None:
                    print("# First >= {}mA episode: sampled {:.2f}ms to {:.2f}ms (approx {:.2f}ms)".format(
                        SUSTAINED_MA[1], high_start * 1000, high_end * 1000,
                        (high_end - high_start) * 1000))
                else:
                    print("# Current >= {}mA first seen {:.2f}ms; no subsequent ON sample below threshold".format(
                        SUSTAINED_MA[1], high_start * 1000))
            else:
                print("# No ON sample reached {}mA".format(SUSTAINED_MA[1]))
            if active_samples:
                row = (self.stage_name, sum_ma / active_samples, self.stage_peak,
                       self.stage_min, sum_w / active_samples)
                self.summaries.append(row)
            if outcome != "WINDOW COMPLETE":
                print("# Start interrupted: natural surge duration and steady current unknown.")
            if recovery_note:
                print("# " + recovery_note)
            if failed:
                raise Trip("STOP WRITE FAILED M{}; CUT MOTOR POWER".format(failed))
            if recovery_note and outcome == "WINDOW COMPLETE":
                raise Trip(recovery_note)

    def rest(self):
        # Coast current can briefly be negative or above idle after switching off.
        # Check absolute safety during settling, then check idle continuously.
        check_stop(self.motors)
        until = time.monotonic() + 0.3
        while time.monotonic() < until:
            bus, supply, ma, _ = read_power(self.ina)
            if bus < MIN_BUS_V or supply > MAX_SUPPLY_V or abs(ma) >= TOTAL_HARD_MA:
                raise Trip("Unsafe voltage/current while stopping")
            time.sleep(SAMPLE_S)
        self.stage("Cooldown", OFF, REST_S)

    def overlap(self):
        if not all(x > 0 for x in self.full_peaks):
            raise Trip("Missing individual motor peak data")
        for name, cmd in (("M1+M2", (1, 1, 0)), ("M1+M3", (1, 0, 1)),
                          ("M2+M3", (0, 1, 1)), ("All three", (1, 1, 1))):
            estimate = COMBINED_MARGIN * sum(self.full_peaks[i] for i in range(3) if cmd[i])
            if estimate >= COMBINED_ESTIMATE_MAX_MA:
                print("# SKIP {}: estimated {:.0f}mA exceeds overlap budget".format(name, estimate))
                continue
            self.stage(name, cmd, 2.0)
            self.rest()


def run(mode="bench", combined=False, full_seconds=3.0):
    """Run only on explicit call. Ctrl+C aborts; never auto-restarts."""
    if mode not in ("bench", "mixer_loaded", "auger_loaded", "pump_water", "pump_startup", "pump_ramp"):
        raise ValueError("Unknown test mode")
    if combined and mode != "bench":
        raise ValueError("Combined tests are unloaded bench mode only")
    if full_seconds not in (3.0, 10.0, 20.0):
        raise ValueError("full_seconds must be 3, 10, or 20")
    if mode != "pump_ramp" and full_seconds != 3.0:
        raise ValueError("full_seconds is only for pump_ramp")
    motors = []
    encoder = None
    screen = None
    bench = None
    result = "ABORTED"
    reason = "Initialization incomplete"
    failed = []
    try:
        i2c = board.STEMMA_I2C()
        kit = MotorKit(i2c=i2c, address=0x60)
        # Instantiate and stop one at a time so cleanup can reach created outputs.
        for i in range(1, 5):
            motor = getattr(kit, "motor" + str(i))
            motors.append(motor)
            motor.throttle = None
        ina = INA219(i2c, addr=0x40)
        ina.set_calibration_32V_2A()
        encoder = rotaryio.IncrementalEncoder(board.A0, board.A1, divisor=1)
        encoder.position = 0
        screen = Screen()
        bench = Bench(motors, ina, encoder, screen)
        print("# Mandy Prime stress test: {} combined={}".format(mode, combined))
        print("# Shunt {:.3f} ohm, provisional encoder CPR {}".format(SHUNT_OHMS, COUNTS_PER_REV))
        print("elapsed_s,stage,m1_pct,m2_pct,m3_pct,bus_v,supply_v,current_ma,supply_w,peak_ma,min_bus_v,energy_wh,encoder_count,auger_rpm,status")
        bench.stage("Preflight", OFF, 2.0)
        if mode in ("pump_startup", "pump_ramp"):
            bench.pump_startup(ramp=(mode == "pump_ramp"), full_seconds=full_seconds)
            stages = ()
        elif mode == "bench":
            stages = (("Auger 50", (0.5, 0, 0), 3.0),
                      ("Auger 100", (1, 0, 0), 5.0),
                      ("Pump 100", (0, 1, 0), 5.0),
                      ("Mixer 100", (0, 0, 1), 5.0),
                      ("Cycle 2 auger", (1, 0, 0), 3.0),
                      ("Cycle 2 pump", (0, 1, 0), 3.0),
                      ("Cycle 2 mixer", (0, 0, 1), 3.0))
        elif mode == "mixer_loaded":
            stages = (("Loaded mixer", (0, 0, 1), 5.0),
                      ("Loaded mixer 2", (0, 0, 1), 10.0))
        elif mode == "auger_loaded":
            stages = (("Loaded auger", (1, 0, 0), 3.0),
                      ("Loaded auger 2", (1, 0, 0), 5.0))
        else:
            stages = (("Water pump", (0, 1, 0), 5.0),
                      ("Water pump 2", (0, 1, 0), 5.0))
        for name, cmd, seconds in stages:
            bench.stage(name, cmd, seconds)
            bench.rest()
        if combined:
            bench.overlap()
        result = "COMPLETE"
        reason = "No software trips"
    except KeyboardInterrupt:
        reason = "User stopped (Ctrl+C)"
    except Exception as exc:
        reason = "{}: {}".format(type(exc).__name__, exc)
    finally:
        failed = stop_all(motors)
        if failed:
            result = "STOP FAILED"
            reason = "CUT MOTOR POWER NOW M{}".format(failed)
        if encoder is not None:
            try:
                encoder.deinit()
            except Exception:
                pass
        print("# {}: {}".format(result, reason))
        if bench is not None:
            print("# SUMMARY stage,avg_ma,peak_ma,min_bus_v,avg_supply_w")
            for row in bench.summaries:
                print("# {},{:.1f},{:.1f},{:.3f},{:.3f}".format(*row))
            print("# Overall sampled peak {:.1f}mA; min bus {:.3f}V; approx {:.5f}Wh".format(
                bench.peak, bench.min_v, bench.energy_wh))
        if screen is not None:
            try:
                lines = ["MANDY PRIME | " + result, reason[:38], reason[38:76] or " ",
                         "Outputs commanded OFF" if not failed else "CUT MOTOR POWER NOW"]
                if bench is not None:
                    lines += ["Peak: {:.0f}mA".format(bench.peak),
                              "Min bus: {:.2f}V".format(bench.min_v),
                              "Energy: {:.2f}mWh".format(bench.energy_wh * 1000)]
                if bench is not None and bench.pump_diag is not None:
                    fault, fault_t, samples, baseline, stop_t = bench.pump_diag
                    lines = [("PUMP RAMP | " if mode == "pump_ramp" else "PUMP STARTUP | ") + result, reason[:38],
                             "Outputs commanded OFF" if not failed else "CUT MOTOR POWER NOW",
                             "Peak:{:.0f}mA Min:{:.2f}V".format(bench.peak, bench.min_v),
                             "Trip:{:.2f}V In:{:.2f}V".format(fault[0], fault[1]) if fault else "Idle input:{:.2f}V".format(baseline[1]),
                             "Stop:{:.0f}ms N:{}".format(stop_t * 1000, samples),
                             "E:{:.2f}mWh See serial".format(bench.energy_wh * 1000)]
                screen.show(lines, 0x44DD88 if result == "COMPLETE" else 0xFF5555)
            except Exception:
                print("# TFT final update failed")
    return result == "COMPLETE"
