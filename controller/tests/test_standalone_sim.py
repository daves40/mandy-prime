"""Test the button and standby with real feeding controllers and fake hardware."""
import sys
import types
import unittest
from unittest.mock import patch
import config
from core.standalone import Gesture, Standalone
from core.feed_runtime import FeedRuntime
from services.fermentation import Fermentation
from services.cycle_manager import CycleManager
from test_feeding_sim import Rig
from test_load_cell_sim import ADC
from controllers.load_cell_controller import LoadCellController


class TestGesture(unittest.TestCase):
    def test_single_deferred(self):
        g = Gesture()
        self.assertIsNone(g.update(True, 1, False, False))
        self.assertIsNone(g.update(True, 1.03, False, False))
        self.assertIsNone(g.update(False, 1.1, False, False))
        self.assertIsNone(g.update(False, 1.14, False, False))
        self.assertEqual(g.update(False, 1.45, False, False), 'standby')
    def test_double(self):
        g = Gesture()
        for b,t in [(True,1),(True,1.03),(False,1.1),(False,1.14),(True,1.2)]:
            self.assertIsNone(g.update(b,t,False,False))
        self.assertEqual(g.update(True,1.24,False,False),'demo')
    def test_busy_stop_overrides_guard(self):
        g = Gesture(); g.guard_until = 99
        g.update(True,1,False,True)
        self.assertEqual(g.update(True,1.03,False,True),'standby')
    def test_resume_ignores_second_click(self):
        g = Gesture()
        g.update(True,1,True,False)
        self.assertEqual(g.update(True,1.03,True,False),'resume')
        for b,t in [(False,1.1),(False,1.14),(True,1.2),(True,1.24),(False,1.3),(False,1.34),(False,2)]:
            self.assertIsNone(g.update(b,t,False,False))
    def test_bounce_no_action(self):
        g=Gesture()
        for b,t in [(True,1),(False,1.01),(True,1.015),(False,1.02),(False,2)]:
            self.assertIsNone(g.update(b,t,False,False))


class TestStandalone(unittest.TestCase):
    def setUp(self):
        self.r = r = Rig(); self.s = s = r.s
        self.adc = ADC()
        self.scale = scale = LoadCellController(self.adc, s, r.clock.t)
        scale.factor, scale.zero = 1000, 100000
        self.ferm=Fermentation(s); self.cycles=CycleManager(s,self.ferm)
        self.runtime=FeedRuntime(s,scale,self.cycles,r.pump,r.auger,r.feed)
        self.ranging=[]
        tof=types.SimpleNamespace(stop_ranging=lambda:self.ranging.append('stop'),start_ranging=lambda:self.ranging.append('start'))
        def all_off():
            for m in (r.pump_motor,r.auger_motor,r.mixer_motor): m.throttle=None
        self.hw=types.SimpleNamespace(stop_motors=all_off,tof=tof,ina=r.ina)
        self.sensors=types.SimpleNamespace(tof=types.SimpleNamespace(sampling=True,samples=[100],samples_taken=1),tof_timer=types.SimpleNamespace(next_run=0))
        self.env=types.SimpleNamespace()
        self.screens=[]
        self.display=types.SimpleNamespace(operating_screen=lambda *args:self.screens.append(args),update=lambda *args:None)
        self.radio=types.SimpleNamespace(pause=lambda:None,next_snapshot=0)
        class Pin:
            value=True
            def __init__(self,pin): pass
            def switch_to_input(self,**kwargs): pass
            def deinit(self): pass
        stubs={'board':types.SimpleNamespace(A0=0),'digitalio':types.SimpleNamespace(DigitalInOut=Pin,Pull=types.SimpleNamespace(UP=True))}
        for p in [patch.dict(sys.modules,stubs),patch('time.monotonic',r.clock.monotonic),patch.object(config,'PUMP_ENABLED',True),patch.object(config,'AUGER_ENABLED',True),patch.object(config,'FEEDING_ENABLED',True)]:
            p.start();self.addCleanup(p.stop)
        self.ctrl=Standalone(s,self.hw,self.sensors,scale,self.env,self.ferm,self.cycles,self.runtime,r.mixer,None,self.display,self.radio)
    def resume(self):
        self.ctrl.resume(self.r.clock.t)
        self.r.clock.t+=2.1
        self.assertFalse(self.ctrl.paused(self.r.clock.t))
    def tick(self):
        r = self.r
        r.clock.t += .025
        if r.pump_motor.throttle:
            r.mass += 1.5 * .025
        elif self.s.pump_status == 'SETTLING' and not r.dripped:
            r.mass += r.residual
            r.dripped = True
        if r.auger_motor.throttle:
            r.mass += r.flour_rate * .025
        self.runtime.update(r.clock.t)
        if self.runtime.is_busy and self.s.feeding_status != 'MIXING':
            self.adc.raw = 100000 + r.mass * 1000
            self.scale.update(r.clock.t)
        else:
            self.scale.idle()
        self.assertLessEqual(sum(bool(m.throttle) for m in (r.pump_motor, r.auger_motor, r.mixer_motor)), 1)

    def until(self, predicate):
        for _ in range(6000):
            if predicate():
                return
            self.tick()
        self.fail('Timed out waiting for feed transition')

    def test_boot_standby_invalidates_samples(self):
        self.assertTrue(self.ctrl.standby)
        self.assertEqual(self.s.mode,'STANDBY')
        self.assertEqual(self.ranging,['stop'])
        self.assertFalse(self.s.load_cell_valid)
        self.assertEqual(self.sensors.tof.samples,[])
        self.assertTrue(self.ctrl.paused(0))
    def test_resume_preserves_calibration(self):
        self.resume()
        self.assertEqual(self.s.mode,'MONITORING')
        self.assertEqual(self.ranging,['stop','start'])
        self.assertEqual(self.scale.factor,1000)
        self.assertEqual(self.scale.zero,100000)
        self.assertFalse(self.s.load_cell_valid)
        self.assertIsNone(self.s.mass_g)
    def test_first_resume_tares_then_returns_to_idle(self):
        self.scale.zero = None
        self.adc.raw = 350000
        self.ctrl.resume(self.r.clock.t)
        self.r.clock.t += 2.1
        self.assertTrue(self.ctrl.paused(self.r.clock.t))
        self.assertTrue(self.scale.is_busy)
        for _ in range(config.LOAD_CELL_CAL_SAMPLES + 2):
            self.r.clock.t += .1
            if not self.ctrl.paused(self.r.clock.t):
                break
        self.assertEqual(self.s.mode, 'MONITORING')
        self.assertFalse(self.scale.is_busy)
        self.assertEqual(self.scale.zero, 350000)
        self.assertEqual(self.scale.factor, 1000)
        self.assertFalse(self.s.load_cell_valid)
        self.assertIsNone(self.s.mass_g)
        self.assertEqual(self.adc.reads, config.LOAD_CELL_CAL_SAMPLES + 1)
        self.assertFalse(any(m.throttle for m in (self.r.pump_motor, self.r.auger_motor, self.r.mixer_motor)))

    def test_double_uses_real_weighed_feed(self):
        self.resume()
        self.s.tof_sampling=True
        self.ctrl.demo(self.r.clock.t)
        self.assertFalse(self.s.tof_sampling)
        self.assertTrue(self.runtime.is_busy)
        self.until(lambda:not self.runtime.is_busy)
        self.assertEqual(self.s.feeding_status,'COMPLETE')
        self.assertEqual(self.r.pump_motor.starts,1)
        self.assertEqual(self.r.mixer_motor.starts,1)
        self.assertGreater(self.r.auger_motor.starts,0)
        self.assertTrue(self.s.pump_mass_confirmed and self.s.auger_mass_confirmed)
        self.assertAlmostEqual(self.s.water_added_g,self.s.flour_added_g,delta=config.AUGER_TOLERANCE_G)
    def test_stop_during_feed_never_restarts(self):
        self.resume();self.ctrl.demo(self.r.clock.t)
        self.until(lambda:self.r.pump.is_running)
        self.ctrl.enter(self.r.clock.t)
        self.assertTrue(self.ctrl.standby)
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.motor_running)
        self.assertIsNotNone(self.s.fault)
        self.resume();self.ctrl.demo(self.r.clock.t)
        self.assertFalse(self.runtime.is_busy)
        self.assertEqual(self.r.pump_motor.starts,1)
        self.assertEqual(self.r.auger_motor.starts,0)
    def test_demo_disabled(self):
        self.resume(); self.runtime.feeding=None
        self.ctrl.demo(self.r.clock.t)
        self.assertFalse(self.runtime.is_busy)
        self.assertEqual(self.r.pump_motor.starts,0)
    def test_uncalibrated_scale_blocks_demo(self):
        self.resume();self.scale.factor=None
        self.ctrl.demo(self.r.clock.t)
        self.assertFalse(self.runtime.is_busy)
    def test_stop_failed_blocks_resume(self):
        self.resume()
        def fail(): raise RuntimeError('test failure')
        self.hw.stop_motors=fail
        self.ctrl.enter(self.r.clock.t)
        self.assertTrue(self.ctrl.stop_unknown)
        self.ctrl.resume(self.r.clock.t)
        self.assertTrue(self.ctrl.standby)
        self.assertTrue(self.s.motor_running)
    def test_a0_cancels_pending_tare_without_motor_start(self):
        self.resume()
        self.runtime.auto_tare = True
        self.assertTrue(self.runtime.start('w'))
        self.ctrl.pin.value = False
        self.ctrl.poll(self.r.clock.t)
        self.r.clock.t += .03
        self.assertEqual(self.ctrl.poll(self.r.clock.t), 'standby')
        self.assertFalse(self.runtime.is_busy)
        self.assertFalse(self.s.dispense_preparing)
        self.assertFalse(self.s.load_cell_valid)
        self.assertFalse(self.s.motor_running)
        self.r.clock.t += 10
        self.runtime.update(self.r.clock.t)
        self.assertEqual(self.r.pump_motor.starts, 0)

    def test_a0_cancels_mixer_retry_and_resume_does_not_restart(self):
        self.resume()
        self.r.ina.bus_voltage = 4.0
        self.assertTrue(self.r.mixer.start(5))
        self.assertEqual(self.s.mixer_status, 'RETRY WAIT')
        self.assertTrue(self.s.motor_running)
        self.ctrl.pin.value = False
        self.ctrl.poll(self.r.clock.t)
        self.r.clock.t += .03
        self.assertEqual(self.ctrl.poll(self.r.clock.t), 'standby')
        self.assertFalse(self.r.mixer.is_busy)
        self.assertFalse(self.s.motor_running)
        self.r.ina.bus_voltage = 5.1
        self.resume()
        for _ in range(200):
            self.r.clock.t += .05
            self.r.mixer.update(self.r.clock.t)
        self.assertEqual(self.r.mixer_motor.starts, 0)
        self.assertFalse(self.s.motor_running)

    def test_maintenance_discards_regression(self):
        self.resume();self.ferm.history=[(0,10),(1,11)]
        self.s.growth_rate_mm_hr=5
        self.ctrl.enter(self.r.clock.t);self.resume()
        self.assertEqual(self.ferm.history,[])
        self.assertIsNone(self.s.growth_rate_mm_hr)
        self.assertEqual(self.s.fermentation_phase,'SETTLING')


class TestMainButton(unittest.TestCase):
    def exercise(self, cancel, buffered=False):
        from test_environment_integration_sim import module, load_source
        from test_pump_sim import Motor
        from test_load_cell_sim import ADC
        from core import wireless_settings
        import contextlib, io
        t=types.SimpleNamespace(now=0., state=None, pump_at=None, cancelled=False)
        motors=[Motor() for _ in range(4)]
        adc=ADC(); screens=[]; stages=[]; stopped=[]; sensor_calls=[]
        class EndLoop(Exception): pass
        def mono():
            t.now+=.001
            assert sum(bool(m.throttle) for m in motors)<=1
            if motors[1].throttle:
                if t.pump_at is None: t.pump_at=t.now
                adc.raw+=2.0
            if motors[2].throttle: adc.raw+=6.0
            return t.now
        def sleep(dt):
            assert not any(m.throttle for m in motors)
            t.now+=dt
            if t.now>100 or (t.state and t.state.feeding_status in ('COMPLETE','STOPPED','FAULT') and not t.state.motor_running and (not cancel or t.state.mode=='STANDBY')):
                raise EndLoop()
        class Pin:
            def __init__(self, pin): pass
            def switch_to_input(self, **kw): pass
            def deinit(self): pass
            @property
            def value(self):
                press=(.5<t.now<.62 or 5<t.now<5.12 or 5.24<t.now<5.36)
                if cancel and t.pump_at is not None and .5<t.now-t.pump_at<.65:
                    press=True
                return not press
        class Hardware:
            def __init__(self):
                self.mixer_motor,self.pump_motor,self.auger_motor=motors[:3]
                self.load_adc=adc
                self.i2c=self.display=None
                self.ina=types.SimpleNamespace(bus_voltage=5.1,shunt_voltage=.003,overflow=False)
                self.tof=types.SimpleNamespace(stop_ranging=lambda:None,start_ranging=lambda:None)
            def stop_motors(self):
                stopped.append(t.now)
                for m in motors:m.throttle=None
        class Sensors:
            def __init__(self,hw,state,now):
                t.state=state
                self.tof=types.SimpleNamespace(sampling=False,samples=[],samples_taken=0)
                self.tof_timer=types.SimpleNamespace(next_run=0)
            def update(self,now):
                assert t.state.mode=='MONITORING' and not t.state.motor_running
                sensor_calls.append(now)
                return False
        class Display:
            def __init__(self,d):pass
            def operating_screen(self,*args):screens.append(args[0])
            def feed_stage(self,state,stage):
                assert not any(m.throttle for m in motors)
                stages.append(stage)
            def update(self,s,now):assert not any(m.throttle for m in motors)
        class Env:
            def pause(self, now):
                pass
            def __init__(self,*args):pass
            def update(self,now):return False
        class Serial:
            def __init__(self):
                self.buffer = ''
                self.injected = False
            @property
            def serial_bytes_available(self):
                if buffered and not self.injected and t.state and t.state.mode == 'RESUMING' and t.now > 2.45:
                    self.injected = True
                    self.buffer = 'm' * 100
                return len(self.buffer)
            def read(self, n):
                result, self.buffer = self.buffer[:n], self.buffer[n:]
                return result
        serial = Serial()
        stubs={'board':module('board',A0=0),'digitalio':module('digitalio',DigitalInOut=Pin,Pull=types.SimpleNamespace(UP=True)), 'supervisor':module('supervisor',runtime=serial), 'hardware':module('hardware',Hardware=Hardware),'core.sensor_manager':module('core.sensor_manager',SensorManager=Sensors),'controllers.display_controller':module('controllers.display_controller',DisplayController=Display),'controllers.hygrometer_controller':module('controllers.hygrometer_controller',HygrometerController=Env)}
        with patch.dict(sys.modules,stubs),patch('time.monotonic',mono),patch.object(config,'STANDALONE_BUTTON_ENABLED',True,create=True),patch.object(config,'PUMP_ENABLED',True),patch.object(config,'AUGER_ENABLED',True),patch.object(config,'MIXER_ENABLED',True),patch.object(config,'FEEDING_ENABLED',True),patch.object(config,'LOAD_CELL_COUNTS_PER_G',1000),patch.object(config,'FEED_WATER_TARGET_G',10),patch.object(wireless_settings,'ENABLED',False):
            m=load_source('main_button_smoke','main.py');m.time=types.SimpleNamespace(monotonic=mono,sleep=sleep)
            m.sys=types.SimpleNamespace(stdin=serial)
            out=io.StringIO()
            with contextlib.redirect_stdout(out),self.assertRaises(EndLoop):m.main()

        self.assertEqual(screens[0],'STANDBY')
        self.assertIn('AUTO TARE', screens)
        self.assertIn('# AUTO TARE COMPLETE', out.getvalue())
        self.assertGreater(len(sensor_calls),0)
        self.assertGreaterEqual(len(stopped),2)
        self.assertEqual(motors[1].starts,1)
        self.assertEqual(t.state.feeding_status,'STOPPED' if cancel else 'COMPLETE')
        self.assertEqual(motors[0].starts,0 if cancel else 1)
        self.assertEqual(stages,['WATER'] if cancel else ['WATER','FLOUR','MIXING'])
        self.assertFalse(any(m.throttle for m in motors))
        if buffered:
            self.assertTrue(serial.injected)
            self.assertEqual(serial.buffer, '')
    def test_main_double_press_complete(self):self.exercise(False)
    def test_main_press_interrupts_feed(self):self.exercise(True)
    def test_resume_discards_buffered_motor_commands(self):self.exercise(False, buffered=True)

if __name__=='__main__': unittest.main()
