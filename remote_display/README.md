# Mandy Prime remote display

Open this directory in VS Code. The controller application is in `../controller`. This application only receives and displays data. It never starts or stops a motor, sends commands, or initializes the controller's sensors.

## Install and deploy

1. From this directory run `python3 -m unittest discover -s tests` (27 tests including the existing shared-protocol tests).
2. Back up the existing contents of the remote ESP32's CIRCUITPY drive, especially `code.py` and any `boot.py`.
3. Physically identify the remote board and connect only it to USB. If its `.mandy-device` marker is missing, set it to `display` using `echo display > /Volumes/CIRCUITPY/.mandy-device` (adjust the path if different). Never relabel the controller as display.
4. In the remote_display VS Code window press Command+Shift+B, choose Display: Deploy firmware if prompted, then enter the target drive. The existing guarded deploy script copies core/, lib/, config.py, receiver.py, display.py, main.py, and code.py, but not tests. It refuses if the controller and display protocol files differ or the role marker does not match.
5. Connect the serial monitor and reset the remote board if needed. The first line is `# Mandy Prime remote display starting (receive only)`. A successful radio init prints `# DISPLAY listening on channel 6 source d0:cf:13:0c:00:18`. The TFT shows WAITING FOR MAIN until a valid complete snapshot arrives; no controller connection is needed for the waiting screen. If the TFT fails, a diagnostic prints and wireless/serial operation continues.

## Wireless and display behavior

- The existing shared protocol and channel are unchanged. The controller broadcasts; the display accepts only the configured controller MAC (`config.py`, SOURCE_MAC). If the controller is replaced, set that field to the new controller station MAC. Setting it to None instead locks to the first valid complete sender. Neither option is cryptographic authentication.
- The built-in `board.DISPLAY` is assumed (tested with simulated 240 x 135 dimensions, not actual hardware). It must be available in your CircuitPython board build. The display is read-only, and does not require any motor power.
- Connection status expires after 8 seconds without a complete valid snapshot. Temperature/humidity expire independently after 8 seconds, and live mass after 0.5 seconds, including assembly time. Height is the last valid height with age displayed, since it is normally sampled every ten minutes. No historic reading is shown as live when the link expires.
- Controller transmission pauses during ToF batches, scale captures, feeding and motor operation, including some faults. Stale telemetry can therefore be normal. This monitor cannot guarantee live feeding progress or delivery of a safety alert. The main unit is authoritative; use its local stop and physical power isolation if needed. Previously reported warnings remain labeled as historical when communication stops.
- Radio initialization or read exceptions trigger a retry after 30 seconds. Ordinary silence is not a radio error. Receiving a new complete snapshot automatically restores the dashboard. Serial status is printed on connection-state changes and every 10 seconds. No network credentials or router are needed.

## Limits

Desktop tests use real protocol code with simulated radio, clock and display. Actual board model, CircuitPython installation, TFT libraries/brightness, reception, latency, RAM, and serial behavior require bench validation. The controller's separate test suite and firmware are unchanged.
