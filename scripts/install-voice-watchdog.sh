#!/bin/sh
set -eu
repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
install -Dm644 "$repo/src/gabbee/voice_watchdog.py" "$HOME/.local/lib/gabbee/voice_watchdog.py"
for module in desktop_recovery recovery_reports; do
    install -Dm644 "$repo/src/gabbee/$module.py" "$HOME/.local/lib/gabbee/$module.py"
done
for unit in gabbee-voice-watchdog.service gabbee-voice-watchdog.timer; do
    install -Dm644 "$repo/share/systemd/user/$unit" "$HOME/.config/systemd/user/$unit"
done
for unit in qindaqt-audio-service.service qindaqt-clipboard-host.service qindaqt-display-service.service \
    qindaqt-network-service.service qindaqt-bluetooth-service.service \
    qindaqt-power-service.service xdg-desktop-portal-qindaqt.service; do
    install -Dm644 "$repo/share/systemd/user/desktop-recovery.conf" \
        "$HOME/.config/systemd/user/$unit.d/90-gabbee-recovery.conf"
done
for unit in xdg-desktop-portal.service plasma-xdg-desktop-portal-kde.service; do
    install -Dm644 "$repo/share/systemd/user/$unit.d/90-gabbee-physical-session.conf" \
        "$HOME/.config/systemd/user/$unit.d/90-gabbee-physical-session.conf"
done
systemctl --user daemon-reload
systemctl --user enable --now gabbee-voice-watchdog.timer
systemctl --user start gabbee-voice-watchdog.service
