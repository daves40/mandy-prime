"""Read-only ESP-NOW publisher; radio work is confined to idle paths."""
import time
from core import wireless_settings as settings
from core.safety_interlocks import stop_unknown
from core.telemetry_protocol import snapshot, frames, PART_TIMEOUT_S


class TelemetrySender:
    def __init__(self):
        self.radio = None
        self.peer = None
        self.pending = []
        self.index = 0
        self.pending_since = None
        self.session = None
        self.seq = 0
        self.next_snapshot = self.next_packet = 0.0
        self.failures = 0
        self.retry_at = None

    def start(self):
        if not settings.ENABLED or self.radio is not None:
            return
        try:
            import random
            import wifi
            import espnow
            wifi.radio.start_ap(' ', '', channel=settings.CHANNEL, max_connections=0)
            try:
                wifi.radio.stop_ap()
            except Exception:
                # Best effort to release the temporary AP on setup failure.
                try:
                    wifi.radio.stop_ap()
                except Exception:
                    pass
                raise
            self.radio = espnow.ESPNow()
            self.peer = espnow.Peer(mac=settings.DESTINATION_MAC, channel=settings.CHANNEL)
            self.radio.peers.append(self.peer)
            # Reopening the radio is not a reboot. Keep sequence identity.
            if self.session is None:
                self.session = random.getrandbits(30)
            self.retry_at = None
            self.failures = 0
            print('# WIRELESS: ESP-NOW channel {} MAC {}'.format(settings.CHANNEL,
                  ':'.join('{:02x}'.format(x) for x in wifi.radio.mac_address)))
        except Exception as error:
            self.close()
            self.retry_at = time.monotonic() + settings.RECONNECT_INTERVAL_S
            print('# WIRELESS unavailable:', error)

    def pause(self):
        if self.pending:
            self.pending = []
            self.index = 0
            self.pending_since = None

    def update(self, state, now, start, config, scale=None, timed=None):
        if not settings.ENABLED:
            return
        if (state.motor_running or state.feeding_active or state.tof_sampling
                or state.dispense_preparing or state.scale_capture is not None
                or state.mode == 'RESUMING' or stop_unknown(state)
                or getattr(scale, 'is_busy', False) or getattr(timed, 'is_busy', False)):
            self.pause()
            return
        if self.radio is None:
            if self.retry_at is None or now < self.retry_at:
                return
            self.start()
            # Do not send in the same call as a potentially slow initialization.
            return
        # Never finish a snapshot whose fragments have been delayed too long.
        if self.pending and now - self.pending_since >= PART_TIMEOUT_S:
            self.pause()
            self.next_snapshot = now
        if now < self.next_packet:
            return
        try:
            if not self.pending:
                if now < self.next_snapshot:
                    return
                self.seq += 1
                self.pending = frames(snapshot(state, now, start, config, scale, timed), self.session or 0, self.seq)
                self.index = 0
                self.pending_since = now
                self.next_snapshot = now + settings.SNAPSHOT_INTERVAL_S
            self.radio.send(self.pending[self.index], self.peer)
            self.index += 1
            if self.index == len(self.pending):
                self.pause()
                self.failures = 0
            self.next_packet = time.monotonic() + settings.PACKET_GAP_S
        except Exception as error:
            self.pause()
            self.failures += 1
            self.next_snapshot = self.next_packet = now + 5.0
            print('# WIRELESS send error:', error)
            if self.failures >= 3:
                self.close()
                self.retry_at = time.monotonic() + settings.RECONNECT_INTERVAL_S
                print('# WIRELESS offline; will retry when idle')

    def close(self):
        self.pause()
        self.retry_at = None
        if self.radio is not None:
            try:
                self.radio.deinit()
            except Exception:
                pass
        self.radio = self.peer = None
