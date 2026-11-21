"""Installed applications: catalog, spoken-name matching and launch.

The catalog is the desktop's own (``Gio.AppInfo``); an application is only
ever identified by its desktop entry id and only launched by that id. A model
picks an id from the short candidate list this module offers; an id that is
not installed is refused.
"""

from __future__ import annotations

from dataclasses import dataclass
import difflib
import re
import secrets
import shutil
import subprocess
import time
from typing import Callable, Iterable, Sequence

from .plan import StepResult

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]
_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+-]{0,199}\.desktop")
_STOP = frozenset(
    "a an and app application at by for in into my of on open launch start run the this to up window with".split()
)


@dataclass(frozen=True, slots=True)
class AppEntry:
    desktop_id: str
    name: str
    generic: str = ""
    keywords: tuple[str, ...] = ()
    path: str = ""

    def haystack(self) -> tuple[str, ...]:
        short_id = self.desktop_id.removesuffix(".desktop").rsplit(".", 1)[-1]
        return tuple(
            value.casefold()
            for value in (self.name, self.generic, short_id, *self.keywords)
            if value
        )


def load_installed() -> list[AppEntry]:
    """Visible desktop entries, or an empty list when Gio is unavailable."""

    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except Exception:
        return []
    entries = []
    for info in Gio.AppInfo.get_all():
        try:
            if not info.should_show():
                continue
            desktop_id = info.get_id() or ""
            if not _ID.fullmatch(desktop_id):
                continue
            keywords = tuple(info.get_keywords() or ()) if hasattr(info, "get_keywords") else ()
            entries.append(AppEntry(
                desktop_id=desktop_id,
                name=(info.get_display_name() or info.get_name() or "")[:96],
                generic=(info.get_generic_name() or "")[:96] if hasattr(info, "get_generic_name") else "",
                keywords=tuple(word[:32] for word in keywords[:12]),
                path=info.get_filename() or "" if hasattr(info, "get_filename") else "",
            ))
        except Exception:
            continue
    return sorted(entries, key=lambda entry: entry.name.casefold())


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), check=False, capture_output=True, text=True, timeout=10)


class AppCatalog:
    """Caches the installed-application list and launches entries from it."""

    REFRESH_SECONDS = 120.0

    def __init__(self, *, loader: Callable[[], list[AppEntry]] = load_installed, runner: Runner = _run,
                 which: Callable[[str], str | None] = shutil.which,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._loader = loader
        self._run = runner
        self._which = which
        self._clock = clock
        self._entries: list[AppEntry] = []
        self._loaded_at = -1e9

    def entries(self) -> list[AppEntry]:
        if not self._entries or self._clock() - self._loaded_at > self.REFRESH_SECONDS:
            try:
                self._entries = self._loader()
            except Exception:
                self._entries = []
            self._loaded_at = self._clock()
        return self._entries

    def by_id(self, desktop_id: str) -> AppEntry | None:
        wanted = desktop_id if desktop_id.endswith(".desktop") else desktop_id + ".desktop"
        wanted = wanted.casefold()
        for entry in self.entries():
            if entry.desktop_id.casefold() == wanted:
                return entry
        return None

    def candidates(self, transcript: str, *, extra_ids: Iterable[str] = (), limit: int = 14) -> list[AppEntry]:
        """Entries plausibly named in the transcript, best first.

        Keeps the interpreter's context small: a few hundred installed
        applications become a dozen, plus any running ones in ``extra_ids``.
        """

        words = [word for word in re.findall(r"[a-z0-9+#.]+", transcript.casefold()) if word not in _STOP]
        phrases = set(words)
        phrases.update(" ".join(words[i:i + 2]) for i in range(len(words) - 1))
        phrases.update("".join(words[i:i + 2]) for i in range(len(words) - 1))
        scored: list[tuple[float, AppEntry]] = []
        for entry in self.entries():
            best = 0.0
            for field in entry.haystack():
                tokens = set(re.findall(r"[a-z0-9+#]+", field)) | {field}
                for phrase in phrases:
                    if len(phrase) < 2:
                        continue
                    if phrase == field:
                        best = max(best, 1.0)
                    elif phrase in tokens:
                        best = max(best, 0.9)
                    elif len(phrase) >= 4 and (field.startswith(phrase) or any(t.startswith(phrase) for t in tokens)):
                        best = max(best, 0.75)
                    elif len(phrase) >= 4:
                        ratio = max(
                            (difflib.SequenceMatcher(None, phrase, token).ratio() for token in tokens),
                            default=0.0,
                        )
                        if ratio >= 0.8:
                            best = max(best, ratio * 0.8)
            if best > 0:
                scored.append((best, entry))
        scored.sort(key=lambda item: (-item[0], item[1].name.casefold()))
        chosen = [entry for _score, entry in scored[:limit]]
        for desktop_id in extra_ids:
            entry = self.by_id(desktop_id)
            if entry is not None and entry not in chosen:
                chosen.append(entry)
        return chosen[: limit + 8]

    def launch(self, desktop_id: str) -> StepResult:
        entry = self.by_id(desktop_id)
        if entry is None:
            return StepResult(False, f"{desktop_id!r} is not an installed application.")
        launcher = self._launcher_argv(entry)
        if launcher is None:
            return StepResult(False, "No application launcher (gio or gtk-launch) is installed.")
        argv = list(launcher)
        systemd_run = self._which("systemd-run")
        if systemd_run:
            # AGENT-NOTE: its own scope, so the application neither lives in
            # the voice provider's cgroup nor dies when the provider restarts.
            unit = "app-gabbee-" + re.sub(r"[^A-Za-z0-9]", "_", entry.desktop_id.removesuffix(".desktop"))[:60]
            argv = [systemd_run, "--user", "--scope", "--quiet", "--collect",
                    f"--unit={unit}-{secrets.token_hex(4)}", "--", *launcher]
        try:
            done = self._run(argv)
        except subprocess.TimeoutExpired:
            # A launcher that stays in the foreground still started the app.
            return StepResult(True, f"Opened {entry.name}.")
        except (OSError, subprocess.SubprocessError) as exc:
            return StepResult(False, f"{entry.name} could not be opened: {exc}")
        if done.returncode != 0:
            return StepResult(False, f"{entry.name} could not be opened.")
        return StepResult(True, f"Opened {entry.name}.")

    def _launcher_argv(self, entry: AppEntry) -> list[str] | None:
        gio = self._which("gio")
        if gio and entry.path:
            return [gio, "launch", entry.path]
        gtk_launch = self._which("gtk-launch")
        if gtk_launch:
            return [gtk_launch, entry.desktop_id.removesuffix(".desktop")]
        return None
