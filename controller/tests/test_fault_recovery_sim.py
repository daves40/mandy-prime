import unittest
from types import SimpleNamespace
from core.system_state import SystemState
from core.fault_recovery import acknowledge, RECOVERABLE


class Hardware:
    def __init__(self):
        self.ina = SimpleNamespace(bus_voltage=5.0, shunt_voltage=0.001, overflow=False)
        self.stops = 0
        self.fail = False
    def stop_motors(self):
        self.stops += 1
        if self.fail:
            raise OSError('I2C stop failure')


class TestFaultRecovery(unittest.TestCase):
    def setUp(self):
        self.s = SystemState()
        self.s.mode = "MONITORING"
        self.s.mass_g = 0.0
        self.s.load_cell_valid = True
        self.s.last_mass_update = 10.0
        self.s.pump_status = 'FAULT'
        self.s.fault = RECOVERABLE[0]
        self.s.pump_error = 'No water dispensed'
        self.h = Hardware()
    def ack(self):
        return acknowledge(self.s, self.h, 10.1)
    def test_clear_no_flow_without_restarting(self):
        self.s.water_added_g = 2.0
        self.assertTrue(self.ack())
        self.assertIsNone(self.s.fault)
        self.assertEqual(self.s.pump_status, 'STOPPED')
        self.assertFalse(self.s.pump_mass_confirmed)
        self.assertEqual(self.s.water_added_g, 2.0)
        self.assertEqual(self.s.pump_error, 'No water dispensed')
        self.assertEqual(self.h.stops, 1)
    def test_all_allowlisted(self):
        for fault in RECOVERABLE:
            with self.subTest(fault=fault):
                self.s.fault = fault
                self.assertTrue(self.ack())
    def test_electrical_and_mechanical_faults_latched(self):
        for fault in ('Pump: High current 950 mA', 'Auger: Auger encoder stall', 'Pump stop failed: I2C', 'Mixer: Reverse supply current', 'Pump: Low bus 4.1 V', 'Pump: Mass decreased unexpectedly'):
            with self.subTest(fault=fault):
                self.s.fault = fault
                self.assertFalse(self.ack())
                self.assertEqual(self.s.fault, fault)
        self.assertEqual(self.h.stops, 0)
    def test_busy_rejected(self):
        self.s.motor_running = True
        self.assertFalse(self.ack())
        self.assertEqual(self.h.stops, 0)
    def test_stop_failed_rejected(self):
        self.s.auger_status = 'STOP FAILED'
        self.assertFalse(self.ack())
    def test_stale_mass_rejected(self):
        self.s.last_mass_update = 8.0
        self.assertFalse(self.ack())
        self.assertIsNotNone(self.s.fault)
    def test_unsafe_idle_rejected(self):
        self.h.ina.shunt_voltage = 0.02
        self.assertFalse(self.ack())
        self.assertIsNotNone(self.s.fault)
    def test_failed_stop_latched(self):
        self.h.fail = True
        self.assertFalse(self.ack())
        self.assertTrue(self.s.motor_running)
        self.assertIn('Recovery stop failed', self.s.fault)
    def test_no_fault_no_action(self):
        self.s.fault = None
        self.assertFalse(self.ack())
        self.assertEqual(self.h.stops, 0)
    def test_overflow_rejected(self):
        self.s.overflow_warning = True
        self.assertFalse(self.ack())
        self.assertEqual(self.h.stops, 0)
    def test_active_feeding_rejected(self):
        self.s.feeding_active = True
        self.assertFalse(self.ack())
        self.assertEqual(self.h.stops, 0)

if __name__ == '__main__':
    unittest.main()
