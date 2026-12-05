"""Read-only ESP-NOW publisher, called ONLY from idle main-loop path."""
import time
from core import wireless_settings as settings
from core.telemetry_protocol import snapshot, frames


class TelemetrySender:
    def __init__(self):
        self.radio = None
        self.peer = None
        self.pending = []
        self.index = 0
        self.session = 0
        self.seq = 0
        self.next_snapshot = self.next_packet = 0.0
        self.failures = 0

    def start(self):
        if not settings.ENABLED:
            return
        try:
            import random
            import wifi
            import espnow
            # Use same fixed channel on both boards. No infrastructure Wi-Fi needed.
            wifi.radio.start_ap(' ', '', channel=settings.CHANNEL, max_connections=0)
            wifi.radio.stop_ap()
            self.radio = espnow.ESPNow()
            self.peer = espnow.Peer(mac=settings.DESTINATION_MAC, channel=settings.CHANNEL)
            self.radio.peers.append(self.peer)
            self.session = random.getrandbits(30)
            print('# WIRELESS: ESP-NOW channel {} MAC {}'.format(settings.CHANNEL,
                  ':'.join('{:02x}'.format(x) for x in wifi.radio.mac_address)))
        except Exception as error:
            self.close()
            print('# WIRELESS unavailable:', error)

    def pause(self):
        # No network or new allocation of telemetry while motors/calibration busy.
        if self.pending:
            self.pending = []
            self.index = 0

    def update(self, state, now, start, config, scale=None, timed=None):
        if self.radio is None:
            return
        if state.motor_running or state.feeding_active or getattr(scale, 'is_busy', False) or getattr(timed, 'is_busy', False):
            self.pause()
            return
        if now < self.next_packet:
            return
        try:
            if not self.pending:
                if now < self.next_snapshot:
                    return
                self.seq += 1
                self.pending = frames(snapshot(state, now, start, config, scale, timed), self.session, self.seq)
                self.index = 0
                self.next_snapshot = now + settings.SNAPSHOT_INTERVAL_S
            self.radio.send(self.pending[self.index], self.peer)
            self.index += 1
            if self.index == len(self.pending):
                self.pending = []
                self.index = 0
                self.failures = 0
            self.next_packet = time.monotonic() + settings.PACKET_GAP_S
        except Exception as error:
            self.pause()
            self.failures += 1
            self.next_snapshot = self.next_packet = now + 5.0
            print('# WIRELESS send error:', error)
            if self.failures >= 3:
                self.close()
                print('# WIRELESS disabled until reboot; local monitoring continues')

    def close(self):
        self.pause()
        if self.radio is not None:
            try:
                self.radio.deinit()
            except Exception:
                pass
        self.radio = self.peer = None
