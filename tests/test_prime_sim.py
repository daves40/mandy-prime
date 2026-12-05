import contextlib
import io
import types
import unittest
from unittest.mock import patch
import config
from test_timed_feed_sim import Rig, module

class TestPrime(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        for p in (patch.object(config,'PUMP_ENABLED',True),
                  patch.object(config,'TIMED_FEED_TEST_ENABLED',False),
                  patch.object(module,'time',types.SimpleNamespace(monotonic=lambda:self.r.now))):
            p.start(); self.addCleanup(p.stop)
        self.output = contextlib.redirect_stdout(io.StringIO())
        self.output.__enter__(); self.addCleanup(self.output.__exit__,None,None,None)
    def start(self):
        self.assertTrue(self.r.c.start(prime_only=True))
        self.r.until('PUMP')
    def test_prime_only_no_scale_or_encoder(self):
        self.r.c.encoder = None
        self.start(); self.r.until('COMPLETE')
        self.assertEqual(self.r.auger.starts,0)
        self.assertIsNone(self.r.pump.throttle)
        self.assertFalse(self.r.s.motor_running)
        self.assertFalse(self.r.s.load_cell_valid)
        self.assertEqual(self.r.s.water_added_g,0)
        self.assertEqual([v for v in self.r.pump.writes if v],list(config.PUMP_RAMP_STEPS))
        full=[t for t,p,a,s in self.r.trace if p==1.0]
        self.assertAlmostEqual(full[-1]-full[0],10,delta=.02)
    def test_stop(self):
        self.start(); self.r.c.stop(); self.r.tick()
        self.assertIsNone(self.r.pump.throttle)
        self.assertEqual(self.r.auger.starts,0)
        self.assertEqual(self.r.c.status,'STOPPED')
    def test_overload(self):
        self.start(); self.r.ina.shunt_voltage=.07; self.r.until('FAULT')
        self.assertIn('overload',self.r.s.fault)
        self.assertIsNone(self.r.pump.throttle)
        self.assertEqual(self.r.auger.starts,0)
    def test_gap(self):
        self.start(); self.r.tick(.08)
        self.assertIn('monitoring delayed',self.r.s.fault)
        self.assertIsNone(self.r.pump.throttle)
    def test_fault_and_disabled_rejected(self):
        self.r.s.fault='existing fault'
        self.assertFalse(self.r.c.start(prime_only=True))
        self.r.s.fault=None
        with patch.object(config,'PUMP_ENABLED',False):
            self.assertFalse(self.r.c.start(prime_only=True))
        self.assertEqual(self.r.pump.starts,0)
    def test_invalid_duration(self):
        with patch.object(config,'PUMP_PRIME_FULL_S',11,create=True):
            self.assertFalse(self.r.c.start(prime_only=True))
    def test_stop_failed(self):
        self.start(); self.r.pump.fail_stop=True
        self.assertFalse(self.r.c.stop())
        self.assertTrue(self.r.s.motor_running)
        self.assertEqual(self.r.c.status,'STOP FAILED')
    def test_timed_mode_stays_disabled(self):
        self.assertFalse(self.r.c.start())

if __name__=='__main__': unittest.main()
