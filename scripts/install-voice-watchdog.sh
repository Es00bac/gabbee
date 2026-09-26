#!/bin/sh
set -eu
repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
install -Dm644 "$repo/src/gabbee/voice_watchdog.py" "$HOME/.local/lib/gabbee/voice_watchdog.py"
for unit in gabbee-voice-watchdog.service gabbee-voice-watchdog.timer; do
    install -Dm644 "$repo/share/systemd/user/$unit" "$HOME/.config/systemd/user/$unit"
done
systemctl --user daemon-reload
systemctl --user enable --now gabbee-voice-watchdog.timer
systemctl --user start gabbee-voice-watchdog.service
