# Recovery and backup operations

See [installation](../README.md#qindaqt-dictation-watchdog).

## Bounded recovery

The watcher monitors dictation plus Audio1, Clipboard1, Display1, Network1,
Bluetooth1, Power1, and the QindaQt appearance portal. It repairs a missing
resident service and verifies its D-Bus owner. Settings1 (including appearance
preferences) is D-Bus activated without a systemd unit: a missing owner triggers
one `StartServiceByName`, followed by owner verification. Healthy owners are
never restarted and no settings, credentials, or clipboard values are read.
This detects missing owners and systemd restarts; it does not diagnose a hung
owner or repair a malfunctioning kernel, NetworkManager, or BlueZ daemon. Failed recovery or
recurrence within 60 seconds blocks further attempts. systemd is limited to two
starts per minute; the watcher never clears `start-limit-hit` to defeat it.
After manual repair, 60 continuous healthy seconds rearm that component.
If Gabbee is still alive and its portal dependencies have been replaced with
healthy new owners, one reconnect is allowed for that exact owner pair. This is
a new dependency-loss incident, not a repeat provider crash. Failed reconnects
against the same owner pair remain blocked; a missing/crashed provider never
bypasses its crash limit through this rule.
For the native backend, the provider's shortcut Session must exist on both
the frontend and the current backend owner. A frontend object alone can outlive
native shortcut authority loss and hid an unusable binding during the
October 17 audit. The probe uses public portal Session paths and verifies owner stability;
it does not inspect private native binding identifiers or start a recording.
Stop the watchdog timer before intentionally stopping a monitored resident
service: this opt-in policy treats its absence as a fault.

Gabbee re-creates its shortcut Session itself when the portal ends it: on
`org.freedesktop.portal.Session.Closed` for its own Session, and when the
`org.freedesktop.portal.Desktop` owner changes (a frontend restart takes every
Session with it). Only Session creation is retried, after 1, 2, 5, 10 and 30
seconds and then once a minute. A bind the user declined or that failed is
never re-asked, so a refused prompt cannot loop. Each binding uses a private
bus connection and closes it when it stops. As a result, a rebind after a
shortcut change in Settings gets a fresh Session path instead of colliding with
the old Session, and the portal releases the old keys. The session token stays
pinned. On QindaQt the desktop also no longer ends shortcut Sessions when the
screen locks, and it remembers an approved shortcut set (QindaQt ADR-0446).
The watchdog therefore remains a backstop for a crashed portal backend, which
nothing announces to the client.

No compositor, shell, application, or unsaved window is restarted. This is an
allowlist, not a monitor of every system service. API, network, and microphone
recognition failures are not automatically fixed. Dictation restarts are deferred
during recording, transcription, and delivery. Failed recovery audio stays on
disk; a provider restart clears its in-memory Retry/Undo history.

The physical QindaQt supervisor publishes activation variables to the user
manager before starting resident services; private supervisors cannot change
that environment. The watcher restores that same physical environment before
repair. Drop-ins inherit it rather than pinning runtime files: stale files from
an earlier login would override the new session's display/bus and break login.
The physical parent executable selects one portal pair: `qindaqt-kwin --drm`
uses `org.freedesktop.impl.portal.desktop.qindaqt` and restarts only
`xdg-desktop-portal-qindaqt.service` plus `xdg-desktop-portal.service`; stock
`kwin_wayland --drm` preserves the KDE owner and its existing backend/frontend
units. Virtual or multiple physical desktops remain ineligible. A missing or
failed native backend never falls back to KDE. The private compositor selection
marker is not copied to the activation environment or incident records.
The native portal protects its process environment from same-user reads. When
that read is denied, the watcher verifies that the portal's D-Bus owner PID is
the exact `MainPID` of `xdg-desktop-portal-qindaqt.service`; readable portal
environments must still match the physical display.

The KDE portal alone retains its static `XDG_CURRENT_DESKTOP=KDE` compatibility
identity. Update both hosts through the overlay, including drop-ins and a user
manager reload. When migrating a prior source-script install, replace only its
known `90-gabbee-physical-session.conf` and `90-gabbee-recovery.conf` files after
checking for local edits; unrelated user overrides must remain untouched.
Remove obsolete `$XDG_RUNTIME_DIR/gabbee-voice-watchdog/{desktop,kde}.env` files.

Since package revision r7 (2026-10-16 stability round), Gabbee no longer ships
`90-gabbee-recovery.conf`. QindaQt services keep their own `Restart=` and
`StartLimit*=` policy, because the former `StartLimitBurst=2` per 60 seconds
could leave a desktop service dead until the next login. The watcher now checks
every 30 seconds instead of every 10, which cuts process churn. It still reports
and repairs failed units.

The packaged timer is linked under `/usr/lib/systemd/user/timers.target.wants`
for every user. `systemctl --user is-enabled` may say disabled even with this
vendor link; inspect the timer's dependency and active state as well. The source
installer remains available for unpackaged installations. The settings GUI,
compositor, notification host, and shell remain outside this watcher's restart
scope; the session supervisor separately owns shell/optional-child recovery.

## Maintenance incidents

Failures, approximate prior uptime, exit status, restart counts, and repair
results are queued under `~/.local/state/qindaqt-recovery/`. No raw journal
messages, environment values, credentials, recordings, clipboard contents, or
transcripts are collected. If qinda is unavailable, delivery waits locally. On qinda itself, the identical
metadata-only inbox writer runs locally; loopback SSH credentials are unnecessary.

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
