"""Water-first feeding coordinator. Main owns the exclusive motor scheduler.

Main calls this instead of updating the three motor controllers separately
during a feed; weighing stays active while other tasks are suspended.
"""
import math
import config
from controllers.mass_feedback import read_mass
import time


class FeedingService:
    def __init__(self, state, pump, auger, mixer):
        self.state = state
        self.pump, self.auger, self.mixer = pump, auger, mixer
        self.active = None
        self.ratio = None
        self.stage_display = None

    @property
    def is_busy(self):
        return self.state.feeding_active

    def start(self, target_g=None):
        s = self.state
        if not (config.FEEDING_ENABLED and config.PUMP_ENABLED
                and config.AUGER_ENABLED and config.MIXER_ENABLED):
            return False
        if (self.is_busy or s.motor_running or s.fault is not None
                or s.tof_sampling or s.overflow_warning
                or any(c.is_busy for c in (self.pump, self.auger, self.mixer))):
            return False
        target = config.FEED_WATER_TARGET_G if target_g is None else target_g
        ratio = config.FEED_FLOUR_PER_WATER
        deviation = config.PUMP_MAX_DEVIATION_G
        if not (all(math.isfinite(x) for x in (target, ratio, deviation))
                and 0 < deviation < target <= config.PUMP_MAX_TARGET_G
                and 0 <= config.PUMP_CUTOFF_COMPENSATION_G < target
                and ratio > 0
                and (target - deviation) * ratio > config.AUGER_TOLERANCE_G
                and (target + deviation) * ratio <= config.AUGER_MAX_TARGET_G):
            raise ValueError("Invalid feed target or flour ratio")
        try:
            read_mass(s, time.monotonic())
        except Exception:
            return False
        self.ratio = ratio
        s.feeding_active = True
        s.feeding_status = "WATER"
        s.feeding_error = None
        s.feed_water_target_g = target
        s.feed_flour_target_g = None
        s.initial_mass_g = None
        s.water_added_g = 0.0
        s.flour_added_g = 0.0
        self.active = self.pump
        try:
            if self.stage_display is not None:
                self.stage_display(s, "WATER")
            if not self.pump.start(target_g=target):
                self._fail("Pump start rejected")
        except Exception as error:
            self._fail(error)
        return self.is_busy

    def _fail(self, error):
        s = self.state
        if self.active is not None and self.active.is_busy:
            try:
                self.active.stop()
            except Exception as stop_error:
                s.motor_running = True
                s.fault = "Feed stop failed: {}".format(stop_error)
        if s.fault is None:
            s.fault = "Feeding: {}".format(error)
        s.feeding_error = s.fault
        s.feeding_status = "FAULT"
        s.feeding_active = False
        self.active = None
        print("# Feeding fault:", s.fault)

    def update(self, now):
        s = self.state
        if not self.is_busy:
            return
        try:
            if s.fault is not None or s.overflow_warning:
                self._fail(s.fault or "Overflow warning")
                return
            self.active.update(now)
            if s.fault is not None:
                self._fail(s.fault)
                return
            if self.active.is_busy:
                return
            if s.feeding_status == "WATER":
                water = s.water_added_g
                if (s.pump_status != "COMPLETE" or not s.pump_mass_confirmed
                        or not math.isfinite(water) or water <= 0
                        or abs(water - s.feed_water_target_g) > config.PUMP_MAX_DEVIATION_G):
                    raise RuntimeError("Water not successfully confirmed")
                s.initial_mass_g = s.pump_baseline_g
                flour = water * self.ratio
                if not config.AUGER_TOLERANCE_G < flour <= config.AUGER_MAX_TARGET_G:
                    raise RuntimeError("Calculated flour target out of range")
                # Check that the jar mass has not changed appreciably since
                # final water weighing; auger establishes its own stable tare.
                mass, _ = read_mass(s, time.monotonic())
                if abs(mass - (s.initial_mass_g + water)) > config.AUGER_MASS_LOSS_G:
                    raise RuntimeError("Jar mass changed before flour handoff")
                s.feed_flour_target_g = flour
                self.active = self.auger
                s.feeding_status = "FLOUR"
                if self.stage_display is not None:
                    self.stage_display(s, "FLOUR")
                if not self.auger.start(target_g=flour):
                    raise RuntimeError("Auger start rejected")
            elif s.feeding_status == "FLOUR":
                if (s.auger_status != "COMPLETE" or not s.auger_mass_confirmed
                        or not math.isfinite(s.flour_added_g)
                        or abs(s.flour_added_g - s.feed_flour_target_g) > config.AUGER_TOLERANCE_G):
                    raise RuntimeError("Flour not successfully confirmed")
                self.active = self.mixer
                s.feeding_status = "MIXING"
                if self.stage_display is not None:
                    self.stage_display(s, "MIXING")
                if not self.mixer.start():
                    raise RuntimeError("Mixer start rejected")
            elif s.feeding_status == "MIXING":
                if s.mixer_status != "COMPLETE":
                    raise RuntimeError("Mixing did not complete")
                self.active = None
                s.feeding_status = "COMPLETE"
                s.feeding_active = False
            else:
                raise RuntimeError("Invalid feeding state")
        except Exception as error:
            self._fail(error)

    def stop(self):
        if not self.is_busy:
            return False
        s = self.state
        try:
            if self.active.is_busy and not self.active.stop():
                self._fail("Motor stop failed")
                return False
        except Exception as error:
            self._fail(error)
            return False
        self.active = None
        s.feeding_active = False
        s.feeding_status = "STOPPED"
        s.feeding_error = "Partial feed; reweigh before another feed"
        # Do not silently restart a partially completed recipe.
        s.fault = s.fault or "Feeding cancelled; reconcile ingredients"
        return True
