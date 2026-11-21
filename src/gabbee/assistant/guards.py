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
                     "reset", "format", "uninstall", "revert", "overwrite", "drop", "destroy", "truncate",
                     "unsubscribe", "nuke", "forget", "revoke", "deactivate", "disable"})
_SESSION = frozenset({"lock", "logout", "log", "shutdown", "restart", "reboot", "suspend", "sleep",
                      "hibernate", "poweroff", "power"})
_SEND = frozenset({"send", "submit", "post", "publish", "pay", "buy", "purchase", "order", "share",
                   "upload", "donate", "transfer", "sign"})
# Words on the button that commits whatever a dialog is asking.
_GRANT = frozenset({"yes", "ok", "okay", "allow", "accept", "agree", "install", "continue", "grant",
                    "confirm", "apply", "replace", "proceed", "authorize", "authorise", "approve",
                    "trust", "run", "execute", "enter", "return", "press"})
_FAMILIES = (_CLOSE, _DELETE, _SESSION, _SEND, _GRANT)
_TRASH = frozenset({"trash", "bin", "rubbish", "garbage", "recycle"})
_EMPTY = frozenset({"empty", "clear", "purge", "dump"})
_MANY = frozenset({"all", "every", "everything", "both", "each"})
_MICROPHONE = frozenset({"unmute", "mic", "mike", "microphone"})
_RETURN_KEYS = frozenset({"return", "enter", "kp_enter", "kp_return", "iso_enter", "linefeed"})
_NOISE = frozenset("a an and the this that my of in on to for with new tab window file app open show "
                   "run go edit view tools help".split())


def _chord_family(chord: str) -> frozenset[str] | None:
    """Evidence a key chord needs, judged by its keys rather than its spelling."""

    parts = [part for part in chord.casefold().split("+") if part]
    if not parts:
        return None
    key, modifiers = parts[-1], set(parts[:-1])
    control = bool(modifiers & {"ctrl", "control"})
    if key in _RETURN_KEYS or (control and key in {"m", "j"}):
        return _GRANT  # submits a line or a form in most applications
    if (key == "f4" and modifiers & {"alt", "ctrl", "control"}) or (control and key in {"w", "q", "d"}) \
            or (modifiers & {"super", "meta"} and key == "q"):
        return _CLOSE
    if key == "delete" or (control and key == "backspace"):
        return _SESSION if modifiers >= {"ctrl", "alt"} else _DELETE
    if (modifiers >= {"ctrl", "alt"} and key == "backspace") or (modifiers & {"super", "meta"} and key == "l"):
        return _SESSION
    return None


def words(text: str) -> set[str]:
    """Casefolded word set over every script's letters and digits."""

    return {match.casefold() for match in re.findall(r"[^\W_]+", text, re.UNICODE)}


def _label_words(label: str) -> set[str]:
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", label)  # camelCase action ids
    return words(spaced.replace("_", " ").replace(".", " "))


def _label_unlicensed(label: str, spoken: set[str], *, path: bool = False) -> bool:
    """True when a dangerous label is not backed by what was said.

    A label word from a dangerous family needs a spoken word from the same
    family. That alone would let "clear the screen" pick "Clear All History",
    so when the label also names an object ("history", "row"), one of those
    object words must have been spoken too.
    """

    parts = [part for part in re.split(r"\s*>\s*", label) if part] if path else [label]
    leaf = _label_words(parts[-1]) if parts else set()
    everything = set().union(*(_label_words(part) for part in parts)) if parts else set()
    dangerous = [family for family in _FAMILIES if everything & family]
    if not dangerous:
        return False
    if any(not spoken & family for family in dangerous):
        return True
    family_words = set().union(*dangerous)
    objects = leaf - family_words - _NOISE
    return bool(objects) and not objects & spoken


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
            family = _chord_family(step.text)
            if family is not None and not spoken & family:
                return tool
        elif tool in {"menu", "ui_click", "app_action"}:
            label = step.text if tool == "menu" else step.name
            if _label_unlicensed(label, spoken, path=tool == "menu"):
                return tool
        elif tool == "mic_mute":
            # Opening the microphone is the one audio change that can expose
            # the room; it is never done on the model's own initiative.
            if step.enabled is not True and not spoken & _MICROPHONE:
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
