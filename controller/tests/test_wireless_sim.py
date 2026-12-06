"""Host simulation of the exact shared protocol and main's idle publisher."""
import ast
import contextlib
import importlib.util
import io
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import patch
import config
from core.system_state import SystemState
from core.telemetry_protocol import ALL_FIELDS, STATE_FIELDS, Receiver, frames, snapshot, STALE_S
from core.wireless_telemetry import TelemetrySender
from core import wireless_settings

MAC = b'abcdef'
OTHER = b'uvwxyz'


def data():
    s = SystemState()
    s.height_mm, s.tof_valid, s.last_tof_update = 42.8, True, 0.0
    s.temperature_c, s.humidity_pct, s.hygrometer_valid, s.last_humidity_update = 24.7, 35.5, True, 10.0
    s.mass_g, s.load_cell_valid, s.last_mass_update = 240.7, True, 10.0
    return snapshot(s,10.1,0,config)


class ProtocolTests(unittest.TestCase):
    def test_all_state_fields_included(self):
        # Internal interlocks are deliberately not transmitted to older receivers.
        self.assertEqual(set(vars(SystemState())) - {"scale_capture", "dispense_preparing"}, set(STATE_FIELDS))
        self.assertEqual(set(data()),set(ALL_FIELDS))

    def test_packet_size_and_roundtrip(self):
        d = data()
        for k in d:
            if k.endswith('error') or k == 'fault': d[k] = 'fault '*26
        packets = frames(d,1,1)
        self.assertGreater(len(packets),1)
        self.assertTrue(all(len(p)<=250 for p in packets))
        rx = Receiver()
        for p in reversed(packets): rx.accept(MAC,p,0,-60)
        self.assertEqual(rx.data,d)
        self.assertEqual(rx.source,MAC)

    def test_lost_fragment_no_partial_publish(self):
        rx = Receiver()
        pp = frames(data(),1,1)
        for p in pp[:-1]: self.assertFalse(rx.accept(MAC,p,0))
        self.assertIsNone(rx.data)
        for p in frames(data(),1,2): rx.accept(MAC,p,3)
        self.assertEqual(rx.data,data())

    def test_duplicate_and_delayed_packets_do_not_refresh(self):
        rx = Receiver()
        pp = frames(data(),1,2)
        for p in pp: rx.accept(MAC,p,0)
        for p in pp+frames(data(),1,1): self.assertFalse(rx.accept(MAC,p,10))
        self.assertFalse(rx.fresh(STALE_S+.1))

    def test_sender_filter_and_reboot(self):
        rx = Receiver(MAC)
        for p in frames(data(),1,1): self.assertFalse(rx.accept(OTHER,p,0))
        for p in frames(data(),1,8): rx.accept(MAC,p,1)
        for p in frames(data(),2,1): rx.accept(MAC,p,2)
        self.assertEqual(rx.last_key,(MAC,2,1))

    def test_invalid_frames(self):
        rx = Receiver()
        for p in (b'garbage',b'X'*250,b'X'*251,frames(data(),1,1)[0][:14]):
            self.assertFalse(rx.accept(MAC,p,0))
        self.assertIsNone(rx.data)

    def test_stale_sensors_hidden_independently_of_link(self):
        s = SystemState()
        s.mass_g, s.load_cell_valid, s.last_mass_update = 99,True,0
        s.temperature_c,s.humidity_pct,s.hygrometer_valid,s.last_humidity_update=22,55,True,0
        s.height_mm=20
        d = snapshot(s,20,0,config)
        for k in ('mass_g','temperature_c','humidity_pct','height_mm'):
            self.assertIsNone(d[k])
        self.assertFalse(d['load_cell_valid'])

    def test_parts_timeout_requires_complete_new_generation(self):
        rx = Receiver()
        p = frames(data(),1,1)
        rx.accept(MAC,p[0],0)
        for part in p[1:]: rx.accept(MAC,part,9)
        self.assertIsNone(rx.data)
        for part in frames(data(),1,2): rx.accept(MAC,part,10)
        self.assertEqual(rx.data,data())


class FakeRadio:
    def __init__(self):
        self.messages=[];self.closed=False;self.fail=False
    def send(self,msg,peer):
        if self.fail: raise RuntimeError('radio error')
        self.messages.append(msg)
    def deinit(self): self.closed=True


class SenderTests(unittest.TestCase):
    def setUp(self):
        self.sender=TelemetrySender(); self.radio=FakeRadio(); self.sender.radio=self.radio
        self.s=SystemState()
        self.scale=types.SimpleNamespace(is_busy=False,factor=1000)
        self.timed=types.SimpleNamespace(is_busy=False,status='IDLE',min_bus=99)
    def tick(self,t):
        with patch('core.wireless_telemetry.time.monotonic',return_value=t):
            self.sender.update(self.s,t,0,config,self.scale,self.timed)
    def test_send_one_part_per_idle_call(self):
        self.tick(0);self.assertEqual(len(self.radio.messages),1)
        self.tick(.01);self.assertEqual(len(self.radio.messages),1)
        for i in range(1,20): self.tick(i*.1)
        rx=Receiver()
        for p in self.radio.messages:rx.accept(MAC,p,0)
        self.assertEqual(rx.data['cal_factor'],1000)
    def test_motor_pause_drops_pending_and_resumes(self):
        self.tick(0);self.s.motor_running=True
        self.tick(.1);self.assertEqual(len(self.radio.messages),1)
        self.assertFalse(self.sender.pending)
        self.s.motor_running=False;self.tick(4)
        self.assertEqual(len(self.radio.messages),2)
        self.assertEqual(self.sender.seq,2)
    def test_feed_and_calibration_inhibit(self):
        self.s.feeding_active=True;self.tick(0)
        self.s.feeding_active=False;self.scale.is_busy=True;self.tick(1)
        self.scale.is_busy=False;self.timed.is_busy=True;self.tick(2)
        self.assertEqual(self.radio.messages,[])
    def test_radio_failure_does_not_raise_or_latch_motor_fault(self):
        self.radio.fail=True
        with contextlib.redirect_stdout(io.StringIO()):
            for t in (0,6,12):self.tick(t)
        self.assertTrue(self.radio.closed)
        self.assertIsNone(self.sender.radio)
        self.assertIsNone(self.s.fault)
    def test_disabled_does_not_import_radio(self):
        s=TelemetrySender()
        with patch.object(wireless_settings,'ENABLED',False):s.start()
        self.assertIsNone(s.radio)
    def test_main_calls_sender_only_on_idle_path(self):
        p=Path(__file__).resolve().parents[1]/'main.py'
        tree=ast.parse(p.read_text())
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Attribute) and isinstance(n.func.value,ast.Name) and n.func.value.id=='wireless' and n.func.attr=='update']
        self.assertEqual(len(calls),2)
        guards=[n for n in ast.walk(tree) if isinstance(n,ast.If) and any(call is x for call in calls for stmt in n.orelse for x in ast.walk(stmt))]
        self.assertIn('if not standalone.stop_unknown:', p.read_text())
        self.assertTrue(any('state.motor_running' in ast.unparse(g.test) and 'scale.is_busy' in ast.unparse(g.test) and 'mixer.is_busy' in ast.unparse(g.test) for g in guards))

if __name__=='__main__':unittest.main()
