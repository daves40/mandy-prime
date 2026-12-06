"""Settings for the remote monitor only. No motor or sensor drivers."""
# Controller station MAC from the user's controller boot log. Change if replaced.
# None locks to the first complete compatible sender instead (not authentication).
SOURCE_MAC = b'\xd0\xcf\x13\x0c\x00\x18'
MASS_MAX_AGE_S = 0.5
HYGROMETER_MAX_AGE_S = 8.0
RX_BUFFER_BYTES = 4096
RX_PACKETS_PER_TICK = 16
LOOP_DELAY_S = 0.02
DISPLAY_INTERVAL_S = 0.25
SERIAL_INTERVAL_S = 10.0
