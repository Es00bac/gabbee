"""Spoken names for individual windows.

QindaQt names containers and tabs itself; a single window has no
user-settable name there. Gabbee keeps "call this window Bob" as a small
name -> window identity map so "switch to Bob" works. Identities are the
broker's session-scoped window ids, so names are pruned whenever a scene no
longer lists their window and nothing here survives a compositor restart
wrongly pointing at another window.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import threading
from typing import Iterable

MAX_ALIASES = 64
# Names the snapshot already gives a meaning to must not be shadowed.
_RESERVED = re.compile(r"(?:[wcd]\d+(?:\.t\d+)?|current(?:[ _](?:window|container|tab))?|this|it|active)",
                       re.IGNORECASE)


class WindowAliases:
    def __init__(self, store: Path | None = None) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._names: dict[str, tuple[str, str]] = {}  # casefolded -> (spoken, window id)
        self._load()

    def _load(self) -> None:
        if self._store is None:
            return
        try:
            data = json.loads(self._store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(data, dict):
            return
        for name, window_id in list(data.items())[:MAX_ALIASES]:
            if isinstance(name, str) and isinstance(window_id, str) and name.strip() and window_id:
                self._names[name.strip().casefold()] = (name.strip()[:128], window_id[:128])

    def _save(self) -> None:
        if self._store is None:
            return
        try:
            self._store.parent.mkdir(parents=True, exist_ok=True)
            temporary = self._store.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({spoken: window_id for spoken, window_id in self._names.values()}, indent=1),
                encoding="utf-8",
            )
            temporary.replace(self._store)
        except OSError:
            pass  # names are a convenience; never fail a command over them

    def names(self) -> list[str]:
        with self._lock:
            return [spoken for spoken, _window_id in self._names.values()]

    def window_for(self, name: str) -> str:
        with self._lock:
            found = self._names.get(name.strip().casefold())
            return found[1] if found else ""

    def name_for(self, window_id: str) -> str:
        with self._lock:
            return next((spoken for spoken, known in self._names.values() if known == window_id), "")

    def assign(self, name: str, window_id: str) -> bool:
        name = " ".join(name.split())[:128]
        if not name or not window_id or _RESERVED.fullmatch(name):
            return False
        with self._lock:
            # One name per window: renaming replaces the earlier name.
            for key in [key for key, (_spoken, known) in self._names.items() if known == window_id]:
                del self._names[key]
            if len(self._names) >= MAX_ALIASES and name.casefold() not in self._names:
                return False
            self._names[name.casefold()] = (name, window_id)
            self._save()
        return True

    def forget(self, name: str) -> bool:
        with self._lock:
            removed = self._names.pop(name.strip().casefold(), None)
            if removed:
                self._save()
        return removed is not None

    def prune(self, live_window_ids: Iterable[str]) -> None:
        live = set(live_window_ids)
        with self._lock:
            stale = [key for key, (_spoken, known) in self._names.items() if known not in live]
            for key in stale:
                del self._names[key]
            if stale:
                self._save()
