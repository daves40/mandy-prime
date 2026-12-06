#!/bin/bash
# Explicit, role-checked deployment for the two VS Code workspaces.
set -euo pipefail
role="${1:?Specify controller or display}"
target="${2:?Specify the CIRCUITPY drive path}"
root="$(cd "$(dirname "$0")/.." && pwd)"
case "$role" in controller|display) ;; *) echo 'Invalid device role'; exit 1;; esac
if [ "$role" = display ] && [ ! -f "$root/remote_display/code.py" ]; then
    echo 'Display firmware has not been created yet. Nothing copied.'; exit 1
fi
if [ ! -f "$target/boot_out.txt" ]; then
    echo 'Target is not a detected CircuitPython drive. Nothing copied.'; exit 1
fi
if [ ! -f "$target/.mandy-device" ] || [ "$(cat "$target/.mandy-device")" != "$role" ]; then
    echo "Target lacks the matching .mandy-device role marker ($role). Nothing copied."
    echo 'Identify the board physically before assigning a role. See remote_display/README.md.'
    exit 1
fi
export COPYFILE_DISABLE=1
copy_item() {
    local source="$1" destination="$2" child
    if [ -d "$source" ]; then
        mkdir -p "$destination"
        for child in "$source"/*; do
            [ -e "$child" ] || continue
            case "$(basename "$child")" in __pycache__|*.pyc) continue;; esac
            copy_item "$child" "$destination/$(basename "$child")"
        done
    elif [ -f "$source" ]; then
        if [ -d "$destination" ]; then echo "Unexpected directory: $destination"; exit 1; fi
        if ! cmp -s "$source" "$destination"; then
            cp "$source" "$destination"
            echo "Updated: $destination"
        fi
    fi
}
if [ "$role" = controller ]; then
    for item in lib controllers core services hardware.py config.py main.py code.py; do
        copy_item "$root/controller/$item" "$target/$item"
    done
else
    # The display has its own firmware tree. Refuse incompatible protocol copies.
    for item in telemetry_protocol.py wireless_settings.py; do
        if ! cmp -s "$root/controller/core/$item" "$root/remote_display/core/$item"; then
            echo "Shared protocol mismatch: $item. Nothing copied."; exit 1
        fi
    done
    for item in core lib config.py receiver.py display.py main.py code.py; do
        copy_item "$root/remote_display/$item" "$target/$item"
    done
fi
sync
echo "Deployment complete: $role -> $target"
