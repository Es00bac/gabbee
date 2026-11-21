"""What a plan may do without the user having said so.

The interpreter reads untrusted text (window titles, menu labels, document
names), so its plan is treated as attacker-influenced. These checks compare a
validated plan with the words the user actually spoke and refuse the steps
that could destroy, send or type something the transcript does not ask for.
They are deliberately lexical: cheap, predictable, and independent of the
model. A refusal costs a rephrase; a miss could cost data.

AGENT-GUARD: add to these lists when a new step type or a new dangerous verb
appears; never loosen them to make a phrasing work.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .plan import Plan, Step

if TYPE_CHECKING:
    from .snapshot import DesktopSnapshot

_CLOSE = frozenset({"close", "closed", "quit", "exit", "kill", "dismiss", "shut"})
_DELETE = frozenset({"delete", "remove", "erase", "discard", "clear", "empty", "purge", "wipe", "trash",
                     "reset", "format", "uninstall", "revert", "overwrite", "drop"})
_SESSION = frozenset({"lock", "logout", "log", "shutdown", "restart", "reboot", "suspend", "sleep",
                      "hibernate", "poweroff", "power"})
_SEND = frozenset({"send", "submit", "post", "publish", "pay", "buy", "purchase", "order", "share",
                   "upload", "donate", "transfer", "sign"})
_CONFIRM = frozenset({"enter", "return", "confirm", "submit", "run", "execute", "press", "accept", "ok", "okay"})
_FAMILIES = (_CLOSE, _DELETE, _SESSION, _SEND)
_TRASH = frozenset({"trash", "bin", "rubbish", "garbage", "recycle"})
_EMPTY = frozenset({"empty", "clear", "purge", "dump"})
_MANY = frozenset({"all", "every", "everything", "both", "each"})

# Key chords with a well-known destructive or committing meaning.
_CHORD_FAMILIES: dict[str, frozenset[str]] = {
    "alt+f4": _CLOSE, "ctrl+w": _CLOSE, "ctrl+q": _CLOSE, "ctrl+shift+w": _CLOSE, "ctrl+shift+q": _CLOSE,
    "ctrl+f4": _CLOSE, "super+q": _CLOSE, "meta+q": _CLOSE, "ctrl+d": _CLOSE,
    "delete": _DELETE, "shift+delete": _DELETE, "ctrl+delete": _DELETE, "ctrl+shift+delete": _DELETE,
    "ctrl+backspace": _DELETE,
    "return": _CONFIRM, "enter": _CONFIRM, "kp_enter": _CONFIRM, "ctrl+return": _CONFIRM,
    "ctrl+enter": _CONFIRM, "shift+return": _CONFIRM, "shift+enter": _CONFIRM,
    "ctrl+alt+delete": _SESSION, "ctrl+alt+backspace": _SESSION, "super+l": _SESSION, "meta+l": _SESSION,
}
_NOISE = frozenset("a an and the this that my of in on to for with new tab window file app".split())


def words(text: str) -> set[str]:
    """Casefolded word set over every script's letters and digits."""

    return {match.casefold() for match in re.findall(r"[^\W_]+", text, re.UNICODE)}


def _label_words(label: str) -> set[str]:
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", label)  # camelCase action ids
    return words(spaced.replace("_", " ").replace(".", " "))


def _needs(families: tuple[frozenset[str], ...] | frozenset[str], label_words: set[str],
           spoken: set[str]) -> bool:
    groups = families if isinstance(families, tuple) else (families,)
    return any(label_words & family and not spoken & family for family in groups)


def missing_evidence(plan: Plan, transcript: str) -> str:
    """The first step the transcript does not license, or ""."""

    spoken = words(transcript)
    closes = 0
    for step in plan.steps:
        tool = step.tool
        if tool == "close":
            closes += 1
            if not spoken & _CLOSE:
                return tool
        elif tool == "empty_trash":
            if not (spoken & _EMPTY and spoken & _TRASH):
                return tool
        elif tool == "lock_screen":
            if "lock" not in spoken:
                return tool
        elif tool == "type_text":
            typed = words(step.text)
            # Only the speaker's own words, and nothing that can submit a line.
            if not typed or not typed <= spoken or any(char in step.text for char in "\n\r\t"):
                return tool
        elif tool in {"name_window", "rename_tab", "rename_container"}:
            # A name is stored and shown to the model again later; it must be
            # the user's, not something a window title suggested.
            named = words(step.name)
            if not named or not named <= spoken:
                return tool
        elif tool == "press_keys":
            family = _CHORD_FAMILIES.get(step.text.casefold())
            if family is not None and not spoken & family:
                return tool
        elif tool in {"menu", "ui_click", "app_action"}:
            label = step.text if tool == "menu" else step.name
            if _needs(_FAMILIES, _label_words(label), spoken):
                return tool
        elif tool == "open_path":
            stem = words(re.sub(r"\.[A-Za-z0-9]{1,6}$", "", step.text.rsplit("/", 1)[-1])) - _NOISE
            if not stem & spoken:
                return tool
    if closes > 1 and not spoken & _MANY:
        return "close"
    return ""


def unspoken_close_target(plan: Plan, snapshot: "DesktopSnapshot", transcript: str) -> str:
    """Title of a window the plan closes that the transcript does not point at.

    "Close the terminal" licenses closing a window, not any window: the
    target must be the captured one, or share a word with what was said
    (title, application, or its spoken name), unless the user said "all".
    """

    spoken = words(transcript)
    if spoken & _MANY:
        return ""
    alias_by_window = {window_id: name for name, window_id in snapshot.aliases.items()}
    for step in plan.steps:
        if step.tool != "close":
            continue
        resolved = snapshot.resolve(step.target or "current")
        if resolved is None or resolved.current:
            continue
        window = snapshot.scene.window(resolved.window_id) if snapshot.scene else None
        described = words(resolved.title)
        if window is not None:
            described |= _label_words(window.app_id) | words(alias_by_window.get(window.id, ""))
        if not (described - _NOISE) & spoken:
            return resolved.title or step.target
    return ""
