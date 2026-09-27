"""Read-only activity gates for the workstation backup; no input capture."""
from pathlib import Path
import json
import os
import subprocess
import time


def output(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=3)
        return result.stdout if result.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        return ""


def counters():
    cpu = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    rx = tx = 0
    for p in Path("/sys/class/net").iterdir():
        if p.name == "lo" or not (p / "device").exists():
            continue
        rx += int((p / "statistics/rx_bytes").read_text())
        tx += int((p / "statistics/tx_bytes").read_text())
    return time.monotonic(), sum(cpu), cpu[3] + cpu[4], rx, tx


def rates(before, after):
    seconds = max(.01, after[0] - before[0])
    total = after[1] - before[1]
    busy = 1 - (after[2] - before[2]) / max(1, total)
    return busy, max(0, after[3] - before[3]) / seconds, max(0, after[4] - before[4]) / seconds


def foreground_activity() -> str:
    # Conservative process checks catch games and recorders even if their
    # launchers do not export MPRIS or idle inhibitors.
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if p.stat().st_uid != os.getuid():
                continue
            exe = os.readlink(p / "exe").casefold()
            name = (p / "comm").read_text().strip().casefold()
            if "/steamapps/common/" in exe or name in ("gamescope", "wine", "wine64", "obs", "obs-studio", "mpv", "vlc"):
                return "game, media player, or recorder running"
        except OSError:
            continue
    for p in Path("/sys/class/drm").glob("card*/device/gpu_busy_percent"):
        try:
            if int(p.read_text()) >= 15:
                return "GPU busy"
        except (OSError, ValueError):
            continue
    names = output("busctl", "--user", "--timeout=2", "--no-pager", "--no-legend", "list")
    if not names:
        return "desktop activity bus unavailable"
    for line in names.splitlines():
        name = line.split()[0]
        if name.startswith("org.mpris.MediaPlayer2."):
            state = output("busctl", "--user", "--timeout=2", "get-property", name,
                           "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player", "PlaybackStatus")
            if '"Playing"' in state:
                return "media playback active"
    inhibitors = output("systemd-inhibit", "--list", "--no-legend", "--no-pager")
    if any("idle" in line and "block" in line for line in inhibitors.splitlines()):
        return "idle inhibitor active"
    return ""


def quiet_window(seconds=30) -> str:
    previous = counters()
    for _ in range(seconds // 5):
        reason = foreground_activity()
        if reason:
            return reason
        time.sleep(5)
        current = counters()
        busy, rx, tx = rates(previous, current)
        if busy > .20:
            return "CPU busy"
        if rx + tx > 128 * 1024:
            return "network busy"
        previous = current
    return ""
