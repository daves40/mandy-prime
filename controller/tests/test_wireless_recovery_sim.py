"""Regression tests for radio isolation, recovery and packet freshness."""
import contextlib
import io
import json
import struct
import sys
import types
import unittest
from unittest.mock import patch

import config
from core import wireless_settings as settings
from core.system_state import SystemState
from core.telemetry_protocol import (ALL_FIELDS, CHUNK, HEADER, HEADER_SIZE, MAGIC,
                                     PART_TIMEOUT_S, RETIRED_SESSIONS, STALE_S,
                                     Receiver, frames, snapshot)
from core.wireless_telemetry import TelemetrySender
from tests.test_wireless_sim import MAC, OTHER, FakeRadio, data


def publish(rx, session, seq, at=0, payload=None, mac=MAC):
    result = False
    for p in frames(data() if payload is None else payload, session, seq):
        result = rx.accept(mac, p, at)
    return result


class ReceiverRecovery(unittest.TestCase):
    def test_retired_boot_cannot_overwrite_new_boot(self):
        rx = Receiver()
        self.assertTrue(publish(rx, 1, 9, 0))
        self.assertTrue(publish(rx, 2, 1, 1))
        self.assertFalse(publish(rx, 1, 10, 2))
        self.assertEqual(rx.last_key, (MAC, 2, 1))
        self.assertEqual(rx.last_rx, 1)

    def test_retired_history_is_bounded(self):
        rx = Receiver()
        for session in range(RETIRED_SESSIONS + 5):
            self.assertTrue(publish(rx, session, 1, session))
        self.assertEqual(len(rx.retired), RETIRED_SESSIONS)
        self.assertFalse(publish(rx, RETIRED_SESSIONS + 3, 99, 99))

    def test_late_retransmission_cannot_restart_expired_generation(self):
        rx = Receiver()
        pp = frames(data(), 1, 1)
        rx.accept(MAC, pp[0], 0)
        for p in pp:
            self.assertFalse(rx.accept(MAC, p, PART_TIMEOUT_S + .1))
        self.assertIsNone(rx.data)
        self.assertTrue(publish(rx, 1, 2, 4))

    def test_conflicting_duplicate_rejects_generation(self):
        rx = Receiver()
        pp = frames(data(), 1, 1)
        rx.accept(MAC, pp[0], 0)
        conflicting = pp[0][:-1] + bytes([pp[0][-1] ^ 1])
        self.assertFalse(rx.accept(MAC, conflicting, .1))
        for p in pp:
            self.assertFalse(rx.accept(MAC, p, .2))
        self.assertIsNone(rx.data)
        self.assertTrue(publish(rx, 1, 2, 1))

    def test_identical_duplicate_is_harmless(self):
        rx = Receiver()
        pp = frames(data(), 1, 1)
        rx.accept(MAC, pp[0], 0)
        rx.accept(MAC, pp[0], .1)
        for p in pp[1:]:
            result = rx.accept(MAC, p, .2)
        self.assertTrue(result)
        self.assertEqual(rx.data, data())

    def test_malformed_input_does_not_erase_partial_snapshot(self):
        rx = Receiver(MAC)
        pp = frames(data(), 1, 1)
        rx.accept(MAC, pp[0], 0)
        self.assertFalse(rx.accept(None, pp[0], .1))
        self.assertFalse(rx.accept(OTHER, pp[0], .1))
        self.assertFalse(rx.accept(MAC, b'junk', .1))
        for p in pp[1:]:
            result = rx.accept(MAC, p, .2)
        self.assertTrue(result)

    def test_bad_payload_preserves_last_good_data(self):
        rx = Receiver()
        self.assertTrue(publish(rx, 1, 1, 0))
        bad = struct.pack(HEADER, MAGIC, 1, 2, 0, 1) + b'[123]'
        self.assertFalse(rx.accept(MAC, bad, 1))
        self.assertEqual(rx.data, data())
        self.assertEqual(rx.last_rx, 0)
        self.assertTrue(publish(rx, 1, 3, 2))

    def test_current_view_expires_mass_before_link(self):
        rx = Receiver()
        self.assertTrue(publish(rx, 1, 1, 10))
        self.assertEqual(rx.current(10, config)['mass_g'], 240.7)
        view = rx.current(10.6, config)
        self.assertIsNone(view['mass_g'])
        self.assertFalse(view['load_cell_valid'])
        self.assertEqual(view['temperature_c'], 24.7)
        self.assertEqual(rx.data['mass_g'], 240.7)
        self.assertIsNone(rx.current(10 + STALE_S + .01, config))

    def test_current_view_includes_assembly_delay(self):
        rx = Receiver()
        pp = frames(data(), 1, 1)
        rx.accept(MAC, pp[0], 1)
        for p in pp[1:]:
            rx.accept(MAC, p, 1.6)
        self.assertIsNone(rx.current(1.6, config)['mass_g'])
        self.assertTrue(rx.fresh(1.6))

    def test_invalid_numbers_cannot_look_valid(self):
        s = SystemState()
        s.mass_g, s.load_cell_valid, s.last_mass_update = float('nan'), True, 1
        s.temperature_c, s.humidity_pct = 20, float('inf')
        s.hygrometer_valid, s.last_humidity_update = True, 1
        d = snapshot(s, 1, 0, config)
        self.assertFalse(d['load_cell_valid'])
        self.assertFalse(d['hygrometer_valid'])
        self.assertIsNone(d['mass_g'])
        self.assertIsNone(d['temperature_c'])

    def test_future_sensor_timestamp_is_not_fresh(self):
        s = SystemState()
        s.mass_g, s.load_cell_valid, s.last_mass_update = 200, True, 2
        d = snapshot(s, 1, 0, config)
        self.assertIsNone(d['mass_g'])
        self.assertFalse(d['load_cell_valid'])

    def test_wire_format_remains_v1_positional(self):
        d = data()
        pp = frames(d, 123, 456)
        for i, packet in enumerate(pp):
            self.assertEqual(struct.unpack(HEADER, packet[:HEADER_SIZE]),
                             (b'MP01', 123, 456, i, len(pp)))
        self.assertEqual(json.loads(b''.join(p[HEADER_SIZE:] for p in pp)),
                         [d[key] for key in ALL_FIELDS])
        self.assertTrue(all(len(p) <= 250 for p in pp))


class SenderRecovery(unittest.TestCase):
    def setUp(self):
        self.sender = TelemetrySender()
        self.radio = FakeRadio()
        self.sender.radio = self.radio
        self.sender.session = 123
        self.s = SystemState()
        self.s.mode = 'MONITORING'

    def tick(self, now):
        with patch('core.wireless_telemetry.time.monotonic', return_value=now):
            with contextlib.redirect_stdout(io.StringIO()):
                self.sender.update(self.s, now, 0, config)

    def test_all_reserved_states_inhibit_radio(self):
        for field, value in [('tof_sampling', True), ('dispense_preparing', True),
                             ('scale_capture', 'READ'), ('mode', 'RESUMING'),
                             ('pump_status', 'STOP FAILED'), ('auger_status', 'STOP FAILED'),
                             ('mixer_status', 'STOP FAILED')]:
            with self.subTest(field=field):
                self.sender.next_snapshot = self.sender.next_packet = 0
                self.s = SystemState()
                self.s.mode = 'MONITORING'
                setattr(self.s, field, value)
                self.tick(0)
                self.assertEqual(self.radio.messages, [])

    def test_stalled_snapshot_is_replaced_not_completed(self):
        self.tick(0)
        self.assertTrue(self.sender.pending)
        self.tick(PART_TIMEOUT_S + .1)
        self.assertEqual(self.sender.seq, 2)
        self.assertEqual(struct.unpack(HEADER, self.radio.messages[-1][:HEADER_SIZE])[2:4], (2, 0))

    def test_standby_telemetry_remains_available(self):
        self.s.mode = 'STANDBY'
        self.tick(0)
        self.assertEqual(len(self.radio.messages), 1)

    def test_recovery_waits_for_idle_and_preserves_session(self):
        self.radio.fail = True
        for t in (0, 6, 12):
            self.tick(t)
        self.assertTrue(self.radio.closed)
        self.assertIsNone(self.sender.radio)
        self.assertEqual(self.sender.retry_at, 12 + settings.RECONNECT_INTERVAL_S)
        new = FakeRadio()
        new.peers = []
        ap = types.SimpleNamespace(start_ap=lambda *a, **k: None, stop_ap=lambda: None,
                                   mac_address=MAC)
        modules = {'wifi': types.SimpleNamespace(radio=ap),
                   'espnow': types.SimpleNamespace(ESPNow=lambda: new, Peer=lambda **k: k)}
        with patch.dict(sys.modules, modules):
            self.tick(40)
            self.assertIsNone(self.sender.radio)
            self.s.motor_running = True
            self.tick(43)
            self.assertIsNone(self.sender.radio)
            self.s.motor_running = False
            self.tick(44)
            self.assertIs(self.sender.radio, new)
            self.assertEqual(new.messages, [])
            self.tick(45)
        self.assertEqual(self.sender.session, 123)
        self.assertEqual(self.sender.seq, 4)
        self.assertEqual(len(new.messages), 1)
        self.assertIsNone(self.s.fault)

    def test_initialization_failure_schedules_recovery(self):
        self.sender = TelemetrySender()
        ap = types.SimpleNamespace(start_ap=lambda *a, **k: None, stop_ap=lambda: None,
                                   mac_address=MAC)
        def fail():
            raise RuntimeError('radio unavailable')
        modules = {'wifi': types.SimpleNamespace(radio=ap),
                   'espnow': types.SimpleNamespace(ESPNow=fail)}
        with patch.dict(sys.modules, modules), patch('core.wireless_telemetry.time.monotonic', return_value=10):
            with contextlib.redirect_stdout(io.StringIO()):
                self.sender.start()
        self.assertIsNone(self.sender.radio)
        self.assertEqual(self.sender.retry_at, 10 + settings.RECONNECT_INTERVAL_S)

    def test_explicit_close_cancels_recovery(self):
        self.sender.retry_at = 3
        self.sender.close()
        self.tick(100)
        self.assertIsNone(self.sender.radio)
        self.assertIsNone(self.sender.retry_at)

    def test_disabled_sender_never_transmits(self):
        with patch.object(settings, 'ENABLED', False):
            self.tick(0)
        self.assertEqual(self.radio.messages, [])


if __name__ == '__main__':
    unittest.main()
