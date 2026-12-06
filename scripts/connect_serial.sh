#!/bin/bash
set -euo pipefail
role="${1:?Specify controller or display}"
workspace="${2:?Specify workspace directory}"
case "$role" in controller|display) ;; *) echo 'Invalid device role'; exit 1;; esac
command -v tio >/dev/null || { echo 'tio is not installed. Install it before connecting serial.'; exit 1; }
shopt -s nullglob
ports=(/dev/cu.usbmodem* /dev/cu.usbserial*)
if [ "${#ports[@]}" -eq 0 ]; then
    echo 'No USB serial ports found. Connect the intended ESP32 and try again.'; exit 1
fi
printf 'Select the USB serial port for the %s ESP32:\n' "$role"
for ((i=0;i<${#ports[@]};i++)); do printf '%d) %s\n' "$((i+1))" "${ports[i]}"; done
read -r -p 'Port number (or q to cancel): ' answer
case "$answer" in q|Q) exit 0;; esac
if ! [[ "$answer" =~ ^[1-9][0-9]{0,3}$ ]] || [ "$answer" -gt "${#ports[@]}" ]; then
    echo 'Invalid selection.'; exit 1
fi
mkdir -p "$workspace/data"
if [ "$role" = controller ]; then prefix=fermentation; else prefix=display; fi
exec tio -b 115200 --log --log-file "$workspace/data/${prefix}_$(date +%Y%m%d_%H%M%S).csv" "${ports[answer-1]}"
