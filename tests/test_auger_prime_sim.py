import contextlib
import io
import types
import unittest
from unittest.mock import patch
import config
from test_timed_feed_sim import Rig, module

class TestAugerPrime(unittest.TestCase):
    def setUp(self):
        self.r = Rig()
        self.r.motion = False
        for p in (patch.object(config,'AUGER_ENABLED',True),
                  patch.object(config,'PUMP_ENABLED',False),
                  patch.object(config,'TIMED_FEED_TEST_ENABLED',False),
                  patch.object(module,'time',types.SimpleNamespace(monotonic=lambda:self.r.now))):
            p.start(); self.addCleanup(p.stop)
        out = contextlib.redirect_stdout(io.StringIO())
        out.__enter__(); self.addCleanup(out.__exit__,None,None,None)
    def start(self):
        self.assertTrue(self.r.c.start(auger_prime_only=True))
        self.r.until('AUGER')
    def off(self):
        self.assertIsNone(self.r.pump.throttle)
        self.assertIsNone(self.r.auger.throttle)
        self.assertEqual(self.r.pump.starts,0)
    def test_bounded_no_encoder_or_mass(self):
        self.start(); self.r.until('COMPLETE'); self.off()
        times=[t for t,p,a,s in self.r.trace if a]
        self.assertAlmostEqual(times[-1]-times[0],5,delta=.02)
        self.assertEqual(self.r.auger.starts,1)
        self.assertFalse(self.r.s.motor_running)
        self.assertEqual(self.r.s.flour_added_g,0)
        self.assertFalse(self.r.s.load_cell_valid)
        self.assertIsNone(self.r.s.fault)
    def test_cancel(self):
        self.start(); self.assertTrue(self.r.c.stop()); self.off()
        self.assertEqual(self.r.c.status,'STOPPED')
    def test_overload(self):
        self.start(); self.r.ina.shunt_voltage=.020; self.r.until('FAULT'); self.off()
        self.assertIn('overload',self.r.s.fault)
    def test_overvoltage(self):
        self.start(); self.r.ina.bus_voltage=6.0; self.r.until('FAULT'); self.off()
        self.assertIn('supply=6.',self.r.s.fault)
    def test_monitoring_gap(self):
        self.start(); self.r.tick(config.MOTOR_MAX_SAMPLE_GAP_S+.01); self.off()
        self.assertIn('monitoring delayed',self.r.s.fault)
    def test_interlocks(self):
        for attr in ('motor_running','feeding_active','tof_sampling','overflow_warning','fault'):
            setattr(self.r.s,attr,True)
            self.assertFalse(self.r.c.start(auger_prime_only=True))
            setattr(self.r.s,attr,None if attr=='fault' else False)
        with patch.object(config,'AUGER_ENABLED',False):
            self.assertFalse(self.r.c.start(auger_prime_only=True))
        self.off()
    def test_invalid_duration(self):
        with patch.object(config,'AUGER_PRIME_S',6,create=True):
            self.assertFalse(self.r.c.start(auger_prime_only=True))
        self.off()
    def test_stop_failure_latches(self):
        self.start(); self.r.auger.fail_stop=True
        self.assertFalse(self.r.c.stop())
        self.assertEqual(self.r.c.status,'STOP FAILED')
        self.assertTrue(self.r.s.motor_running)
        self.assertIsNotNone(self.r.s.fault)
        self.assertIsNone(self.r.pump.throttle)
    def test_prime_does_not_enable_timed_or_pump(self):
        self.assertFalse(self.r.c.start())
        self.assertFalse(self.r.c.start(prime_only=True))
        self.off()
    def test_shorter_duration(self):
        with patch.object(config,'AUGER_PRIME_S',2,create=True):
            self.start(); self.r.until('COMPLETE')
        times=[t for t,p,a,s in self.r.trace if a]
        self.assertAlmostEqual(times[-1]-times[0],2,delta=.02)
        self.off()
