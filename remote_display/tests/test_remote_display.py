import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config
from core import wireless_settings as settings
from core.telemetry_protocol import frames
from receiver import TelemetryReceiver, open_radio
from display import Dashboard, make_view, RED
from main import App

MAC = config.SOURCE_MAC
OTHER = b'\x01\x02\x03\x04\x05\x06'


def data(**changes):
    values = dict(mode='MONITORING', height_mm=24.6, tof_valid=True,
                  tof_age_s=20, temperature_c=21.4, humidity_pct=73.4,
                  hygrometer_valid=True, env_age_s=0, load_cell_valid=True,
                  mass_g=12.3, mass_age_s=0, cycle_status='ACTIVE', cycle_elapsed_s=120,
                  growth_rate_mm_hr=2.1, rise_pct=15, predicted_height_mm=25.7,
                  feeding_status='IDLE', motor_running=False, feeding_active=False,
                  overflow_warning=False, fault=None)
    values.update(changes)
    return values


class Clock:
    now = 0.0
    def __call__(self):
        return self.now


class Radio:
    def __init__(self):
        self.queue = []
        self.closed = False
        self.fail = False
    def read(self):
        if self.fail:
            raise OSError('radio failure')
        return self.queue.pop(0) if self.queue else None
    def deinit(self):
        self.closed = True
    def add(self, packets, mac=MAC):
        self.queue.extend(types.SimpleNamespace(mac=mac, msg=p, rssi=-55) for p in packets)


class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.radio = Radio()
        self.logs = []
        self.receiver = TelemetryReceiver(lambda: self.radio, self.clock,
                                          log=lambda *args: self.logs.append(args))
    def feed(self, seq=1, session=1, mac=MAC, **kwargs):
        self.radio.add(frames(data(**kwargs), session, seq), mac)
        self.receiver.update()
    def view(self):
        parser = self.receiver.parser
        age = None if parser.last_rx is None else self.clock() - parser.last_rx
        return make_view(self.receiver.current(self.clock()), parser.data, age,
                         parser.rssi, self.receiver.error, settings.CHANNEL)
    def test_waiting_without_controller(self):
        self.receiver.update()
        self.assertEqual(self.view()[0], 'WAITING FOR MAIN')
        self.assertEqual(self.receiver.snapshots, 0)
    def test_complete_snapshot_and_metrics(self):
        self.feed()
        self.assertEqual(self.receiver.snapshots, 1)
        self.assertEqual(self.view()[0], 'MANDY PRIME')
        self.assertIn('24.6', self.view()[2][0])
        self.assertIn('73.4', self.view()[2][1])
    def test_incomplete_snapshot_not_published(self):
        packets = frames(data(), 1, 1)
        self.radio.add(packets[:-1]); self.receiver.update()
        self.assertIsNone(self.receiver.current(0))
        self.clock.now = 0.1
        self.radio.add(packets[-1:]); self.receiver.update()
        self.assertEqual(self.receiver.snapshots, 1)
    def test_wrong_mac_ignored(self):
        self.feed(mac=OTHER)
        self.assertIsNone(self.receiver.current(0))
        self.feed()
        self.assertEqual(self.receiver.snapshots, 1)
    def test_malformed_packet_ignored(self):
        self.radio.add([b'garbage']); self.receiver.update()
        self.assertIsNone(self.receiver.current(0))
        self.feed()
        self.assertEqual(self.receiver.snapshots, 1)
    def test_expired_partial_not_live(self):
        packets = frames(data(), 1, 1)
        self.radio.add(packets[:-1]); self.receiver.update()
        self.clock.now = 3
        self.radio.add(packets[-1:]); self.receiver.update()
        self.assertIsNone(self.receiver.current(3))
    def test_stale_and_reconnect(self):
        self.feed()
        self.clock.now = 9
        self.assertEqual(self.view()[0], 'TELEMETRY STALE')
        self.assertNotIn('24.6', str(self.view()))
        self.feed(seq=2, height_mm=25.0)
        self.assertIn('25.0', self.view()[2][0])
    def test_freshness_independent_of_link(self):
        self.feed(env_age_s=7.5)
        self.clock.now = 1
        view = self.view()
        self.assertEqual(view[0], 'MANDY PRIME')
        self.assertIn('Temp: --', view[2][1])
        self.assertIn('Mass: --', view[2][4])
        self.assertIn('24.6', view[2][0])
    def test_invalid_metrics_not_displayed(self):
        self.feed(tof_valid=False, hygrometer_valid=False, load_cell_valid=False)
        view = self.view()
        self.assertIn('Height: --', view[2][0])
        self.assertIn('Temp: --', view[2][1])
        self.assertIn('Mass: --', view[2][4])
    def test_fault_priority(self):
        self.feed(mode='STANDBY', fault='High current', overflow_warning=True)
        self.assertEqual(self.view()[0], 'CHECK MAIN UNIT')
        self.assertEqual(self.view()[1], RED)
    def test_failed_stop_priority(self):
        self.feed(mode='STANDBY', fault='High current', mixer_status='STOP FAILED')
        self.assertEqual(self.view()[0], 'CUT MOTOR POWER')
    def test_timed_failed_stop(self):
        self.feed(timed_status='STOP FAILED')
        self.assertEqual(self.view()[0], 'CUT MOTOR POWER')
    def test_stale_fault_retained_but_not_live(self):
        self.feed(fault='High current')
        self.clock.now = 10
        view = self.view()
        self.assertEqual(view[0], 'CHECK MAIN UNIT')
        self.assertIn('NOT LIVE', view[2][0])
    def test_standby_and_overflow(self):
        self.feed(mode='STANDBY')
        self.assertEqual(self.view()[0], 'STANDBY')
        self.feed(seq=2, mode='STANDBY', overflow_warning=True)
        self.assertEqual(self.view()[0], 'OVERFLOW WARNING')
    def test_feed_status_and_completion(self):
        self.feed(feeding_active=True, feeding_status='WATER')
        self.assertEqual(self.view()[0], 'FEED: WATER')
        self.feed(seq=2, feeding_status='COMPLETE')
        self.assertIn('Last feed complete', self.view()[2][3])
    def test_reboot_ignores_old_session(self):
        self.feed(session=1)
        self.feed(session=2, height_mm=30)
        self.feed(session=1, seq=2, height_mm=99)
        self.assertIn('30.0', self.view()[2][0])
        self.assertEqual(self.receiver.snapshots, 2)
    def test_radio_init_retry(self):
        calls = []
        def factory():
            calls.append(1)
            if len(calls) == 1:
                raise OSError('no radio')
            return self.radio
        self.receiver.factory = factory
        self.receiver.update()
        self.assertEqual(self.view()[0], 'RADIO OFFLINE')
        self.clock.now = 29
        self.receiver.update()
        self.assertEqual(len(calls), 1)
        self.clock.now = 30
        self.feed()
        self.assertEqual(self.view()[0], 'MANDY PRIME')
    def test_radio_read_failure_and_recovery(self):
        self.feed()
        self.radio.fail = True
        self.receiver.update()
        self.assertTrue(self.radio.closed)
        self.assertEqual(self.view()[0], 'RADIO OFFLINE')
        self.radio = Radio()
        self.clock.now = 30
        self.receiver.update()
        self.assertIsNone(self.receiver.current(30))
        self.feed(seq=2)
        self.assertEqual(self.view()[0], 'MANDY PRIME')
    def test_radio_restart_requires_new_report_even_if_old_is_fresh(self):
        self.feed()
        self.receiver.close()
        self.clock.now = 1
        self.radio = Radio()
        self.receiver.update()
        self.assertIsNone(self.receiver.current(1))
        self.feed(seq=2)
        self.assertIsNotNone(self.receiver.current(1))
    def test_packet_budget(self):
        self.radio.add([b'invalid'] * (config.RX_PACKETS_PER_TICK + 2))
        self.receiver.update()
        self.assertEqual(len(self.radio.queue), 2)
    def test_wireless_disabled(self):
        self.feed()
        with patch.object(settings, 'ENABLED', False):
            self.receiver.update()
            self.assertIsNone(self.receiver.current(0))
            self.assertTrue(self.radio.closed)
    def test_app_ticks_and_stale_render(self):
        rendered = []
        app = App(self.receiver, types.SimpleNamespace(render=rendered.append),
                  clock=self.clock, log=lambda *a: None)
        app.tick()
        self.assertEqual(rendered[-1][0], 'WAITING FOR MAIN')
        self.radio.add(frames(data(), 1, 1))
        self.clock.now = 1
        app.tick()
        self.assertEqual(rendered[-1][0], 'MANDY PRIME')
        self.clock.now = 10
        app.tick()
        self.assertEqual(rendered[-1][0], 'TELEMETRY STALE')
    def test_render_failure_keeps_receiving(self):
        def broken(view):
            raise OSError("TFT failed")
        app = App(self.receiver, types.SimpleNamespace(render=broken),
                  clock=self.clock, log=lambda *a: None)
        app.tick()
        self.assertIsNone(app.dashboard)
        self.radio.add(frames(data(), 1, 1))
        self.clock.now = 1
        app.tick()
        self.assertEqual(self.receiver.snapshots, 1)
        self.assertEqual(app.last_status, "CONNECTED")

    def test_radio_factory_uses_channel_and_receive_buffer(self):
        calls = []
        wifi = types.SimpleNamespace(radio=types.SimpleNamespace(
            start_ap=lambda *a, **k: calls.append(('start', k)), stop_ap=lambda: calls.append(('stop',))))
        espnow = types.SimpleNamespace(ESPNow=lambda **k: calls.append(('espnow', k)) or self.radio)
        with patch.dict(sys.modules, {'wifi': wifi, 'espnow': espnow}):
            self.assertIs(open_radio(), self.radio)
        self.assertEqual(calls, [('start', {'channel': 6, 'max_connections': 0}),
                                 ('stop',), ('espnow', {'buffer_size': config.RX_BUFFER_BYTES})])
    def test_renderer_stable_group_and_bounds(self):
        class Label:
            def __init__(self, font, **kwargs):
                self.__dict__.update(kwargs)
        mods = {'displayio': types.SimpleNamespace(Group=list),
                'terminalio': types.SimpleNamespace(FONT=types.SimpleNamespace(get_bounding_box=lambda: (6, 12))),
                'adafruit_display_text': types.SimpleNamespace(label=types.SimpleNamespace(Label=Label))}
        screen = types.SimpleNamespace(width=240, height=135, root_group=None)
        with patch.dict(sys.modules, mods):
            dash = Dashboard(screen)
        group = screen.root_group
        dash.render(make_view(data()))
        dash.render(make_view(data(fault='X'*160)))
        self.assertIs(screen.root_group, group)
        self.assertEqual(len(group), 7)
        for label in group:
            self.assertLessEqual(len(label.text)*6*label.scale + label.x, 240)
            self.assertLessEqual(label.y + 6*label.scale, 135)
        self.assertEqual(group[0].text, 'CHECK MAIN UNIT')


if __name__ == '__main__':
    unittest.main()
