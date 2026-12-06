# Mandy Prime

Mandy Prime is a dual-ESP32 sourdough starter monitoring and feeding system. The controller monitors fermentation and manages local dispensing and motor protection; a separate remote display receives monitoring data over ESP-NOW. Both devices run CircuitPython and have independent application firmware, development folders and deployment targets.

[![Firmware simulations](https://github.com/daves40/mandy-prime/actions/workflows/simulations.yml/badge.svg)](https://github.com/daves40/mandy-prime/actions/workflows/simulations.yml)

## Architecture

```text
Controller ESP32                            Remote display ESP32
Sensors + motor drivers                     TFT monitoring dashboard
Local TFT + A0 + USB serial                 USB serial diagnostics
Fermentation + safety logic                 Packet assembly + data freshness
                  ---- ESP-NOW channel 6 ---->
```

The remote is receive-only. The main unit remains authoritative for motor control, safety status and emergency power isolation. Broadcast telemetry is not encrypted or authenticated; a configured sender MAC filters packets but is not cryptographic authentication.

### Controller hardware

| Component | Function |
| --- | --- |
| ESP32-S3 Feather with built-in TFT | Controller, local interface and radio |
| VL53L4CD | Time-of-flight starter height measurement |
| AHT20 | Temperature and relative humidity |
| NAU7802 and load cell | On-demand mass acquisition and weighed dispensing feedback |
| INA219 | Shared motor supply voltage and current monitoring |
| Motor FeatherWing | M1 mixer, M2 water pump, M3 two-wire DC auger |
| A0 button | Standby/resume and full-feed request |

The remote firmware uses a built-in CircuitPython `board.DISPLAY`. The libraries under each `lib/` directory must be compatible with the CircuitPython version installed on that board.

## Repository layout

```text
mandy-prime/
├── controller/             # Main ESP32 application
│   ├── code.py
│   ├── main.py
│   ├── config.py
│   ├── hardware.py
│   ├── controllers/
│   ├── core/
│   ├── services/
│   ├── lib/
│   ├── tests/
│   ├── scripts/
│   └── .vscode/
├── remote_display/         # Remote ESP32 application
│   ├── code.py
│   ├── main.py
│   ├── config.py
│   ├── display.py
│   ├── receiver.py
│   ├── core/
│   ├── lib/
│   ├── tests/
│   └── .vscode/
├── scripts/                # Role-checked deployment and serial connection
├── .github/workflows/       # Desktop regression checks
├── .gitignore
└── README.md
```

Open `controller/` or `remote_display/` using **File → Open Folder** in VS Code. The repository root is the Git project, not a combined deployment target. Do not copy the controller application onto the remote display. See [remote display notes](remote_display/README.md) for receiver-specific setup.

## Development and deployment (macOS)

Requirements: Git, Python 3, VS Code, CircuitPython on the boards, and `tio` for USB serial tasks (`brew install tio` if needed). No physical ESP32 is required to run desktop simulations.

Before deploying, isolate motor power and back up existing board files. Physically identify the intended board and connect only that board when assigning its role. Adjust the mount path if macOS uses a different name.

One-time controller identification (controller board only):

```sh
printf 'controller\n' > /Volumes/CIRCUITPY/.mandy-device
```

One-time display identification (display board only):

```sh
printf 'display\n' > /Volumes/CIRCUITPY/.mandy-device
```

Never relabel a board just to bypass a role mismatch. If both boards are connected, inspect their `.mandy-device` files to identify the correct mount path; do not assume a fixed assignment of `CIRCUITPY` and `CIRCUITPY 1`.

In the appropriate VS Code folder, press **Cmd+Shift+B** and select the correct drive. For USB serial, use **Terminal → Run Task** and select the corresponding Connect serial task. If automatic tasks are enabled, choose the appropriate serial port when prompted on folder open.

Alternatively, from the repository root, run only the command matching the connected board:

```sh
bash scripts/deploy_device.sh controller /Volumes/CIRCUITPY
# OR, with the display board connected:
bash scripts/deploy_device.sh display /Volumes/CIRCUITPY
```

The guarded script checks `boot_out.txt` and the device role marker. For display deployments it also checks that the shared protocol copies match. Tests, logs, Git metadata and development settings are not deployed. The script copies firmware files; it does not erase unrelated files. Prefer this guarded script over the older unguarded controller deployment script.

## Controller operation

The controller starts in standby with motors inhibited. Resume using A0. During idle monitoring, a single A0 press requests standby and a double press requests full weighed feeding if enabled. During active operations a single press cancels and enters standby. The physical button is a software control, not an independent electrical emergency stop.

Serial commands (subject to enabled configuration and safety interlocks):

| Key | Action |
| --- | --- |
| L | Acquire fresh mass reading |
| Z | Zero scale |
| K | Calibrate with configured reference mass |
| M | Start mixer |
| W / A | Weighed water / flour dispensing |
| B | Full weighed feed |
| T | Timed feed test |
| J / U | Pump / auger prime |
| X | Cancel active or pending operation |
| R | Acknowledge eligible stopped dispensing fault after inspection; never restarts a motor |
| F / G | Mark manual feeding started / finished |
| P | Print fermentation profile |

`controller/config.py` defines sensor scheduling, calibration, motor limits and feeding options. Full automatic feeding is currently disabled (`FEEDING_ENABLED = False` in the reviewed software baseline). Do not enable it or change electrical thresholds until the assembled machine is characterized. On-demand scale acquisition is idle during ordinary monitoring; historical readings are not live dispensing feedback.

## Wireless telemetry

The controller broadcasts snapshots on ESP-NOW channel 6, normally every three seconds when scheduling permits. The remote reconstructs complete compatible snapshots and displays the latest reported fermentation and operating state. The remote source MAC is configured in `remote_display/config.py`; update it if the controller is replaced.

The following files must remain byte-identical across both firmware trees:

- `core/telemetry_protocol.py`
- `core/wireless_settings.py`

Check them from the repository root:

```sh
diff -u controller/core/telemetry_protocol.py remote_display/core/telemetry_protocol.py
diff -u controller/core/wireless_settings.py remote_display/core/wireless_settings.py
```

Telemetry pauses during certain sensor acquisitions, motor operations and recovery paths. The remote shows `TELEMETRY STALE` when no complete fresh snapshot arrives within eight seconds; `WAITING FOR MAIN` is normal before the first valid snapshot. The remote cannot guarantee live feeding progress or immediate safety warnings. Always inspect the main unit for operational and fault decisions.

## Regression tests and continuous integration

From the repository root:

```sh
(cd controller && python3 -m unittest discover -s tests)
(cd remote_display && python3 -m unittest discover -s tests)
```

The integrated software baseline has 288 controller and 27 remote-display desktop simulations. The suites exercise real firmware logic using simulated peripherals, clocks, and radio packets. They do not run on the physical ESP32s or establish real-time hardware performance or safety.

GitHub Actions (`.github/workflows/simulations.yml`) runs both suites independently with CPython 3.13 on pushes and pull requests, and checks the shared protocol copies. Review all three checks before merging. No hardware deployment is performed by CI.

## Current validation status

- Controller firmware: desktop regression baseline verified; an earlier on-demand scale build booted and acquired fresh readings on hardware. The final accumulated controller changes still require bench verification.
- Remote display: firmware deployment, TFT startup and `WAITING FOR MAIN` screen observed on hardware. Physical end-to-end ESP-NOW reception and recovery remain to be verified.
- Outstanding bench checks: sensor communication, actual TFT and button behavior, timing, memory usage and sustained runtime.
- Outstanding assembled-machine checks: weighing accuracy, motor current and shutdown reliability, dispensing accuracy, overflow detection thresholds and full feeding cycles. Software overflow interlocks do not by themselves detect a full jar.

## Contribution workflow

Keep one Git repository for both devices. Create feature branches from the integrated main branch, run both suites and the protocol comparison, and review changes in a pull request before merging. Use an annotated tag to identify a verified software baseline; distinguish it from a hardware-qualified release. Keep logs, local credentials, device markers and generated Python artifacts out of version control.
