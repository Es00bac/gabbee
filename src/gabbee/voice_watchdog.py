"""Repair QindaQt's dictation transport without recording or reading transcripts.

Runs once from a user timer. Only a physical KWin session is authoritative;
private screenshot desktops must never supply the user manager environment.
This file is deliberately stdlib-only so a broken GUI stack cannot disable it.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import signal
import subprocess
import time

try:
    from .recovery_reports import RecoveryReports
    from .desktop_recovery import check_desktop_services, check_settings_service
except ImportError:
    from recovery_reports import RecoveryReports
    from desktop_recovery import check_desktop_services, check_settings_service

VOICE = "org.qindaqt.Voice1"
PORTAL = "org.freedesktop.portal.Desktop"
BACKEND = "org.freedesktop.impl.portal.desktop.kde"
UNITS = ("plasma-xdg-desktop-portal-kde.service", "xdg-desktop-portal.service")
NATIVE_BACKEND = "org.freedesktop.impl.portal.desktop.qindaqt"
NATIVE_UNITS = ("xdg-desktop-portal-qindaqt.service", "xdg-desktop-portal.service")
COMPOSITOR_KEY = "_gabbee_compositor"
SESSION_KEY = "_gabbee_physical_session"
ENV_KEYS = ("DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP")


def process_environment(pid: int) -> dict[str, str]:
    return dict(item.decode().split("=", 1)
                for item in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
                if b"=" in item)


def process_arguments(pid: int) -> list[str]:
    return [s.decode() for s in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if s]


def process_parent_and_birth(pid: int) -> tuple[int, str]:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(") ", 1)[1].split()
    return int(fields[1]), fields[19]


def desktop_environment() -> dict[str, str] | None:
    candidates = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            if (proc / "comm").read_text().strip() != "qindaqt-session":
                continue
            fields = (proc / "stat").read_text().rsplit(") ", 1)[1].split()
            parent = int(fields[1])
            args = process_arguments(parent)
            if Path(args[0]).name not in ("qindaqt-kwin", "kwin_wayland") or "--drm" not in args or "--virtual" in args:
                continue
            source = process_environment(int(proc.name))
            if not all(source.get(k) for k in ("DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR")):
                continue
            # AGENT-CONTRACT: bind recovery to the proven physical parent, not
            # XDG labels or whichever portal happens to be running. This private
            # selection marker is stripped before any environment is published.
            # AGENT-GUARD: a replacement login can reuse the same DISPLAY and
            # WAYLAND_DISPLAY; the process birth identifies its new portal
            # generation without publishing this marker to activated services.
            birth = fields[19] if len(fields) > 19 else str(proc.stat().st_mtime_ns)
            candidates.append({**{k: source.get(k, "") for k in ENV_KEYS},
                               COMPOSITOR_KEY: Path(args[0]).name,
                               SESSION_KEY: f"{proc.name}:{birth}"})
        except (OSError, ValueError, IndexError):
            continue
    # Refuse to choose between multiple physical desktops belonging to one user.
    return candidates[0] if len(candidates) == 1 else None


class Watchdog:
    def __init__(self, desktop: dict[str, str]):
        native = desktop.get(COMPOSITOR_KEY) == "qindaqt-kwin"
        self.backend = NATIVE_BACKEND if native else BACKEND
        self.units = NATIVE_UNITS if native else UNITS
        self.desktop = {k: desktop[k] for k in ENV_KEYS if k in desktop}
        self.session_generation = desktop.get(SESSION_KEY, "")
        self.env = dict(os.environ, **self.desktop)
        self.state_path = Path(desktop["XDG_RUNTIME_DIR"]) / "gabbee-voice-watchdog.json"
        self.reports = RecoveryReports()

    def run(self, *args: str, timeout: int = 8, check: bool = True) -> str:
        result = subprocess.run(args, env=self.env, capture_output=True, text=True, timeout=timeout)
        if check and result.returncode:
            # No command output: D-Bus replies may include private dictation.
            operation = args[8] if args[0] == "busctl" and len(args) > 8 and args[4] == "call" else " ".join(args[:3])
            raise RuntimeError(f"{operation} failed (exit {result.returncode})")
        return result.stdout if result.returncode == 0 else ""

    def call(self, name: str, path: str, interface: str, method: str, *args: str):
        raw = self.run("busctl", "--user", "--timeout=4", "--json=short", "call",
                       name, path, interface, method, *args)
        return json.loads(raw)["data"][0]

    def bus_call(self, method: str, name: str):
        return self.call("org.freedesktop.DBus", "/org/freedesktop/DBus",
                         "org.freedesktop.DBus", method, "s", name)

    def owner(self, name: str) -> str:
        try:
            return self.bus_call("GetNameOwner", name)
        except RuntimeError:
            return ""

    def snapshot(self) -> dict:
        data = self.call(VOICE, "/org/qindaqt/Voice1", VOICE, "GetSnapshot")
        # Keep only operational fields. Never persist/log transcript contents.
        return {k: data[k]["data"] for k in ("state", "enabled", "reasonCode")}

    def display_snapshot_responds(self) -> bool:
        # AGENT-GUARD: discard the complete Display1 reply. Recovery needs only
        # proof that the application-thread method answers; Peer.Ping can still
        # succeed while GetSnapshot is stuck and Settings cannot connect.
        try:
            result = subprocess.run(
                ("busctl", "--user", "--timeout=3", "call", "org.qindaqt.Display1",
                 "/org/qindaqt/Display1", "org.qindaqt.Display1", "GetSnapshot"),
                env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=4)
            return result.returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    def restore_environment(self) -> None:
        current = dict(line.split("=", 1) for line in
                       self.run("systemctl", "--user", "show-environment").splitlines() if "=" in line)
        if any(current.get(k) != v for k, v in self.desktop.items()):
            self.run("dbus-update-activation-environment", "--systemd", *ENV_KEYS)
            print("Restored activation environment to the physical desktop.", flush=True)

    def portal_on_desktop(self, owner: str) -> bool:
        if not owner:
            return False
        pid = self.bus_call("GetConnectionUnixProcessID", owner)
        try:
            env = process_environment(pid)
        except PermissionError:
            if self.backend != NATIVE_BACKEND:
                raise
            # AGENT-CONTRACT: the native portal intentionally blocks /proc
            # environ reads. The physical session now starts the backend as
            # its direct child; accept only that proven generation or the
            # exact systemd MainPID used by older session compositions.
            if self.native_session_portal(pid):
                return True
            main_pid = self.run("systemctl", "--user", "show", "--property=MainPID",
                                "--value", "xdg-desktop-portal-qindaqt.service")
            return main_pid.strip() == str(pid)
        return all(env.get(k, "") == self.desktop[k] for k in ("DISPLAY", "WAYLAND_DISPLAY"))

    def native_session_portal(self, pid: int) -> bool:
        if not self.session_generation:
            return False
        try:
            session_pid_text, birth = self.session_generation.split(":", 1)
            session_pid = int(session_pid_text)
            if (Path(f"/proc/{pid}").stat().st_uid != os.getuid() or
                    Path(f"/proc/{session_pid}").stat().st_uid != os.getuid() or
                    Path(process_arguments(pid)[0]).name != "xdg-desktop-portal-qindaqt"):
                return False
            parent, _ = process_parent_and_birth(pid)
            _, current_birth = process_parent_and_birth(session_pid)
            return parent == session_pid and current_birth == birth
        except (OSError, ValueError, IndexError):
            return False

    def native_session_owner(self, owner: str) -> bool:
        if self.backend != NATIVE_BACKEND or not owner:
            return False
        try:
            return self.native_session_portal(self.bus_call("GetConnectionUnixProcessID", owner))
        except (OSError, RuntimeError, ValueError):
            return False

    def shortcut_session_present(self, voice_owner: str) -> bool:
        pid = self.bus_call("GetConnectionUnixProcessID", voice_owner)
        paths = self.run("busctl", "--user", "--timeout=4", "tree", "--list", PORTAL)
        # AGENT-GUARD: the frontend can retain its Session after the native
        # backend retires the corresponding shortcut session on authority
        # loss. Require that same public Session path on both ends; frontend
        # presence alone falsely rearmed recovery after the October 17 reboot.
        native_owner = self.owner(self.backend) if self.backend == NATIVE_BACKEND else ""
        native_paths = set(self.run("busctl", "--user", "--timeout=4", "tree", "--list",
                                    native_owner).splitlines()) if native_owner else set()
        for path in paths.splitlines():
            if path.endswith("/gabbee_session_shortcuts"):
                sender = ":" + path.split("/")[-2].replace("_", ".")
                if self.bus_call("GetConnectionUnixProcessID", sender) == pid:
                    if self.backend != NATIVE_BACKEND:
                        return True
                    if path in native_paths and self.owner(self.backend) == native_owner:
                        return True
        return False

    def load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {}

    def save_state(self, state: dict) -> None:
        temp = self.state_path.with_suffix(".tmp")
        temp.write_text(json.dumps(state))
        temp.chmod(0o600)
        temp.replace(self.state_path)

    def restart_voice(self, owner: str) -> bool:
        # Recheck immediately before SIGTERM. Never interrupt capture/delivery
        # or an explicitly disabled provider. Error is quiescent; Gabbee leaves
        # failed recordings on disk at shutdown. Never retry/type them here.
        snap = self.snapshot()
        if snap["state"] not in (1, 6) or not snap["enabled"] or self.owner(VOICE) != owner:
            return False
        pid = self.bus_call("GetConnectionUnixProcessID", owner)
        if not any(Path(arg).name == "gabbee-service" for arg in process_arguments(pid)):
            raise RuntimeError("Voice owner is not gabbee-service; left untouched")
        # pidfd avoids signalling a reused PID. There is deliberately no SIGKILL.
        fd = os.pidfd_open(pid)
        try:
            if self.owner(VOICE) != owner:
                return False
            signal.pidfd_send_signal(fd, signal.SIGTERM)
        finally:
            os.close(fd)
        for _ in range(25):
            if self.owner(VOICE) != owner:
                self.snapshot()  # D-Bus activation starts exactly one provider.
                print("Reconnected inactive Gabbee to the dictation shortcuts.", flush=True)
                return True
            time.sleep(0.1)
        raise RuntimeError("Gabbee did not exit gracefully; no forced termination")

    def check(self) -> None:
        self.restore_environment()
        previous = self.load_state()
        voice = self.owner(VOICE)
        snap = self.snapshot() if voice else None
        if snap and not snap["enabled"]:
            return
        peers = [self.owner(PORTAL), self.owner(self.backend)]
        changed = bool(previous.get("voice") == voice and previous.get("peers") != peers)
        session_changed = bool(self.session_generation and
                               previous.get("session_generation") != self.session_generation)
        prior_peers = previous.get("peers") or []
        # A fresh login may already own a protected native backend and a new
        # frontend. Restart only peers that survived the previous generation
        # or are actually missing/misdirected; never collide with its child.
        current_native_backend = self.native_session_owner(peers[1])
        repair_units = [unit for index, unit in enumerate(self.units)
                        if (not self.portal_on_desktop(peers[1 - index]) or
                            (session_changed and len(prior_peers) > 1 - index and
                             prior_peers[1 - index] == peers[1 - index] and
                             not (index == 0 and current_native_backend)))]
        repair_portals = bool(repair_units)
        needs_rebind = changed or repair_portals or not voice
        if not needs_rebind:
            needs_rebind = not self.shortcut_session_present(voice)
        # Persist no new peer identities while busy: the repair must remain
        # pending after the utterance finishes. Cooldown bounds crash loops.
        if needs_rebind and snap and snap["state"] not in (1, 6):
            return
        if needs_rebind and not session_changed and time.time() - previous.get("last_repair", 0) < 30:
            return
        if needs_rebind:
            # AGENT-CONTRACT: a new physical login clears only a previous
            # dictation transport pause, then receives one bounded recovery
            # attempt from RecoveryReports. An old portal process with the
            # same display name must not count as this login's backend.
            generation = (self.session_generation if session_changed else
                          "|".join(peers) if voice and changed and not repair_portals else None)
            if not self.reports.begin("dictation", {"voice_present": bool(voice),
                    "portal_missing_or_misdirected": repair_portals, "portal_owner_changed": changed},
                    dependency_generation=generation):
                return
            previous["last_repair"] = time.time()
            self.save_state(previous)
        if repair_portals:
            # reset-failed returns nonzero for an already unloaded unit. That
            # is not a reason to skip the start that would load it again.
            for unit in repair_units:
                self.run("systemctl", "--user", "reset-failed", unit, check=False)
            self.run("systemctl", "--user", "restart", *repair_units, timeout=35)
            print("Restored desktop portal services.", flush=True)
        if needs_rebind:
            if voice:
                if not self.restart_voice(voice):
                    return
            else:
                self.snapshot()
                print("Activated missing dictation provider.", flush=True)
            time.sleep(1)  # Allow asynchronous shortcut registration to settle.
            voice = self.owner(VOICE)
            peers = [self.owner(PORTAL), self.owner(self.backend)]
            if not self.shortcut_session_present(voice):
                raise RuntimeError("Dictation shortcut session is not ready")
            self.reports.finish("dictation", True, {"shortcut_session_verified": True})
        else:
            self.reports.healthy("dictation")
        self.save_state({"voice": voice, "peers": peers,
                         "session_generation": self.session_generation,
                         "last_repair": previous.get("last_repair", 0)})


def main() -> int:
    desktop = desktop_environment()
    if desktop is None:
        # Remove obsolete generated pins left by pre-manager-environment builds.
        directory = Path(f"/run/user/{os.getuid()}/gabbee-voice-watchdog")
        for name in ("desktop.env", "kde.env"):
            (directory / name).unlink(missing_ok=True)
        return 0  # No physical QindaQt login; never activate a background desktop.
    watchdog = Watchdog(desktop)
    result = 0
    try:
        watchdog.check()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print(f"Dictation watchdog: {detail}; will retry. "
              "Provider output withheld for privacy.", flush=True)
        watchdog.reports.fail_pending(type(exc).__name__)
        result = 1
    try:
        check_desktop_services(watchdog, watchdog.reports)
        check_settings_service(watchdog, watchdog.reports)
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        watchdog.reports.fail_pending(type(exc).__name__)
        result = 1
    watchdog.reports.deliver_one()
    return result


if __name__ == "__main__":
    raise SystemExit(main())
