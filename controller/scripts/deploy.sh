
#!/bin/bash

set -e

TARGET="/Volumes/CIRCUITPY"

cd "$(dirname "$0")/.."

# Verify that the ESP32 is connected
if [ ! -f "$TARGET/boot_out.txt" ]; then
    echo "ERROR: CIRCUITPY drive not found."
    exit 1
fi

echo "Deploying to ESP32..."

# Copy files recursively, skipping unchanged files
copy_item() {

    local source="$1"
    local destination="$2"
    local child

    if [ -d "$source" ]; then

        mkdir -p "$destination"

        for child in "$source"/*; do

            [ -e "$child" ] || continue

            case "$(basename "$child")" in
                __pycache__|*.pyc)
                    continue
                    ;;
            esac

            copy_item "$child" \
                "$destination/$(basename "$child")"

        done

    elif [ -f "$source" ]; then

        if [ -d "$destination" ]; then
            echo "ERROR: Unexpected directory: $destination"
            exit 1
        fi

        if ! cmp -s "$source" "$destination"; then

            cp -X "$source" "$destination"
            echo "Updated: $source"

        fi

    fi
}

# Deploy application files and libraries
for item in \
    lib \
    controllers \
    core \
    services \
    hardware.py \
    config.py \
    main.py \
    code.py
do

    if [ -e "$item" ]; then
        copy_item "$item" "$TARGET/$item"
    fi

done

# Flush pending filesystem writes
sync

echo "Deployment complete."
