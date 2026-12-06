"""Receive-only radio adapter. The shared parser owns packet validation."""
import time
import config
from core import wireless_settings as settings
from core.telemetry_protocol import Receiver


def mac_text(mac):
    return ':'.join('{:02x}'.format(x) for x in mac) if mac is not None else 'auto'


def open_radio():
    # Same channel setup as the controller and CircuitPython ESP-NOW examples.
    import wifi
    import espnow
    wifi.radio.start_ap(' ', '', channel=settings.CHANNEL, max_connections=0)
    try:
        wifi.radio.stop_ap()
    except Exception:
        try:
            wifi.radio.stop_ap()
        except Exception:
            pass
        raise
    return espnow.ESPNow(buffer_size=config.RX_BUFFER_BYTES)


class TelemetryReceiver:
    def __init__(self, factory=open_radio, clock=time.monotonic, source=config.SOURCE_MAC, log=print):
        self.factory = factory
        self.clock = clock
        self.log = log
        self.parser = Receiver(source_mac=source)
        self.radio = None
        self.retry_at = 0.0
        self.error = None
        self.packets = 0
        self.snapshots = 0
        self.live_since_open = False

    def close(self):
        radio = self.radio
        self.radio = None
        self.live_since_open = False
        # Keep last complete report for explicitly historical warnings only.
        self.parser.key = self.parser.parts = None
        if radio is not None:
            try:
                radio.deinit()
            except Exception as error:
                self.log('# DISPLAY radio cleanup:', error)

    def _failed(self, error):
        self.close()
        self.error = str(error)
        self.retry_at = self.clock() + settings.RECONNECT_INTERVAL_S
        self.log('# DISPLAY radio error; retry scheduled:', error)

    def update(self):
        if not settings.ENABLED:
            if self.radio is not None:
                self.close()
            self.error = 'Wireless disabled'
            return
        if self.radio is None:
            if self.clock() < self.retry_at:
                return
            try:
                self.radio = self.factory()
                self.error = None
                self.log('# DISPLAY listening on channel', settings.CHANNEL,
                         'source', mac_text(self.parser.source))
            except Exception as error:
                self._failed(error)
                return
        try:
            for _ in range(config.RX_PACKETS_PER_TICK):
                packet = self.radio.read()
                if packet is None:
                    break
                self.packets += 1
                if self.parser.accept(packet.mac, packet.msg, self.clock(), packet.rssi):
                    self.snapshots += 1
                    self.live_since_open = True
        except Exception as error:
            self._failed(error)

    def fresh(self, now):
        # A radio restart must not republish the previous snapshot as live.
        return (self.radio is not None and self.error is None
                and self.live_since_open and self.parser.fresh(now))

    def current(self, now):
        return self.parser.current(now, config) if self.fresh(now) else None
