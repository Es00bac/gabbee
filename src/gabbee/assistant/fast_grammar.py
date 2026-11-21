"""Offline phrases that need no model.

Only whole-utterance matches with one obvious meaning live here: they run in
microseconds, work without a network, and keep the common commands from
costing a model round trip. Anything with a named window, an application, or
more than one clause returns ``None`` and goes to the interpreter.

AGENT-GUARD: every pattern is a full match. A partial match here would swallow
a longer command ("volume up and open downloads") and silently drop half of it.
"""

from __future__ import annotations

import re
from typing import Iterable

from ..number_normalizer import parse_integer
from . import spatial
from .files import folder_key
from .plan import Plan, Step

_POLITE = re.compile(
    r"^(?:(?:hey |ok |okay )?gabb(?:ee|y|ie)[, ]+|please |could you |can you |would you |go ahead and )+",
    re.IGNORECASE,
)
_TRAILING = re.compile(r"(?:,? please| for me| now)+$", re.IGNORECASE)
# Longest alternatives first: "this window" must not match as "this" and
# leave "window" to be read as part of whatever follows.
_THIS = r"(?:(?:this |that |the current |the active |the |current |my |active )?window|this one|this|that|it)"
_NUMBER = r"[a-z0-9 .-]+?"
_PERCENT = rf"(?P<n>{_NUMBER})\s*(?:percent|per cent|%)?"
_SCREEN = r"(?:screen|display|monitor)"


def normalize(text: str) -> str:
    value = re.sub(r"\s+", " ", text.strip().strip(".!?,;:").strip())
    value = _POLITE.sub("", value)
    value = _TRAILING.sub("", value)
    return value.strip().strip(".!?,;:").strip()


def spoken_number(text: str | None) -> int | None:
    if text is None:
        return None
    value = text.strip().casefold().rstrip("%").strip()
    value = re.sub(r"\s*(?:percent|per cent)$", "", value)
    if not value:
        return None
    if re.fullmatch(r"\d{1,3}", value):
        return int(value)
    if value in {"half", "halfway"}:
        return 50
    if value in {"full", "max", "maximum", "a hundred"}:
        return 100
    return parse_integer(value)


def _one(step: Step) -> Plan:
    return Plan((step,), "", "grammar")


def _volume(text: str) -> Plan | None:
    match = re.fullmatch(
        rf"(?:(?:set|turn|change|put) )?(?:the )?(?:volume|sound|audio)(?: level)? (?:to |at )?{_PERCENT}", text)
    if match and (value := spoken_number(match.group("n"))) is not None and 0 <= value <= 100:
        return _one(Step("volume_set", number=float(value)))
    match = re.fullmatch(
        rf"(?:(?:turn|raise|lower|increase|decrease|bring) )?(?:the )?(?:volume|sound|audio) (?P<way>up|down)"
        rf"(?: (?:by )?{_PERCENT})?", text) or re.fullmatch(
        rf"(?:turn|bring) (?:it )?(?P<way>up|down)(?: the (?:volume|sound|audio))(?: (?:by )?{_PERCENT})?", text)
    if not match:
        match = re.fullmatch(
            rf"(?P<way>raise|increase|lower|decrease|reduce) (?:the )?(?:volume|sound|audio)(?: (?:by )?{_PERCENT})?",
            text)
    if match:
        amount = spoken_number(match.group("n")) if match.group("n") else 10
        if amount is None or not 1 <= amount <= 100:
            return None
        down = match.group("way") in {"down", "lower", "decrease", "reduce"}
        return _one(Step("volume_change", number=float(-amount if down else amount)))
    if text in {"louder", "make it louder"}:
        return _one(Step("volume_change", number=10.0))
    if text in {"quieter", "softer", "make it quieter"}:
        return _one(Step("volume_change", number=-10.0))
    match = re.fullmatch(r"(?P<verb>mute|unmute)(?: (?:the |my )?(?P<what>sound|audio|volume|speakers?|mic|microphone))?",
                         text)
    if match:
        tool = "mic_mute" if (match.group("what") or "").startswith("mic") else "mute"
        return _one(Step(tool, enabled=match.group("verb") == "mute"))
    return None


def _brightness(text: str) -> Plan | None:
    match = re.fullmatch(
        rf"(?:(?:set|turn|change|put) )?(?:the |my )?(?:{_SCREEN} )?brightness (?:to |at )?{_PERCENT}", text)
    if match and (value := spoken_number(match.group("n"))) is not None and 0 <= value <= 100:
        return _one(Step("brightness_set", number=float(value)))
    match = re.fullmatch(
        rf"(?:(?:turn|bring) )?(?:the |my )?(?:{_SCREEN} )?brightness (?P<way>up|down)(?: (?:by )?{_PERCENT})?", text
    ) or re.fullmatch(
        rf"(?:turn|bring) (?P<way>up|down) (?:the |my )?(?:{_SCREEN} )?brightness(?: (?:by )?{_PERCENT})?", text
    ) or re.fullmatch(
        rf"(?P<way>brighten|dim|raise|increase|lower|decrease|reduce) (?:the |my )?"
        rf"(?:{_SCREEN}(?: brightness)?|brightness)(?: (?:by )?{_PERCENT})?", text)
    if match:
        amount = spoken_number(match.group("n")) if match.group("n") else 10
        if amount is None or not 1 <= amount <= 100:
            return None
        down = match.group("way") in {"down", "dim", "lower", "decrease", "reduce"}
        return _one(Step("brightness_change", number=float(-amount if down else amount)))
    if text in {"brighter", "make it brighter"}:
        return _one(Step("brightness_change", number=10.0))
    if text in {"dimmer", "darker", "make it dimmer", "make it darker"}:
        return _one(Step("brightness_change", number=-10.0))
    return None


def _media(text: str) -> Plan | None:
    what = r"(?: (?:the |this |my )?(?:music|song|track|video|playback|audio|media|podcast))?"
    if re.fullmatch(rf"(?:play pause|toggle{what}|toggle playback)", text):
        return _one(Step("media", name="play_pause"))
    if re.fullmatch(rf"(?:play|resume|continue){what}", text):
        return _one(Step("media", name="play"))
    if re.fullmatch(rf"pause{what}", text):
        return _one(Step("media", name="pause"))
    if re.fullmatch(rf"stop (?:the |this |my )?(?:music|song|track|video|playback|audio|media|podcast)", text):
        return _one(Step("media", name="stop"))
    if re.fullmatch(r"(?:next|skip)(?: (?:this |the )?(?:track|song|one))?|skip ahead", text):
        return _one(Step("media", name="next"))
    if re.fullmatch(r"(?:previous|last|prior) (?:track|song)|go back (?:a|one) (?:track|song)", text):
        return _one(Step("media", name="previous"))
    return None


def _files(text: str) -> Plan | None:
    if re.fullmatch(r"(?:empty|clear|purge)(?: out)? (?:the |my )?(?:trash|rubbish|garbage|recycle bin|bin)(?: can| folder)?",
                    text):
        return _one(Step("empty_trash"))
    match = re.fullmatch(
        r"(?:open|show|browse|go to|take me to|bring up)(?: me)?(?: up)? (?:the |my )?(?P<folder>.+?)"
        r"(?: folder| directory| dir| files)?", text)
    if match and (key := folder_key(match.group("folder"))):
        return _one(Step("open_folder", name=key))
    return None


def _lock(text: str) -> Plan | None:
    if re.fullmatch(rf"lock (?:the |my |this )?(?:{_SCREEN}|computer|desktop|session|machine|pc)", text):
        return _one(Step("lock_screen"))
    return None


def _placement(text: str) -> Plan | None:
    verbs = r"(?:move|put|place|snap|position|send|tile|dock|shove|throw)"
    size = rf"(?:(?: at| to| as| with)? {_PERCENT})?(?: as if (?:it (?:was|were) )?maximi[sz]ed)?"
    middle = rf"(?:the )?(?:center|centre|middle)(?: of (?:the |my )?(?:{_SCREEN}|desktop))?"
    match = re.fullmatch(rf"(?:center|centre) {_THIS}(?: (?:on|in) (?:the |my )?(?:{_SCREEN}|desktop))?{size}", text)
    if not match:
        match = re.fullmatch(rf"{verbs} {_THIS} (?:to|in|into|on|at|onto) {middle}{size}", text)
    if match:
        if not match.group("n"):
            return _one(Step("place", target="current", region=spatial.centered(0.5)))
        value = spoken_number(match.group("n"))
        if value is not None and 10 <= value <= 100:
            return _one(Step("maximize", target="current", number=value / 100))
        # Not a size ("the middle third"): let the region grammar read it.
    match = re.fullmatch(rf"{verbs} {_THIS} (?:(?:over |up |down )?(?:to|in|into|on|at|onto) )?(?P<where>.+)", text)
    if match and (region := spatial.parse_region(match.group("where"))):
        return _one(Step("place", target="current", region=region))
    return None


def _naming(text: str, original: str) -> Plan | None:
    def spoken_name(pattern: str) -> str:
        found = re.fullmatch(pattern, original, re.IGNORECASE)
        return found.group("name").strip(" \"'") if found else ""

    container = r"(?:this |that |the |the current |current |my )?(?:container|group)"
    tab = r"(?:this |that |the |the current |current |my |the active )?tab"
    name = spoken_name(rf"(?:rename|name|call|label|title) {container}(?: to| as)? (?P<name>.+)")
    if name:
        return _one(Step("rename_container", target="current", name=name[:128]))
    name = spoken_name(rf"(?:rename|name|call|label|title) {tab}(?: to| as)? (?P<name>.+)")
    if name:
        return _one(Step("rename_tab", target="current", name=name[:128]))
    # AGENT-GUARD: this writes a persistent name and succeeds silently, so the
    # phrase must say "window". "call it a day", "name this meeting" and
    # "remember that ..." go to the interpreter (or nowhere), never here.
    window = r"(?:this |that |the current |the active |the |current |my |active )?window"
    name = spoken_name(rf"(?:name|call|label|nickname) {window}(?: to| as)? (?P<name>.+)")
    if name:
        return _one(Step("name_window", target="current", name=name[:128]))
    name = spoken_name(r"forget (?:the )?(?:window )?(?:name|named|called|nickname)(?: of)? (?P<name>.+)")
    if name:
        return _one(Step("forget_window_name", name=name[:128]))
    return None


def _recall(text: str, aliases: Iterable[str]) -> Plan | None:
    known = {alias.casefold(): alias for alias in aliases}
    if not known:
        return None
    match = re.fullmatch(
        r"(?:switch(?: over)? to|go to|show(?: me)?|bring up|bring back|focus(?: on)?|activate|recall|jump to|find|"
        r"give me|take me to|raise|open)"
        r" (?:the )?(?:window )?(?:named |called )?(?P<name>.+?)(?: window)?", text)
    if match and (alias := known.get(match.group("name").strip(" \"'").casefold())):
        return _one(Step("focus", target=alias))
    return None


def fast_plan(text: str, *, aliases: Iterable[str] = ()) -> Plan | None:
    """Plan for an unambiguous whole-utterance command, else ``None``."""

    original = normalize(text)
    lowered = original.casefold()
    if not lowered or len(lowered) > 160:
        return None
    for parser in (_volume, _brightness, _media, _lock, _placement):
        plan = parser(lowered)
        if plan is not None:
            return plan
    # Names keep the speaker's capitalization, so they parse the original.
    plan = _naming(lowered, original)
    if plan is not None:
        return plan
    plan = _recall(lowered, aliases)
    if plan is not None:
        return plan
    return _files(lowered)
