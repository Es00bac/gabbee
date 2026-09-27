#!/bin/sh
set -eu
test "$(hostname -s)" = qinda || { echo 'Install the master backup job on qinda.' >&2; exit 1; }
repo=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
for module in recovery_backup backup_activity backup_sources; do
    install -Dm644 "$repo/src/gabbee/$module.py" "$HOME/.local/lib/gabbee/$module.py"
done
install -Dm700 "$repo/scripts/git-credential-qinda-backup" "$HOME/.local/lib/gabbee/git-credential-qinda-backup"
for unit in qinda-recovery-backup.service qinda-recovery-backup.timer; do
    install -Dm644 "$repo/share/systemd/user/$unit" "$HOME/.config/systemd/user/$unit"
done
systemctl --user daemon-reload
systemctl --user enable --now qinda-recovery-backup.timer
