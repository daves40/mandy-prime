"""Shared software interlocks; no I2C, motor writes, or new thresholds."""

_STAGE = {"pump": "WATER", "auger": "FLOUR", "mixer": "MIXING"}


def stop_unknown(state):
    return any(getattr(state, name) == "STOP FAILED" for name in
               ("pump_status", "auger_status", "mixer_status"))


def motion_block(state, owner=None, allow_preparation=False):
    """Reason to prevent motion, including in an already reserved job."""
    if state.fault is not None:
        return state.fault
    if stop_unknown(state):
        return "Motor stop not confirmed"
    if state.mode != "MONITORING":
        return "System not monitoring"
    if state.overflow_warning:
        return "Overflow warning"
    if state.tof_sampling:
        return "ToF sampling"
    if state.scale_capture is not None:
        return "Scale capture active"
    if state.dispense_preparing and not allow_preparation:
        return "Dispense preparation active"
    if state.feeding_active and owner != "feed":
        if owner not in _STAGE or state.feeding_status != _STAGE[owner]:
            return "Full feed owns the motor supply"
    return None


def start_block(state, owner=None):
    if state.motor_running:
        return "Motor supply reserved"
    if owner in ("feed", "runtime") and state.feeding_active:
        return "Full feed active"
    return motion_block(state, owner)
