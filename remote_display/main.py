"""Remote display loop, separate from controller firmware."""
import time
import config
from core import wireless_settings as settings
from receiver import TelemetryReceiver, mac_text
from display import Dashboard, make_view


class App:
    def __init__(self, radio, dashboard, clock=time.monotonic, log=print):
        self.radio = radio
        self.dashboard = dashboard
        self.clock = clock
        self.log = log
        self.next_display = self.next_serial = 0.0
        self.last_status = None
        self.last_view = None

    def tick(self):
        self.radio.update()
        now = self.clock()
        parser = self.radio.parser
        age = None if parser.last_rx is None else max(0, now - parser.last_rx)
        status = 'CONNECTED' if self.radio.fresh(now) else 'RADIO ERROR' if self.radio.error else 'WAITING' if parser.data is None else 'STALE'
        if status != self.last_status or now >= self.next_serial:
            self.log('# DISPLAY {} | packets={} snapshots={} source={} age={} rssi={}'.format(
                status, self.radio.packets, self.radio.snapshots, mac_text(parser.source),
                '--' if age is None else '{:.1f}s'.format(age), parser.rssi))
            self.next_serial = now + config.SERIAL_INTERVAL_S
            self.last_status = status
        if now >= self.next_display:
            data = self.radio.current(now)
            view = make_view(data, parser.data, age, parser.rssi, self.radio.error, settings.CHANNEL)
            if self.dashboard is not None and view != self.last_view:
                try:
                    self.dashboard.render(view)
                except Exception as error:
                    self.log('# DISPLAY TFT update failed; continuing serial reception:', error)
                    self.dashboard = None
            self.last_view = view
            self.next_display = now + config.DISPLAY_INTERVAL_S


def main():
    # Keep serial diagnostics usable even when the TFT is missing or incompatible.
    dashboard = None
    try:
        import board
        screen = board.DISPLAY
        screen.rotation = (screen.rotation + 180) % 360
        dashboard = Dashboard(screen)
        dashboard.render(make_view(None, channel=settings.CHANNEL))
        print('# DISPLAY TFT {}x{}'.format(screen.width, screen.height))
        try:
            screen.brightness = 1.0
        except (AttributeError, NotImplementedError, RuntimeError, ValueError):
            pass
    except Exception as error:
        print('# DISPLAY TFT unavailable:', error)
        dashboard = None
    radio = TelemetryReceiver()
    app = App(radio, dashboard)
    try:
        while True:
            app.tick()
            time.sleep(config.LOOP_DELAY_S)
    finally:
        radio.close()
