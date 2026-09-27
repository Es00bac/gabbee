# Recovery and backup operations

See [installation](../README.md#qindaqt-dictation-watchdog).

## Bounded recovery

The watcher monitors dictation plus Audio1, Clipboard1, and Display1. It repairs
a missing resident service and verifies its D-Bus owner. Failed recovery or
recurrence within 60 seconds blocks further attempts. systemd is limited to two
starts per minute; the watcher never clears `start-limit-hit` to defeat it.
After manual repair, 60 continuous healthy seconds rearm that component.
If Gabbee is still alive and its portal dependencies have been replaced with
healthy new owners, one reconnect is allowed for that exact owner pair. This is
a new dependency-loss incident, not a repeat provider crash. Failed reconnects
against the same owner pair remain blocked; a missing/crashed provider never
bypasses its crash limit through this rule.
Stop the watchdog timer before intentionally stopping a monitored resident
service: this opt-in policy treats its absence as a fault.

No compositor, shell, application, or unsaved window is restarted. This is an
allowlist, not a monitor of every system service. API, network, and microphone
recognition failures are not automatically fixed. Dictation restarts are deferred
during recording, transcription, and delivery. Failed recovery audio stays on
disk; a provider restart clears its in-memory Retry/Undo history.

User drop-ins pin portals and these three resident services to the physical
desktop. To remove pinning, remove `90-gabbee-physical-session.conf` from the two
portal unit directories, `90-gabbee-recovery.conf` from the three resident unit
directories under `~/.config/systemd/user/`, remove
`$XDG_RUNTIME_DIR/gabbee-voice-watchdog/`, and reload the user manager.

## Maintenance incidents

Failures, approximate prior uptime, exit status, restart counts, and repair
results are queued under `~/.local/state/qindaqt-recovery/`. No raw journal
messages, environment values, credentials, recordings, clipboard contents, or
transcripts are collected. If qinda is unavailable, delivery waits locally.

- Master archive: `qinda:~/.local/state/qindaqt-recovery/reports/`.
- Agent inbox: `qinda:~/work_SPaC3/container-wm/ops/team/messages/desktop-recovery/`.
- Local recovery circuit state: `~/.local/state/qindaqt-recovery/circuits.json`.

This files work for later investigation; it does not launch unattended agents
or claim an incident has already been reviewed. Every report has an ID, making
delivery retries idempotent. Reports survive reboot and are kept on both hosts.

## Quiet-time GitHub backup

Run `sh scripts/install-recovery-backup.sh` from the master Gabbee checkout on
qinda. The user timer checks every 15 minutes, targeting 12 hours since the last
successful upload. It archives reports and all committed branches and tags from
every canonical `~/git/Qinda*.git` hub, plus the older component names
`container-wm`, `gabbee`, `qinda-patrol`, `screensaver-suite`, and `circuit-reef`,
in the private **Es00bac/QindaRecoveryBackup** repository. Local master history
lives in `~/git/QindaRecoveryBackup.git` and `~/work_SPaC3/QindaRecoveryBackup`.
The backup repository itself is excluded from source discovery to prevent a
recursive backup. New Qinda-named master hubs are discovered automatically.

Immutable tags `qinda-snapshots/<repository>/<object-id>` retain each unique
branch tip and annotated tag object. `source-manifests/<repository>.json` maps
original branch/tag names to their backed-up IDs. Manifest Git history retains
prior mappings. Previously uploaded objects survive source rebases and deletions;
no force pushes, deletions, or changes to source remotes occur. A failed source
upload does not block the other repositories. Per-repository receipts resume
interrupted cycles without retransferring completed snapshots, and the 12-hour
success stamp advances only when every source and the report archive succeed.
The old `sources/gabbee/*` backup branches remain available.

To restore, clone the private backup and create the original branches/tags from
the IDs in the chosen historical manifest using `git update-ref`. Commits and
their reachable Git objects are preserved. This covers committed master-hub
history, not uncommitted working-tree edits, unpushed worktree commits, external
Git LFS payloads, credentials, recordings, or unrelated repositories.

A 30-second observation window must stay below 20% CPU and 128 KiB/s combined
traffic on physical network interfaces. Known games, media players/recorders,
MPRIS playback, idle inhibitors, or 15%+ GPU use defer the job. Work runs with
idle I/O priority, nice 19, and a 20%-of-one-core CPU quota. During longer Git
operations, new playback/game activity, CPU pressure, or incoming traffic above
512 KiB/s cancels the operation safely. These are workstation signals, not
router-wide congestion measurements or a hard bandwidth cap. Continuous
activity may delay backup beyond 12 hours; the job never overrides these gates.

GitHub credentials stay in qinda's keyring. A helper restricted to the backup
repository supplies them directly to Git; the repository's private visibility
is checked before upload. A failed/partial push never advances the success stamp.

```sh
systemctl --user status qinda-recovery-backup.timer
journalctl --user -u qinda-recovery-backup.service
stat ~/.local/state/qindaqt-recovery/github-last-success
```

Stop scheduling with `systemctl --user disable --now qinda-recovery-backup.timer`.
The already stored local and GitHub backups remain intact.
