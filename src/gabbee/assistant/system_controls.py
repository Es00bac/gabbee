"""Volume, display brightness, media transport and screen lock.

Each control talks to the service that already owns the setting and never to
hardware: PipeWire through ``wpctl``, QindaQt ``Display1`` (external outputs)
and logind (laptop backlight) for brightness, MPRIS for players, QindaQt
``Lock1`` or logind for locking. Everything goes through one injectable
``runner`` so the behaviour is testable without a session.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable, Sequence

from .plan import StepResult

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]

SINK = "@DEFAULT_AUDIO_SINK@"
SOURCE = "@DEFAULT_AUDIO_SOURCE@"
# AGENT-GUARD: voice may dim a display but never black it out; a misheard
# "brightness zero" on the only monitor leaves no way to see the fix.
MIN_BRIGHTNESS_PERCENT = 5
DISPLAY_SCALE = 10_000


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), check=False, capture_output=True, text=True, timeout=5)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


class SystemControls:
    def __init__(self, *, runner: Runner = _run, backlight_root: Path = Path("/sys/class/backlight"),
                 which: Callable[[str], str | None] = shutil.which) -> None:
        self._run = runner
        self._backlight_root = backlight_root
        self._which = which

    # -- shared plumbing ---------------------------------------------------

    def _call(self, argv: Sequence[str]) -> subprocess.CompletedProcess | None:
        if not argv or not argv[0]:
            return None
        try:
            return self._run(argv)
        except (OSError, subprocess.SubprocessError):
            return None

    def _busctl_json(self, *arguments: str) -> Any:
        busctl = self._which("busctl")
        if not busctl:
            return None
        # AGENT-GUARD: busctl permutes options; "--" keeps every later
        # argument (bus names, object paths, values read from a bus) data.
        options = [item for item in arguments if item == "--user"]
        rest = [item for item in arguments if item != "--user"]
        done = self._call([busctl, "--json=short", *options, "--", *rest])
        if done is None or done.returncode != 0:
            return None
        try:
            return json.loads(done.stdout).get("data")
        except (ValueError, AttributeError):
            return None

    # -- volume ------------------------------------------------------------

    def volume(self, node: str = SINK) -> tuple[int, bool] | None:
        wpctl = self._which("wpctl")
        done = self._call([wpctl, "get-volume", node]) if wpctl else None
        if done is None or done.returncode != 0:
            return None
        match = re.search(r"Volume:\s*([0-9.]+)", done.stdout)
        if not match:
            return None
        return round(float(match.group(1)) * 100), "MUTED" in done.stdout

    def set_volume(self, percent: float) -> StepResult:
        wpctl = self._which("wpctl")
        if not wpctl:
            return StepResult(False, "Volume control needs PipeWire's wpctl.")
        target = round(_clamp(percent, 0, 100))
        done = self._call([wpctl, "set-volume", SINK, f"{target}%"])
        if done is None or done.returncode != 0:
            return StepResult(False, "The volume could not be changed.")
        if target > 0:
            self._call([wpctl, "set-mute", SINK, "0"])
        return StepResult(True, f"Volume {target}%.")

    def change_volume(self, delta: float) -> StepResult:
        current = self.volume()
        if current is None:
            return StepResult(False, "The current volume could not be read.")
        return self.set_volume(current[0] + delta)

    def set_mute(self, muted: bool | None, *, microphone: bool = False) -> StepResult:
        wpctl = self._which("wpctl")
        if not wpctl:
            return StepResult(False, "Mute control needs PipeWire's wpctl.")
        node = SOURCE if microphone else SINK
        argument = "toggle" if muted is None else ("1" if muted else "0")
        done = self._call([wpctl, "set-mute", node, argument])
        if done is None or done.returncode != 0:
            return StepResult(False, "Mute could not be changed.")
        state = self.volume(node)
        now_muted = state[1] if state else bool(muted)
        what = "Microphone" if microphone else "Sound"
        return StepResult(True, f"{what} {'muted' if now_muted else 'unmuted'}.")

    # -- brightness --------------------------------------------------------

    def _display_rows(self) -> tuple[str, int, list[tuple[str, int]]] | None:
        """(epoch, brightness revision, [(stable id, value 0..10000)]) from Display1."""

        data = self._busctl_json(
            "--user", "call", "org.qindaqt.Display1", "/org/qindaqt/Display1",
            "org.qindaqt.Display1", "GetBrightness")
        try:
            _version, epoch, _topology, revision, rows = data[0]
            usable = [(str(row[0]), int(row[3])) for row in rows
                      if row[1] and row[2] and re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", str(row[0]))]
        except (TypeError, ValueError, IndexError):
            return None
        return (str(epoch), int(revision), usable) if usable else None

    def _backlights(self) -> list[tuple[str, int, int]]:
        found = []
        try:
            devices = sorted(self._backlight_root.iterdir())
        except OSError:
            return []
        for device in devices:
            try:
                # sysfs files report a 4096-byte size; read a bounded prefix.
                current = int((device / "brightness").read_text()[:32].strip())
                maximum = int((device / "max_brightness").read_text()[:32].strip())
            except (OSError, ValueError):
                continue
            if maximum > 0 and re.fullmatch(r"[A-Za-z0-9_.:-]{1,64}", device.name):
                found.append((device.name, current, maximum))
        return found

    def brightness(self) -> int | None:
        display = self._display_rows()
        if display:
            return round(sum(value for _id, value in display[2]) / len(display[2]) / DISPLAY_SCALE * 100)
        lights = self._backlights()
        if lights:
            return round(lights[0][1] / lights[0][2] * 100)
        return None

    def set_brightness(self, percent: float) -> StepResult:
        target = round(_clamp(percent, MIN_BRIGHTNESS_PERCENT, 100))
        changed = 0
        failed = 0
        display = self._display_rows()
        busctl = self._which("busctl")
        if display and busctl:
            epoch, revision, rows = display
            for stable_id, _value in rows:
                done = self._call([
                    busctl, "--user", "--json=short", "--", "call", "org.qindaqt.Display1",
                    "/org/qindaqt/Display1", "org.qindaqt.Display1", "SetOutputBrightness",
                    "(stsu)", epoch, str(revision), stable_id, str(round(target / 100 * DISPLAY_SCALE)),
                ])
                if done is None or done.returncode != 0:
                    failed += 1
                    continue
                changed += 1
                # Each accepted write advances the brightness revision the
                # next row must quote; re-read rather than guess it.
                fresh = self._display_rows()
                if fresh:
                    epoch, revision = fresh[0], fresh[1]
        for name, _current, maximum in self._backlights():
            if not busctl:
                break
            done = self._call([
                busctl, "--", "call", "org.freedesktop.login1", "/org/freedesktop/login1/session/auto",
                "org.freedesktop.login1.Session", "SetBrightness", "ssu", "backlight", name,
                str(max(1, round(target / 100 * maximum))),
            ])
            if done is None or done.returncode != 0:
                failed += 1
            else:
                changed += 1
        if changed:
            return StepResult(True, f"Brightness {target}%." + (" Some displays did not change." if failed else ""))
        return StepResult(False, "No display here has adjustable brightness.")

    def change_brightness(self, delta: float) -> StepResult:
        current = self.brightness()
        if current is None:
            return StepResult(False, "No display here has adjustable brightness.")
        return self.set_brightness(current + delta)

    # -- media -------------------------------------------------------------

    def _players(self) -> list[str]:
        data = self._busctl_json(
            "--user", "call", "org.freedesktop.DBus", "/org/freedesktop/DBus",
            "org.freedesktop.DBus", "ListNames")
        try:
            names = [name for name in data[0] if isinstance(name, str)
                     and re.fullmatch(r"org\.mpris\.MediaPlayer2\.[A-Za-z0-9_.-]{1,200}", name)]
        except (TypeError, IndexError):
            return []
        return sorted(names)

    def _playing(self, player: str) -> bool:
        data = self._busctl_json(
            "--user", "get-property", player, "/org/mpris/MediaPlayer2",
            "org.mpris.MediaPlayer2.Player", "PlaybackStatus")
        return data == "Playing"

    def media(self, verb: str) -> StepResult:
        method = {
            "play_pause": "PlayPause", "play": "Play", "pause": "Pause",
            "next": "Next", "previous": "Previous", "stop": "Stop",
        }.get(verb)
        busctl = self._which("busctl")
        if not method or not busctl:
            return StepResult(False, "Media control is unavailable.")
        players = self._players()
        if not players:
            return StepResult(False, "No media player is running.")
        # Prefer whichever player is audibly playing; otherwise the first.
        playing = [player for player in players if self._playing(player)]
        player = (playing or players)[0]
        done = self._call([
            busctl, "--user", "--", "call", player, "/org/mpris/MediaPlayer2",
            "org.mpris.MediaPlayer2.Player", method,
        ])
        if done is None or done.returncode != 0:
            return StepResult(False, "The media player refused that.")
        label = player.removeprefix("org.mpris.MediaPlayer2.").split(".")[0]
        return StepResult(True, f"{method} sent to {label}.")

    # -- lock --------------------------------------------------------------

    def lock_screen(self) -> StepResult:
        busctl = self._which("busctl")
        if busctl:
            data = self._busctl_json(
                "--user", "call", "org.qindaqt.Lock1", "/org/qindaqt/Lock1",
                "org.qindaqt.Lock1", "RequestLock")
            if data is not None and (data is True or (isinstance(data, list) and data and data[0] is True)):
                return StepResult(True, "Locked the screen.")
        loginctl = self._which("loginctl")
        done = self._call([loginctl, "lock-session"]) if loginctl else None
        if done is not None and done.returncode == 0:
            return StepResult(True, "Locked the screen.")
        return StepResult(False, "The screen could not be locked.")

    def status(self) -> dict[str, Any]:
        """Small state summary shown to the interpreter for relative requests."""

        summary: dict[str, Any] = {}
        volume = self.volume()
        if volume is not None:
            summary["volume"] = volume[0]
            summary["muted"] = volume[1]
        brightness = self.brightness()
        if brightness is not None:
            summary["brightness"] = brightness
        return summary
