"""Wireless-only settings; does not change motor or scale configuration."""
ENABLED = True
CHANNEL = 6
SNAPSHOT_INTERVAL_S = 3.0
PACKET_GAP_S = 0.05
# Broadcast, no credentials. Optionally replace with a six-byte receiver MAC.
DESTINATION_MAC = b'\xff\xff\xff\xff\xff\xff'
# After repeated radio failures, attempt reinitialization only in an idle path.
RECONNECT_INTERVAL_S = 30.0
