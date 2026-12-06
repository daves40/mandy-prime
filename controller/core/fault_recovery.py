"""Manual acknowledgment of selected, stopped dispensing process faults.
Never restart a motor or clear a hardware/encoder/electrical fault here.
"""
import math
import time
import config
from controllers.mass_feedback import read_mass
from core.safety_interlocks import stop_unknown

RECOVERABLE = (
    'Pump: No water dispensed; check priming, reservoir and tubing',
    'Pump: Load cell did not stabilize',
    'Auger: Load cell did not stabilize',
    'Auger: Auger turns but no flour dispensed',
    'Auger: No flour dispensed; inspect hopper and auger',
    'Pump: Load cell invalid or stale',
    'Auger: Load cell invalid or stale',
)


def recovery_blocked(state):
    return (state.mode != "MONITORING" or state.motor_running or state.feeding_active
            or state.overflow_warning or state.dispense_preparing
            or state.scale_capture is not None or stop_unknown(state))


def acknowledge(state, hardware, now=None):
    fault = state.fault
    if fault is None:
        print('# R: no fault to acknowledge')
        return False
    if fault not in RECOVERABLE:
        print('# R: fault remains latched; inspect hardware before restart:', fault)
        return False
    if recovery_blocked(state):
        print('# R: rejected; motor reserved, stop failed, or overflow warning')
        return False
    # R is accepted only after the serial handler confirms every job is idle.
    # Check fresh mass and issue an all-off write before clearing the latch.
    try:
        read_mass(state, time.monotonic() if now is None else now)
    except Exception as error:
        print('# R: scale must be valid and fresh:', error)
        return False
    try:
        hardware.stop_motors()
    except Exception as error:
        state.motor_running = True
        state.fault = 'Recovery stop failed: {}'.format(error)
        print('# CUT MOTOR POWER NOW:', state.fault)
        return False
    try:
        ina = hardware.ina
        bus = ina.bus_voltage
        shunt = ina.shunt_voltage
        current = shunt / config.MOTOR_SHUNT_OHMS * 1000.0
        supply = bus + shunt
        if (ina.overflow or not all(math.isfinite(x) for x in (bus, current, supply))
                or bus < config.MOTOR_MIN_BUS_V or supply > config.MOTOR_MAX_SUPPLY_V
                or abs(current) >= config.MOTOR_IDLE_MAX_MA):
            raise RuntimeError('Unsafe idle supply readings')
    except Exception as error:
        print('# R: power check failed; fault remains latched:', error)
        return False
    # Retain error strings and actual mass telemetry for diagnosis. Never mark
    # an incomplete dispense successful; leave fermentation/cycle state alone.
    if fault.startswith('Pump:'):
        state.pump_status = 'STOPPED'
        state.pump_mass_confirmed = False
    elif fault.startswith('Auger:'):
        state.auger_status = 'STOPPED'
        state.auger_mass_confirmed = False
    state.fault = None
    print('# R: acknowledged:', fault)
    print('# Motors OFF. Reconcile partial additions before starting another job.')
    return True
