"""Desktop notifications for command results.

The QindaQt voice applet shows capture state, not sentences, and the headless
provider has no window of its own. A short transient notification is how the
user learns what a spoken command did, why it was refused, or which of two
candidates it needs them to name.
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
from typing import Callable, Sequence

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), check=False, capture_output=True, text=True, timeout=3)


class Notifier:
    """One replaceable notification: a new result replaces the previous one."""

    def __init__(self, *, mode: str = "all", runner: Runner = _run,
                 which: Callable[[str], str | None] = shutil.which) -> None:
        self.mode = mode if mode in {"all", "failures", "none"} else "all"
        self._run = runner
        self._which = which
        self._last_id = 0

    def show(self, message: str, *, failed: bool) -> None:
        if self.mode == "none" or (self.mode == "failures" and not failed) or not message.strip():
            return
        busctl = self._which("busctl")
        if not busctl:
            return
        try:
            # AGENT-GUARD: the body is model- and application-supplied text.
            # "--" ends busctl's option parsing (it permutes options, so a
            # body starting with "--address=unixexec:..." would otherwise run
            # a program), and the text is escaped because notification bodies
            # are markup.
            done = self._run([
                busctl, "--user", "--", "call", "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications", "Notify", "susssasa{sv}i",
                "Gabbee", str(self._last_id), "gabbee",
                "Voice command" if not failed else "Voice command not done",
                html.escape(" ".join(message.split())[:300], quote=False),
                "0",
                "1", "transient", "b", "true",
                "7000" if failed else "3500",
            ])
        except (OSError, subprocess.SubprocessError):
            return
        match = re.search(r"\bu (\d+)", done.stdout or "")
        if done.returncode == 0 and match:
            self._last_id = int(match.group(1))
