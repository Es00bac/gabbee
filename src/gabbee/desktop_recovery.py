"""Bounded recovery of resident desktop services; no compositor/session kills."""
from __future__ import annotations

import json
from pathlib import Path
import time
import subprocess

try:
    from .recovery_reports import write_json
except ImportError:  # Standalone copy installed beside voice_watchdog.py.
    from recovery_reports import write_json


SERVICES = {
    "qindaqt-audio-service.service": "org.qindaqt.Audio1",
    "qindaqt-clipboard-host.service": "org.qindaqt.Clipboard1",
    "qindaqt-display-service.service": "org.qindaqt.Display1",
    "qindaqt-network-service.service": "org.qindaqt.Network1",
    "qindaqt-bluetooth-service.service": "org.qindaqt.Bluetooth1",
    "qindaqt-power-service.service": "org.qindaqt.Power1",
    "xdg-desktop-portal-qindaqt.service": "org.freedesktop.impl.portal.desktop.qindaqt",
}
DISPLAY_UNIT = "qindaqt-display-service.service"
FIELDS = ("LoadState", "ActiveState", "SubState", "Result", "NRestarts",
          "ExecMainStatus", "InvocationID", "ExecMainStartTimestampMonotonic")


def inspect_unit(watchdog, unit: str) -> dict:
    raw = watchdog.run("systemctl", "--user", "show", unit,
                       "--property=" + ",".join(FIELDS))
    data = dict(line.split("=", 1) for line in raw.splitlines() if "=" in line)
    return {k: data.get(k, "") for k in FIELDS}


def check_desktop_services(watchdog, reports) -> None:
    path = reports.root / "observations.json"
    try:
        observed = json.loads(path.read_text())
    except (OSError, ValueError):
        observed = {}
    for unit, name in SERVICES.items():
        try:
            current = dict(inspect_unit(watchdog, unit))
            if current["LoadState"] in ("not-found", "masked", ""):
                continue
            previous = observed.get(unit, {})
            owner = watchdog.owner(name)
            probe_failures = 0
            if unit == DISPLAY_UNIT and owner:
                # AGENT-GUARD: an owned Display1 name and Peer.Ping can remain
                # live when its Settings snapshot method stalls. Require two
                # misses from one systemd invocation before bounded recovery.
                if not watchdog.display_snapshot_responds():
                    prior = (int(previous.get("snapshot_probe_failures") or 0)
                             if previous.get("InvocationID") == current.get("InvocationID") else 0)
                    probe_failures = min(2, prior + 1)
                current["snapshot_probe_failures"] = probe_failures
            if not owner or probe_failures:
                reports.unhealthy(unit)
            # Observe systemd's own fast recovery, even if it happened between
            # polls. No raw journals are included in maintenance reports.
            restarts = int(current["NRestarts"] or 0)
            if restarts > int(previous.get("NRestarts") or 0):
                # A recovered owner does not erase the interruption between
                # polls; the next continuous-health minute starts here.
                reports.unhealthy(unit)
                reports.report(unit, "systemd automatic restart observed",
                               {"current": current, "previous": previous})
            if owner and not probe_failures:
                reports.healthy(unit)
            elif probe_failures == 1:
                pass  # A transient topology operation is not a hung service.
            elif current["ActiveState"] not in ("activating", "deactivating"):
                evidence = {"current": current, "previous": previous}
                start = int(previous.get("ExecMainStartTimestampMonotonic") or 0)
                if start:
                    evidence["previous_uptime_seconds_approx"] = max(0, round(time.monotonic() - start / 1_000_000))
                # A start-limit hit already means systemd exhausted its bounded
                # attempt. Never clear it and accidentally defeat the limit.
                if current["Result"] == "start-limit-hit":
                    if not reports.states.get(unit, {}).get("blocked"):
                        reports.finish(unit, False, evidence)
                elif reports.begin(unit, evidence):
                    try:
                        watchdog.run("systemctl", "--user", "reset-failed", unit, check=False)
                        watchdog.run("systemctl", "--user", "restart", unit, timeout=25)
                        # Type=exec starts can return before the D-Bus name.
                        for _ in range(10):
                            if watchdog.owner(name):
                                break
                            time.sleep(.2)
                        success = bool(watchdog.owner(name))
                        if success and unit == DISPLAY_UNIT:
                            success = watchdog.display_snapshot_responds()
                        reports.finish(unit, success, {"current": inspect_unit(watchdog, unit)})
                    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                        reports.finish(unit, False, {"error_type": type(exc).__name__})
            observed[unit] = current
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired):
            # One component's failed probe must not stop the remaining checks.
            continue
    write_json(path, observed)


def check_settings_service(watchdog, reports) -> None:
    """Settings1 uses D-Bus activation, not a systemd unit or a GUI process.

    Never restart a live owner or read settings content. Reacquiring the name
    lets existing typed clients rebuild their snapshots without replaying edits.
    """
    name = "org.qindaqt.Settings1"
    if watchdog.owner(name):
        reports.healthy(name)
        return
    reports.unhealthy(name)
    if not reports.begin(name, {"owner_present": False}):
        return
    try:
        watchdog.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                      "org.freedesktop.DBus", "StartServiceByName", "su", name, "0")
        reports.finish(name, bool(watchdog.owner(name)), {})
    except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as exc:
        reports.finish(name, False, {"error_type": type(exc).__name__})
