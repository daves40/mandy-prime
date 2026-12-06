"""Mandy Prime telemetry v1: bounded, fragmented JSON snapshots. No control messages."""
import json
import math
import struct

MAGIC = b'MP01'
HEADER = '>4sIIBB'
HEADER_SIZE = struct.calcsize(HEADER)
CHUNK = 220
MAX_PARTS = 32
PART_TIMEOUT_S = 2.5
STALE_S = 8.0
# Bounded history of previously published boot sessions.
RETIRED_SESSIONS = 8

# Explicit schema from current SystemState. No arbitrary object serialization.
STATE_FIELDS = (
    'height_mm',
    'distance_mm',
    'tof_valid',
    'tof_sampling',
    'tof_sample_count',
    'tof_samples_taken',
    'last_tof_update',
    'next_tof_update',
    'humidity_pct',
    'temperature_c',
    'hygrometer_valid',
    'last_humidity_update',
    'hygrometer_status',
    'hygrometer_error',
    'mass_g',
    'load_cell_raw',
    'load_cell_status',
    'load_cell_error',
    'load_cell_valid',
    'last_mass_update',
    'initial_height_mm',
    'peak_height_mm',
    'rise_mm',
    'rise_pct',
    'fermentation_phase',
    'predicted_peak_time',
    'growth_rate_mm_hr',
    'predicted_height_mm',
    'regression_height_mm',
    'regression_rmse_mm',
    'growth_sample_count',
    'growth_window_s',
    'cycle_id',
    'cycle_status',
    'cycle_elapsed_s',
    'cycle_profile_bins',
    'cycle_profile_truncated',
    'last_feed_time',
    'initial_mass_g',
    'water_added_g',
    'flour_added_g',
    'feeding_status',
    'feeding_error',
    'feeding_active',
    'feed_water_target_g',
    'feed_flour_target_g',
    'motor_running',
    'mixer_status',
    'mixer_throttle',
    'mixer_elapsed_s',
    'mixer_remaining_s',
    'mixer_current_ma',
    'mixer_bus_v',
    'mixer_peak_ma',
    'mixer_retry_count',
    'mixer_retry_wait_s',
    'mixer_error',
    'auger_status',
    'auger_target_g',
    'auger_baseline_g',
    'auger_added_g',
    'auger_remaining_g',
    'auger_throttle',
    'auger_encoder_count',
    'auger_rotations',
    'auger_current_ma',
    'auger_bus_v',
    'auger_peak_ma',
    'auger_retry_count',
    'auger_retry_wait_s',
    'auger_error',
    'auger_mass_confirmed',
    'pump_status',
    'pump_target_g',
    'pump_cutoff_g',
    'pump_mass_at_stop_g',
    'pump_residual_g',
    'pump_error_g',
    'pump_on_s',
    'pump_baseline_g',
    'pump_added_g',
    'pump_remaining_g',
    'pump_mass_confirmed',
    'pump_throttle',
    'pump_current_ma',
    'pump_bus_v',
    'pump_peak_ma',
    'pump_retry_count',
    'pump_retry_wait_s',
    'pump_error',
    'overflow_warning',
    'feeding_allowed',
    'mode',
    'fault',
)
EXTRA_FIELDS = ('uptime_s', 'tof_age_s', 'env_age_s', 'mass_age_s', 'next_tof_in_s',
                'timed_status', 'timed_error', 'timed_peak_ma', 'timed_min_bus_v',
                'pump_enabled', 'auger_enabled', 'mixer_enabled', 'feed_enabled',
                'timed_enabled', 'cal_factor')
ALL_FIELDS = STATE_FIELDS + EXTRA_FIELDS


def scalar(value):
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return round(value, 3) if isinstance(value, float) and math.isfinite(value) else (value if isinstance(value, int) else None)
    if isinstance(value, str):
        # Bound even an unusually long exception; retain complete status via serial on main.
        return value[:160]
    return None


def age(now, stamp):
    if stamp is None or not math.isfinite(stamp) or stamp > now:
        return None
    return now - stamp


def snapshot(state, now, start, config, scale=None, timed=None):
    data = {key: scalar(getattr(state, key, None)) for key in STATE_FIELDS}
    data.update({
        'uptime_s': scalar(now-start),
        'tof_age_s': scalar(age(now, state.last_tof_update)),
        'env_age_s': scalar(age(now, state.last_humidity_update)),
        'mass_age_s': scalar(age(now, state.last_mass_update)),
        'next_tof_in_s': scalar(max(0, state.next_tof_update-now)) if state.next_tof_update is not None else None,
        'timed_status': scalar(getattr(timed, 'status', 'DISABLED')),
        'timed_error': scalar(getattr(timed, 'error', None)),
        'timed_peak_ma': scalar(getattr(timed, 'peak', None)) if timed is not None and timed.min_bus < 99 else None,
        'timed_min_bus_v': scalar(timed.min_bus) if timed is not None and timed.min_bus < 99 else None,
        'pump_enabled': bool(config.PUMP_ENABLED), 'auger_enabled': bool(config.AUGER_ENABLED),
        'mixer_enabled': bool(config.MIXER_ENABLED), 'feed_enabled': bool(config.FEEDING_ENABLED),
        'timed_enabled': bool(config.TIMED_FEED_TEST_ENABLED),
        'cal_factor': scalar(getattr(scale, 'factor', None)),
    })
    # A previous valid numeric reading must not look current after acquisition stops.
    if not data['load_cell_valid'] or data['mass_g'] is None or data['mass_age_s'] is None or data['mass_age_s'] > config.MASS_MAX_AGE_S:
        data['mass_g'] = None
        data['load_cell_valid'] = False
    if not data['hygrometer_valid'] or data['temperature_c'] is None or data['humidity_pct'] is None or data['env_age_s'] is None or data['env_age_s'] > config.HYGROMETER_MAX_AGE_S:
        data['temperature_c'] = data['humidity_pct'] = None
        data['hygrometer_valid'] = False
    if not data['tof_valid']:
        data['height_mm'] = data['distance_mm'] = None
    return data


def frames(data, session, seq):
    # Compact positional schema makes the full snapshot fit in a handful of packets.
    payload = json.dumps([data.get(key) for key in ALL_FIELDS]).encode('utf-8')
    count = (len(payload) + CHUNK - 1) // CHUNK
    if not 1 <= count <= MAX_PARTS:
        raise ValueError('snapshot too large')
    return [struct.pack(HEADER, MAGIC, session, seq, i, count) + payload[i*CHUNK:(i+1)*CHUNK]
            for i in range(count)]


class Receiver:
    """Publish only complete snapshots; loss/duplicates never mix generations."""
    def __init__(self, source_mac=None):
        self.source = source_mac  # optional explicit MAC; otherwise lock first complete sender
        self.key = None
        self.parts = None
        self.started = 0.0
        self.last_key = None
        self.retired = []
        self.data = None
        self.last_rx = None
        self.rssi = None
        self.assembly_age = 0.0

    def accept(self, mac, message, now, rssi=None):
        # Invalid headers must not destroy an unrelated in-progress snapshot.
        try:
            mac = bytes(mac)
            if len(mac) != 6 or (self.source is not None and mac != self.source):
                return False
            if not HEADER_SIZE < len(message) <= HEADER_SIZE + CHUNK:
                return False
            magic, session, seq, index, total = struct.unpack(HEADER, message[:HEADER_SIZE])
            if magic != MAGIC or not 1 <= total <= MAX_PARTS or index >= total:
                return False
            part = bytes(message[HEADER_SIZE:])
            if index < total-1 and len(part) != CHUNK:
                return False
        except (ValueError, TypeError, OverflowError, RuntimeError):
            return False
        key = (mac, session, seq)
        if key[:2] in self.retired:
            return False
        if self.last_key is not None and key[:2] == self.last_key[:2] and seq <= self.last_key[2]:
            return False
        if self.key != key:
            if self.key is not None and key[:2] == self.key[:2] and seq < self.key[2]:
                return False
            self.key, self.started = key, now
            self.parts = [None] * total
        elif self.parts is None or not 0 <= now-self.started < PART_TIMEOUT_S:
            # Never restart assembly of an expired or contradictory generation.
            self.parts = None
            return False
        if len(self.parts) != total or (self.parts[index] is not None and self.parts[index] != part):
            self.parts = None
            return False
        self.parts[index] = part
        if any(p is None for p in self.parts):
            return False
        try:
            values = json.loads(b''.join(self.parts).decode('utf-8'))
            if not isinstance(values, list) or len(values) != len(ALL_FIELDS):
                raise ValueError('schema mismatch')
            for v in values:
                if v is not None and not isinstance(v, (str, bool, int, float)):
                    raise ValueError('invalid metric')
                if isinstance(v, float) and not math.isfinite(v):
                    raise ValueError('invalid number')
            data = dict(zip(ALL_FIELDS, values))
        except (ValueError, TypeError, OverflowError, RuntimeError):
            self.parts = None
            return False
        if self.last_key is not None and self.last_key[:2] != key[:2]:
            self.retired.append(self.last_key[:2])
            if len(self.retired) > RETIRED_SESSIONS:
                self.retired.pop(0)
        self.data = data
        self.source = mac
        self.last_key = key
        self.last_rx, self.rssi = now, rssi
        self.assembly_age = now - self.started
        self.key = self.parts = None
        return True

    def fresh(self, now):
        return self.last_rx is not None and 0 <= now-self.last_rx <= STALE_S

    def current(self, now, config):
        """Optional receiver view: never present stale live mass or environment.

        Ages include assembly time (first fragment to publication) and time
        since publication. Radio transit before first receipt is not measurable.
        Raw self.data remains the last complete wire snapshot for compatibility.
        """
        if not self.fresh(now):
            return None
        data = self.data.copy()
        elapsed = now - self.last_rx + self.assembly_age
        for field in ('tof_age_s', 'env_age_s', 'mass_age_s'):
            value = data[field]
            data[field] = value + elapsed if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None
        if not data['load_cell_valid'] or data['mass_age_s'] is None or data['mass_age_s'] > config.MASS_MAX_AGE_S:
            data['mass_g'] = None
            data['load_cell_valid'] = False
        if not data['hygrometer_valid'] or data['env_age_s'] is None or data['env_age_s'] > config.HYGROMETER_MAX_AGE_S:
            data['temperature_c'] = data['humidity_pct'] = None
            data['hygrometer_valid'] = False
        return data
