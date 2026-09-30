"""Pure parser and value objects for native semantic window commands."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Mapping, Any


REGION_WORDS = {
    "left half": (0.0, 0.0, 0.5, 1.0),
    "right half": (0.5, 0.0, 0.5, 1.0),
    "top half": (0.0, 0.0, 1.0, 0.5),
    "bottom half": (0.0, 0.5, 1.0, 0.5),
    "left third": (0.0, 0.0, 1 / 3, 1.0),
    "middle third": (1 / 3, 0.0, 1 / 3, 1.0),
    "center third": (1 / 3, 0.0, 1 / 3, 1.0),
    "right third": (2 / 3, 0.0, 1 / 3, 1.0),
    "top third": (0.0, 0.0, 1.0, 1 / 3),
    "middle horizontal third": (0.0, 1 / 3, 1.0, 1 / 3),
    "bottom third": (0.0, 2 / 3, 1.0, 1 / 3),
    "top left": (0.0, 0.0, 0.5, 0.5),
    "top right": (0.5, 0.0, 0.5, 0.5),
    "bottom left": (0.0, 0.5, 0.5, 0.5),
    "bottom right": (0.5, 0.5, 0.5, 0.5),
    "top left quadrant": (0.0, 0.0, 0.5, 0.5),
    "top right quadrant": (0.5, 0.0, 0.5, 0.5),
    "bottom left quadrant": (0.0, 0.5, 0.5, 0.5),
    "bottom right quadrant": (0.5, 0.5, 0.5, 0.5),
    "center": (0.25, 0.25, 0.5, 0.5),
}

COLOR_NAMES = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000",
    "green": "#008000", "blue": "#0000ff", "yellow": "#ffff00",
    "orange": "#ffa500", "purple": "#800080", "pink": "#ffc0cb",
    "gray": "#808080", "grey": "#808080", "cyan": "#00ffff",
    "magenta": "#ff00ff",
}

OPERATIONS = {
    "focus": ("focus", "focus"), "activate": ("focus", "focus"),
    "switch to": ("focus", "focus"), "raise": ("raise", "raise"),
    "bring forward": ("raise", "raise"), "minimize": ("minimize", "minimize"),
    "minimise": ("minimize", "minimize"), "iconify": ("iconify", "iconify"),
    "restore": ("restore", "restore"), "unminimize": ("restore", "restore"),
    "unminimise": ("restore", "restore"), "uniconify": ("uniconify", "uniconify"),
    "close": ("close", "close"), "shade": ("shade", "shade"),
    "roll up": ("shade", "shade"), "unshade": ("unshade", "unshade"),
    "unroll": ("unshade", "unshade"), "unroll up": ("unshade", "unshade"),
    "detach": ("detach", "detach"), "next tab": ("next-tab", "next-tab"),
    "previous tab": ("previous-tab", "previous-tab"),
    "prior tab": ("previous-tab", "previous-tab"),
}


@dataclass(frozen=True, slots=True)
class CommandRequest:
    operation: str
    target: Mapping[str, str]
    arguments: Mapping[str, Any]

    def to_payload(self) -> dict[str, Any]:
        return {
            "version": 1,
            "operation": self.operation,
            "target": dict(self.target),
            "arguments": dict(self.arguments),
        }


@dataclass(frozen=True, slots=True)
class ParseOutcome:
    recognized: bool
    request: CommandRequest | None = None
    message: str = ""


def _target(text: str) -> tuple[dict[str, str], str]:
    text = text.strip(" .,!?\t")
    if not text or text.casefold() in {"it", "this", "this window", "current", "current window", "current container", "the current window", "the current container"}:
        return {"kind": "current"}, ""
    match = re.fullmatch(r"(?:the )?(window|container)(?: called| named)?\s+(.+)", text, re.I)
    if match:
        return {"kind": match.group(1).casefold(), "name": match.group(2).strip(" \"'.,")}, ""
    match = re.fullmatch(r"(?:called|named)\s+(.+)", text, re.I)
    if match:
        return {"kind": "window", "name": match.group(1).strip(" \"'.,")}, ""
    if text.casefold().startswith(("the ", "window ", "container ")):
        return {}, "I could not identify that window or container target."
    return {"kind": "window", "name": text.strip(" \"'")}, ""


def _region(text: str) -> tuple[float, float, float, float] | None:
    value = re.sub(r"\s+", " ", text.casefold().strip())
    value = re.sub(r"\s+quadrant$", " quadrant", value)
    if value in REGION_WORDS:
        return REGION_WORDS[value]
    match = re.fullmatch(r"(?:the )?([0-9.]+)\s*(?:by|x|times)\s*([0-9.]+)\s*(?:at|in|from)\s*([0-9.]+)\s*,?\s*([0-9.]+)", value)
    if match:
        width, height, x, y = map(float, match.groups())
        if 0 < width <= 1 and 0 < height <= 1 and 0 <= x < 1 and 0 <= y < 1 and x + width <= 1 and y + height <= 1:
            return (x, y, width, height)
    match = re.fullmatch(r"(?:the )?(left|right|top|bottom)\s+(?:quarter|fourth)", value)
    if match:
        return {"left": (0., 0., .5, 1.), "right": (.5, 0., .5, 1.), "top": (0., 0., 1., .5), "bottom": (0., .5, 1., .5)}[match.group(1)]
    return None


def _fraction(text: str, default: float | None = None) -> float | None:
    value = text.casefold().strip()
    if not value:
        return default
    match = re.fullmatch(r"(?:to\s+)?([0-9]+(?:\.[0-9]+)?)\s*(?:percent|per cent|%)?", value)
    if not match:
        return None
    amount = float(match.group(1))
    if "%" in value or "percent" in value or "per cent" in value:
        amount /= 100
    elif amount > 1:
        amount /= 100
    return amount if 0.05 <= amount <= 1 else None


def _operation(text: str) -> tuple[str, str] | None:
    value = text.strip()
    if re.match(r"^(?:activate|select|reorder)\s+tab\b", value, re.I):
        return "tab-index", value
    for phrase, operation in sorted(OPERATIONS.items(), key=lambda item: len(item[0]), reverse=True):
        match = re.match(rf"^{re.escape(phrase)}(?:\s+|$)", value, re.I)
        if match:
            return operation[0], value[match.end():].strip()
    match = re.match(r"^(?:maximize| maximise)(?:\s+|$)(.*)$", value, re.I)
    if match:
        return "maximize", match.group(1).strip()
    if re.match(r"^(?:full ?screen|enter full ?screen|exit full ?screen)(?:\s|$)", value, re.I):
        return "fullscreen", value
    if re.match(r"^(?:color|colour|set color|set colour)\b", value, re.I):
        return "color", value
    if re.match(r"^(?:rename|name)\b", value, re.I):
        return "rename", value
    if re.match(r"^(?:make|set|put|place|move|tile|snap)\b", value, re.I):
        return "place", value
    if re.match(r"^(?:resize|change|adjust)\b", value, re.I):
        return "resize-split", value
    if re.match(r"^(?:group|join|tab)\b", value, re.I):
        return "group-tile", value
    if re.match(r"^(?:launch|open|start)\b", value, re.I):
        return "launch", value
    if re.match(r"^(?:activate|select|reorder)\s+tab\b", value, re.I):
        return "tab-index", value
    return None


def parse_window_command(
    text: str,
    *,
    applications: Mapping[str, str] | None = None,
) -> ParseOutcome:
    """Parse a composable command; recognized failures must never become text."""
    raw = re.sub(r"\s+", " ", text.strip())
    if not raw:
        return ParseOutcome(False)
    parsed = _operation(raw)
    if parsed is None:
        return ParseOutcome(False)
    operation, rest = parsed
    lowered = rest.casefold().strip()

    if operation == "fullscreen":
        enabled = not lowered.startswith("exit ") and not lowered.startswith("leave ")
        return ParseOutcome(True, CommandRequest("fullscreen", {"kind": "current"}, {"enabled": enabled}))

    if operation in {"place", "maximize", "resize-split", "group-tile"}:
        if operation == "maximize":
            modifier = re.sub(r"^(?:the )?(?:current )?(?:window|container)\b", "", rest, flags=re.I).strip()
            amount = re.search(r"(?:^|\s)(?:to|at)\s+([0-9]+(?:\.[0-9]+)?\s*(?:%|percent|per cent)?)$", modifier, re.I)
            if amount:
                fraction = _fraction(amount.group(1))
                target_text = modifier[:amount.start()].strip()
            elif re.fullmatch(r"[0-9]+(?:\.[0-9]+)?\s*(?:%|percent|per cent)?", modifier, re.I):
                fraction = _fraction(modifier)
                target_text = ""
            else:
                fraction = .9
                target_text = modifier
            if fraction is None or fraction < .1:
                return ParseOutcome(True, message="Maximize fraction must be from 10% to 100%.")
            target, error = _target(target_text)
            if error:
                return ParseOutcome(True, message=error)
            return ParseOutcome(True, CommandRequest("maximize", target, {"fraction": fraction}))
        if operation == "resize-split":
            match = re.search(r"(?:to|at|by)\s+([0-9]+(?:\.[0-9]+)?\s*(?:%|percent|per cent)?)", rest, re.I)
            fraction = _fraction(match.group(1)) if match else None
            if fraction is None or not .05 <= fraction <= .95:
                return ParseOutcome(True, message="Split size must be from 5% to 95%.")
            return ParseOutcome(True, CommandRequest("resize-split", {"kind": "current"}, {"ratio": fraction}))
        if operation == "place":
            region_match = None
            for words in sorted(REGION_WORDS, key=len, reverse=True):
                candidate = re.search(rf"\b{re.escape(words)}\b", rest, re.I)
                if candidate:
                    region_match = candidate
                    break
            if region_match:
                region = REGION_WORDS[region_match.group(0).casefold()]
                target_text = rest[:region_match.start()].strip()
                container = re.search(r"(?:of|inside|in|into)\s+(?:the )?container(?: called| named)?\s+(.+)$", rest[region_match.end():], re.I)
                if container:
                    target_text = "container named " + container.group(1).strip()
                else:
                    target_text = re.sub(r"^(?:make|set|put|place|move|tile|snap)\s+", "", target_text, flags=re.I)
                    target_text = re.sub(r"^(?:the )?", "", target_text, flags=re.I)
                    target_text = re.sub(r"\s+(?:the|in|into|inside|at|on|to)$", "", target_text, flags=re.I).strip()
                target, error = _target(target_text)
                return ParseOutcome(True, message=error) if error else ParseOutcome(True, CommandRequest("place", target, {"region": list(region)}))
            fraction_text = re.sub(r"^(?:make|set|put|place|move|tile|snap)\s+", "", rest, flags=re.I)
            fraction_region = _region(fraction_text)
            if fraction_region:
                return ParseOutcome(True, CommandRequest("place", {"kind": "current"}, {"region": list(fraction_region)}))
            return ParseOutcome(True, message="Choose a half, third, quadrant, or normalized rectangle.")
        if operation == "group-tile":
            tab_match = re.fullmatch(
                r"(?:group|join)\s+(?:the )?(?:current )?(?:window|container)?\s*(?:with|into|in|to)\s+(.+?)\s+(?:as|into)\s+(?:a )?tab",
                rest,
                re.I,
            )
            if tab_match:
                destination, error = _target(tab_match.group(1))
                return ParseOutcome(True, message=error) if error else ParseOutcome(
                    True, CommandRequest("group-tab", {"kind": "current"}, {"destination": destination})
                )
            match = re.fullmatch(
                r"(?:group|join|tile|move)\s+(?:the )?(?:current )?(?:window|container)?\s*(?:to|into|in)?\s*(left|right|up|down)\s+(?:of|with|into|beside)\s+(.+?)(?:\s+(?:at|with)\s+([0-9.]+\s*(?:%|percent|per cent)?))?",
                rest,
                re.I,
            )
            if not match:
                return ParseOutcome(True, message="Grouping needs a destination and left, right, up, or down placement.")
            direction, destination_text, ratio_text = match.groups()
            destination, error = _target(destination_text)
            ratio = _fraction(ratio_text) if ratio_text else None
            if error or (ratio_text and ratio is None) or (ratio is not None and not .05 <= ratio <= .95):
                return ParseOutcome(True, message=error or "Group ratio must be from 5% to 95%.")
            arguments = {"destination": destination, "direction": direction.casefold()}
            if ratio is not None:
                arguments["ratio"] = ratio
            return ParseOutcome(True, CommandRequest("group-tile", {"kind": "current"}, arguments))
        match = re.fullmatch(
            r"(?:group|join)\s+(?:the )?(?:current )?(?:window|container)?\s*(?:with|into|in|to)\s+(.+?)\s+(?:as|into)\s+(?:a )?tab",
            rest,
            re.I,
        )
        if not match:
            return ParseOutcome(True, message="Tab grouping needs a named destination container.")
        destination, error = _target(match.group(1))
        return ParseOutcome(True, message=error) if error else ParseOutcome(
            True, CommandRequest("group-tab", {"kind": "current"}, {"destination": destination})
        )

    if operation == "rename":
        match = re.match(r"^(?:rename|name)\s+(?:(?:the )?(window|container)\s+)?(?:called\s+)?(.+?)\s+(?:to|as)\s+(.+)$", rest, re.I)
        if not match:
            return ParseOutcome(True, message="Say which window or container to rename and its new name.")
        kind, subject, name = match.groups()
        target = {"kind": kind.casefold(), "name": subject.strip(" \"'")} if kind and subject else {"kind": "current"}
        name = name.strip(" \"'")
        if not name or len(name) > 128:
            return ParseOutcome(True, message="The new name must contain 1–128 characters.")
        return ParseOutcome(True, CommandRequest("rename", target, {"name": name}))

    if operation == "color":
        match = re.match(r"^(?:set )?(?:the )?(?:container )?(?:color|colour)(?:\s+(?:to|as))?\s+(.+)$", rest, re.I)
        value = match.group(1).strip().casefold() if match else lowered
        color = COLOR_NAMES.get(value, value)
        if not re.fullmatch(r"#[0-9a-f]{6}", color):
            return ParseOutcome(True, message="Use a named supported color or a six-digit #RRGGBB value.")
        return ParseOutcome(True, CommandRequest("color", {"kind": "current"}, {"value": color}))

    if operation == "launch":
        value = re.sub(r"^(?:launch|open|start)\s+", "", rest, flags=re.I).strip(" \"'")
        placement = "independent"
        region = None
        container_name = ""
        for words in sorted(REGION_WORDS, key=len, reverse=True):
            match = re.search(rf"\s+(?:in|at|on)\s+(?:the )?{re.escape(words)}(?:\s+(?:of|inside)\s+(?:the )?container\s+(.+))?$", value, re.I)
            if match:
                region = list(REGION_WORDS[words])
                container_name = (match.group(1) or "").strip()
                placement = "independent"
                value = value[:match.start()].strip()
                break
        catalog = {name.casefold(): desktop_id for name, desktop_id in (applications or {}).items()}
        desktop_id = catalog.get(value.casefold())
        if not desktop_id:
            return ParseOutcome(True, message=f"No installed application matches {value!r}.")
        arguments: dict[str, Any] = {"desktopEntryId": desktop_id, "placement": placement}
        if region is not None:
            arguments["region"] = region
        if container_name:
            arguments["containerName"] = container_name[:128]
        return ParseOutcome(True, CommandRequest("launch", {"kind": "current"}, arguments))

    if operation == "tab-index":
        match = re.fullmatch(r"(?:activate|select|reorder)\s+tab\s+([0-9]+)", rest, re.I)
        if not match or not 1 <= int(match.group(1)) <= 256:
            return ParseOutcome(True, message="Tab index must be from 1 to 256.")
        op = "reorder-tab" if rest.casefold().startswith("reorder") else "activate-tab"
        return ParseOutcome(True, CommandRequest(op, {"kind": "current"}, {"index": int(match.group(1))}))

    target, error = _target(rest)
    if error:
        return ParseOutcome(True, message=error)
    return ParseOutcome(True, CommandRequest(operation, target, {}))
