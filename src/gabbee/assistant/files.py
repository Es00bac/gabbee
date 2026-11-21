"""Folders, files and the trash.

Owns the spoken folder vocabulary and the three file actions. Opening goes to
the desktop's default handler through ``gio open``; this module never builds a
shell command line and never deletes anything except through ``gio trash
--empty``.
"""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Callable, Sequence

from .plan import StepResult

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]

# key -> (XDG user-dirs name or "", path relative to home used when XDG has no
# answer, spoken synonyms). Keys are what a plan's ``open_folder.name`` holds.
_FOLDERS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "home": ("", "", ("home", "home folder", "home directory", "my home", "user folder", "user home")),
    "desktop": ("DESKTOP", "Desktop", ("desktop", "desktop folder")),
    "documents": ("DOCUMENTS", "Documents", ("documents", "docs", "my documents")),
    "downloads": ("DOWNLOAD", "Downloads", ("downloads", "download", "my downloads")),
    "music": ("MUSIC", "Music", ("music", "songs")),
    "pictures": ("PICTURES", "Pictures", ("pictures", "photos", "images", "my pictures")),
    "videos": ("VIDEOS", "Videos", ("videos", "movies", "video")),
    "templates": ("TEMPLATES", "Templates", ("templates",)),
    "public": ("PUBLICSHARE", "Public", ("public", "public share")),
    "screenshots": ("", "Pictures/Screenshots", ("screenshots", "screen shots", "screen captures")),
    "local_bin": ("", ".local/bin", (
        "local bin", "local binary", "local binaries", "user bin", "user binaries",
        "user local bin", "user local binary", "users local binary", "user's local binary",
        "local binary directory", "dot local bin",
    )),
    "local_share": ("", ".local/share", ("local share", "user data", "dot local share")),
    "config": ("", ".config", ("config", "configuration", "dot config", "settings folder")),
    "cache": ("", ".cache", ("cache", "dot cache")),
    # Not bare "bin": "open bin" far more often means ~/.local/bin.
    "trash": ("", "", ("trash", "rubbish", "garbage", "recycle bin", "trash can", "wastebasket")),
    "root": ("", "", ("root", "file system", "filesystem", "root folder", "root directory")),
    "tmp": ("", "", ("temp", "tmp", "temporary files")),
}

_RUNNABLE_SUFFIXES = frozenset({
    ".desktop", ".sh", ".bash", ".zsh", ".fish", ".py", ".pl", ".rb", ".js", ".appimage", ".run", ".bin",
    ".exe", ".msi", ".bat", ".cmd", ".jar", ".deb", ".rpm", ".flatpakref", ".lnk", ".url", ".service",
    ".html", ".htm", ".xhtml", ".svg", ".hta", ".ps1", ".vbs", ".jnlp", ".command", ".docm", ".xlsm",
    ".pptm", ".dotm", ".scr", ".reg", ".ipynb", ".php", ".lua", ".tcl", ".awk", ".mk", ".kts",
})

_SPOKEN = {
    synonym: key for key, (_xdg, _relative, synonyms) in _FOLDERS.items() for synonym in synonyms
}

FOLDER_KEYS = tuple(_FOLDERS)


def folder_key(spoken: str) -> str:
    """Known-folder key for a spoken name, or "" when it is not one."""

    value = re.sub(r"\s+", " ", spoken.casefold().strip(" .,'\""))
    value = re.sub(r"^(?:the |my )", "", value)
    value = re.sub(r" (?:folder|directory|dir|files)$", "", value)
    if value in _FOLDERS:
        return value
    return _SPOKEN.get(value, _SPOKEN.get(value.replace("'s", "s"), ""))


def _user_dir(xdg_name: str) -> Path | None:
    if not xdg_name:
        return None
    try:
        import gi

        gi.require_version("GLib", "2.0")
        from gi.repository import GLib

        member = "PUBLIC_SHARE" if xdg_name == "PUBLICSHARE" else xdg_name
        directory = getattr(GLib.UserDirectory, f"DIRECTORY_{member}", None)
        path = GLib.get_user_special_dir(directory) if directory is not None else None
        return Path(path) if path else None
    except Exception:
        return None


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), check=False, capture_output=True, text=True, timeout=10)


class FileActions:
    """Open folders and files, and empty the trash, for the current user."""

    def __init__(self, *, home: Path | None = None, runner: Runner = _run,
                 user_dir: Callable[[str], Path | None] = _user_dir) -> None:
        self.home = home or Path.home()
        self._run = runner
        self._user_dir = user_dir

    def known_folders(self) -> dict[str, str]:
        """key -> target, only for folders that exist; shown to the interpreter."""

        listed = {}
        for key in _FOLDERS:
            target = self.resolve_folder(key)
            if target:
                listed[key] = target
        return listed

    def resolve_folder(self, key: str) -> str:
        if key == "trash":
            # AGENT-NOTE: the home trash directory, not trash:///. Every file
            # manager handles inode/directory; QindaQt's registers no handler
            # for the trash scheme, so the URI would open nothing there.
            data_home = Path(os.environ.get("XDG_DATA_HOME") or self.home / ".local" / "share")
            files = data_home / "Trash" / "files"
            return str(files) if files.is_dir() else "trash:///"
        if key == "root":
            return "/"
        if key == "tmp":
            return "/tmp"
        if key == "home":
            return str(self.home)
        if key not in _FOLDERS:
            return ""
        xdg_name, relative, _synonyms = _FOLDERS[key]
        path = self._user_dir(xdg_name) or (self.home / relative)
        return str(path) if path.is_dir() else ""

    def resolve_path(self, spoken_path: str, *, want_directory: bool | None = None) -> Path | None:
        """Existing path named by an interpreter, or ``None``.

        AGENT-GUARD: the path is only ever handed to ``gio open`` as one
        argument; it must exist, and a leading "-" is refused so it cannot be
        read as an option.
        """

        value = spoken_path.strip()
        if not value or value.startswith("-") or "\x00" in value:
            return None
        if value == "~" or value.startswith("~/"):
            value = str(self.home) + value[1:]
        path = Path(os.path.expandvars(value))
        if not path.is_absolute():
            path = self.home / path
        try:
            path = path.resolve(strict=True)
        except OSError:
            return None
        if want_directory is True and not path.is_dir():
            return None
        if want_directory is False and not path.is_file():
            return None
        return path

    def open_folder(self, key: str, spoken_path: str = "") -> StepResult:
        target = ""
        label = key or spoken_path
        if key:
            resolved = folder_key(key) or (key if key in _FOLDERS else "")
            target = self.resolve_folder(resolved) if resolved else ""
            label = resolved.replace("_", " ") if resolved else key
        if not target and spoken_path:
            path = self.resolve_path(spoken_path, want_directory=True)
            target = str(path) if path else ""
            label = spoken_path
        if not target:
            return StepResult(False, f"I could not find the folder {label!r}.")
        return self._open(target, f"Opened {label}.")

    def open_path(self, spoken_path: str) -> StepResult:
        path = self.resolve_path(spoken_path)
        if path is None:
            return StepResult(False, f"{spoken_path!r} does not exist.")
        if path.is_dir():
            return self._open(str(path), f"Opened {path.name or str(path)}.")
        # AGENT-GUARD: "open" on a file means "show me this document". The
        # default handler for a launcher, script or binary would run it, so
        # those are refused, as is anything outside the user's own files.
        home = self.home.resolve()
        relative = path.relative_to(home).parts if path.is_relative_to(home) else None
        if relative is None or any(part.startswith(".") for part in relative):
            return StepResult(False, "I only open documents inside your home folder.")
        if (not path.is_file() or os.access(path, os.X_OK)
                or path.suffix.casefold() in _RUNNABLE_SUFFIXES):
            return StepResult(False, f"{path.name} is a program or launcher, not a document.")
        return self._open(str(path), f"Opened {path.name}.")

    def empty_trash(self) -> StepResult:
        gio = shutil.which("gio")
        if not gio:
            return StepResult(False, "Emptying the trash needs the gio tool.")
        try:
            done = self._run([gio, "trash", "--empty"])
        except (OSError, subprocess.SubprocessError) as exc:
            return StepResult(False, f"The trash could not be emptied: {exc}")
        if done.returncode != 0:
            return StepResult(False, (done.stderr or "The trash could not be emptied.").strip()[:200])
        return StepResult(True, "Emptied the trash.")

    def _open(self, target: str, done_message: str) -> StepResult:
        opener = shutil.which("gio")
        argv = [opener, "open", target] if opener else None
        if argv is None:
            opener = shutil.which("xdg-open")
            argv = [opener, target] if opener else None
        if argv is None:
            return StepResult(False, "No desktop opener (gio or xdg-open) is installed.")
        try:
            done = self._run(argv)
        except (OSError, subprocess.SubprocessError) as exc:
            return StepResult(False, f"Could not open {target}: {exc}")
        if done.returncode != 0:
            return StepResult(False, (done.stderr or f"Could not open {target}.").strip()[:200])
        return StepResult(True, done_message)
