"""Shared calibrated mass input and stable software tare for dispensers."""
import math
import config


def read_mass(state, now):
    value = state.mass_g
    stamp = state.last_mass_update
    if (not state.load_cell_valid or value is None or stamp is None
            or not math.isfinite(value) or not math.isfinite(stamp)
            or not 0 <= now - stamp <= config.MASS_MAX_AGE_S):
        raise RuntimeError("Load cell invalid or stale")
    return value, stamp


class StableMass:
    """Only count distinct fresh readings acquired after the settling period."""
    def __init__(self):
        self.reset(0.0)

    def reset(self, after):
        self.after = after
        self.last = None
        self.values = []

    def update(self, state, now):
        value, stamp = read_mass(state, now)
        if stamp <= self.after or (self.last is not None and stamp <= self.last):
            return None
        if self.last is not None and stamp - self.last > config.MASS_MAX_AGE_S:
            self.values = []
        self.last = stamp
        self.values.append(value)
        if len(self.values) > config.MASS_STABLE_SAMPLES:
            self.values.pop(0)
        if (len(self.values) == config.MASS_STABLE_SAMPLES
                and max(self.values) - min(self.values) <= config.MASS_STABLE_SPAN_G):
            return sum(self.values) / len(self.values)
        return None
