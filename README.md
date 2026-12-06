# Mandy Prime firmware

Open `controller/` or `remote_display/` separately in VS Code. Each has its own firmware tree and test suite. Git remains at this repository root. The `.code-workspace` files are optional shortcuts.

Controller: `cd controller && python3 -m unittest discover -s tests` (from repository root).

Remote display: `cd remote_display && python3 -m unittest discover -s tests` (from repository root). The display receiver application is not yet available; do not deploy the controller firmware to the display.

The two protocol and wireless settings files are identical in both directories; keep both copies synchronized. Guarded deployment via the existing optional VS Code tasks requires a physical device role marker.
