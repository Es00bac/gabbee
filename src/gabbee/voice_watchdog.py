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

VOICE = "org.qindaqt.Voice1"
PORTAL = "org.freedesktop.portal.Desktop"
BACKEND = "org.freedesktop.impl.portal.desktop.kde"
UNITS = ("plasma-xdg-desktop-portal-kde.service", "xdg-desktop-portal.service")
ENV_KEYS = ("DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "WAYLAND_DISPLAY",
            "XDG_RUNTIME_DIR", "XDG_CURRENT_DESKTOP", "XDG_SESSION_DESKTOP")


def process_environment(pid: int) -> dict[str, str]:
    return dict(item.decode().split("=", 1)
                for item in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
                if b"=" in item)


def process_arguments(pid: int) -> list[str]:
    return [s.decode() for s in Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0") if s]


def desktop_environment() -> dict[str, str] | None:
    candidates = []
    for proc in Path("/proc").glob("[0-9]*"):
        try:
            if proc.stat().st_uid != os.getuid():
                continue
            if (proc / "comm").read_text().strip() != "qindaqt-session":
                continue
            parent = int((proc / "stat").read_text().rsplit(") ", 1)[1].split()[1])
            args = process_arguments(parent)
            if Path(args[0]).name != "kwin_wayland" or "--drm" not in args or "--virtual" in args:
                continue
            source = process_environment(int(proc.name))
            if not all(source.get(k) for k in ("DBUS_SESSION_BUS_ADDRESS", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR")):
                continue
            candidates.append({k: source.get(k, "") for k in ENV_KEYS})
        except (OSError, ValueError, IndexError):
            continue
    # Refuse to choose between multiple physical desktops belonging to one user.
    return candidates[0] if len(candidates) == 1 else None


class Watchdog:
    def __init__(self, desktop: dict[str, str]):
        self.desktop = desktop
        self.env = dict(os.environ, **desktop)
        self.state_path = Path(desktop["XDG_RUNTIME_DIR"]) / "gabbee-voice-watchdog.json"

    def run(self, *args: str, timeout: int = 8, check: bool = True) -> str:
        result = subprocess.run(args, env=self.env, capture_output=True, text=True, timeout=timeout)
        if check and result.returncode:
            # No command output: D-Bus replies may include private dictation.
            operation = args[8] if args[0] == "busctl" and len(args) > 8 and args[4] == "call" else args[0]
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
        env = process_environment(pid)
        return all(env.get(k, "") == self.desktop[k] for k in ("DISPLAY", "WAYLAND_DISPLAY"))

    def shortcut_session_present(self, voice_owner: str) -> bool:
        pid = self.bus_call("GetConnectionUnixProcessID", voice_owner)
        paths = self.run("busctl", "--user", "--timeout=4", "tree", "--list", PORTAL)
        for path in paths.splitlines():
            if path.endswith("/gabbee_session_shortcuts"):
                sender = ":" + path.split("/")[-2].replace("_", ".")
                if self.bus_call("GetConnectionUnixProcessID", sender) == pid:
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
        peers = [self.owner(PORTAL), self.owner(BACKEND)]
        changed = bool(previous.get("voice") == voice and previous.get("peers") != peers)
        repair_portals = not all(self.portal_on_desktop(peer) for peer in peers)
        needs_rebind = changed or repair_portals or not voice
        if not needs_rebind:
            needs_rebind = not self.shortcut_session_present(voice)
        # Persist no new peer identities while busy: the repair must remain
        # pending after the utterance finishes. Cooldown bounds crash loops.
        if needs_rebind and snap and snap["state"] not in (1, 6):
            return
        if needs_rebind and time.time() - previous.get("last_repair", 0) < 30:
            return
        if needs_rebind:
            previous["last_repair"] = time.time()
            self.save_state(previous)
        if repair_portals:
            self.run("systemctl", "--user", "reset-failed", *UNITS)
            self.run("systemctl", "--user", "restart", *UNITS, timeout=35)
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
            peers = [self.owner(PORTAL), self.owner(BACKEND)]
            if not self.shortcut_session_present(voice):
                raise RuntimeError("Dictation shortcut session is not ready; will retry after cooldown")
        self.save_state({"voice": voice, "peers": peers,
                         "last_repair": previous.get("last_repair", 0)})


def main() -> int:
    desktop = desktop_environment()
    if desktop is None:
        return 0  # No physical QindaQt login; never activate a background desktop.
    try:
        Watchdog(desktop).check()
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.TimeoutExpired) as exc:
        detail = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        print(f"Dictation watchdog: {detail}; will retry. "
              "Provider output withheld for privacy.", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
