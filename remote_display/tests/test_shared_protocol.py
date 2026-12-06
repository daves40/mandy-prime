import sys
import unittest
from pathlib import Path

# Import the display-local protocol, independent of the controller workspace.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.telemetry_protocol import Receiver, frames


class SharedProtocolSmokeTest(unittest.TestCase):
    def test_shared_files_match_controller(self):
        display = Path(__file__).resolve().parents[1]
        controller = display.parent / "controller"
        for name in ("telemetry_protocol.py", "wireless_settings.py"):
            self.assertEqual((display / "core" / name).read_bytes(),
                             (controller / "core" / name).read_bytes(), name)

    def test_remote_can_reassemble_controller_snapshot(self):
        mac = bytes.fromhex('010203040506')
        receiver = Receiver(source_mac=mac)
        packets = frames({'height_mm': 24.6, 'humidity_pct': 73.4}, 1, 1)
        self.assertGreater(len(packets), 1)
        for index, packet in enumerate(packets):
            self.assertEqual(receiver.accept(mac, packet, index * 0.05),
                             index == len(packets) - 1)
        self.assertAlmostEqual(receiver.data['height_mm'], 24.6)
        self.assertAlmostEqual(receiver.data['humidity_pct'], 73.4)


if __name__ == '__main__':
    unittest.main()
