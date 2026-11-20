"""The closed catalog of assistant steps, its wire schema and its validator.

Pure: no I/O, no Qt, no model. Everything an interpreter returns passes through
``parse_plan`` before any backend sees it, and everything the offline grammar
builds is constructed from the same ``Step`` type, so the executor has exactly
one input shape.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import math
import re
from typing import Any, Mapping


MAX_STEPS = 8
MAX_TEXT = 512
MAX_NAME = 128

# tool -> (family, fields it reads). ``target`` and ``destination`` are scene
# references issued by ``snapshot`` ("current", "w3", "c1", "c1.t2", a spoken
# window name) and are resolved by the executor, never trusted as identities.
TOOLS: dict[str, tuple[str, frozenset[str]]] = {
    # windows and containers
    "focus": ("window", frozenset({"target"})),
    "raise": ("window", frozenset({"target"})),
    "minimize": ("window", frozenset({"target"})),
    "restore": ("window", frozenset({"target"})),
    "close": ("window", frozenset({"target"})),
    "shade": ("window", frozenset({"target"})),
    "unshade": ("window", frozenset({"target"})),
    "detach": ("window", frozenset({"target"})),
    "maximize": ("window", frozenset({"target", "number"})),
    "fullscreen": ("window", frozenset({"target", "enabled"})),
    "place": ("window", frozenset({"target", "region"})),
    "rename_container": ("window", frozenset({"target", "name"})),
    "rename_tab": ("window", frozenset({"target", "name"})),
    "set_color": ("window", frozenset({"target", "text"})),
    "next_tab": ("window", frozenset({"target"})),
    "previous_tab": ("window", frozenset({"target"})),
    "activate_tab": ("window", frozenset({"target", "number"})),
    "group_tab": ("window", frozenset({"target", "destination"})),
    "group_tile": ("window", frozenset({"target", "destination", "direction", "number"})),
    "resize_split": ("window", frozenset({"target", "number"})),
    # spoken window names kept by Gabbee
    "name_window": ("alias", frozenset({"target", "name"})),
    "forget_window_name": ("alias", frozenset({"name"})),
    # applications and files
    "launch": ("app", frozenset({"name", "region", "number", "destination", "direction"})),
    "open_folder": ("file", frozenset({"name", "text"})),
    "open_path": ("file", frozenset({"text"})),
    "empty_trash": ("file", frozenset()),
    # system
    "volume_set": ("system", frozenset({"number"})),
    "volume_change": ("system", frozenset({"number"})),
    "mute": ("system", frozenset({"enabled"})),
    "mic_mute": ("system", frozenset({"enabled"})),
    "brightness_set": ("system", frozenset({"number"})),
    "brightness_change": ("system", frozenset({"number"})),
    "media": ("system", frozenset({"name"})),
    "lock_screen": ("system", frozenset()),
    # interaction with the focused application
    "app_action": ("interact", frozenset({"target", "name", "text"})),
    "menu": ("interact", frozenset({"text"})),
    "ui_click": ("interact", frozenset({"name"})),
    "press_keys": ("interact", frozenset({"text"})),
    "type_text": ("interact", frozenset({"text"})),
}

DIRECTIONS = ("left", "right", "up", "down")
MEDIA_VERBS = ("play_pause", "play", "pause", "next", "previous", "stop")
_COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_KEYS = re.compile(r"[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+){0,4}")
_REFERENCE = re.compile(r"[^\x00-\x1f\x7f]{1,128}")

# AGENT-GUARD: a step that destroys something needs the user to have *said*
# so. A model that turns "open trash" into empty_trash, or "focus the editor"
# into close, is stopped here rather than trusted. Keep these word lists
# conservative; a missed synonym costs a retry, a false match costs data.
DESTRUCTIVE_EVIDENCE: dict[str, tuple[frozenset[str], ...]] = {
    "close": (frozenset({"close", "closed", "quit", "exit", "kill", "dismiss", "shut"}),),
    "empty_trash": (
        frozenset({"empty", "clear", "purge", "dump"}),
        frozenset({"trash", "bin", "rubbish", "garbage", "recycle"}),
    ),
    "lock_screen": (frozenset({"lock"}),),
}


class PlanError(ValueError):
    """An interpreter reply that must not be executed."""


@dataclass(frozen=True, slots=True)
class Step:
    tool: str
    target: str = ""
    destination: str = ""
    name: str = ""
    text: str = ""
    number: float | None = None
    region: tuple[float, float, float, float] | None = None
    direction: str = ""
    enabled: bool | None = None

    @property
    def family(self) -> str:
        return TOOLS[self.tool][0]

    def describe(self) -> str:
        parts = [self.tool]
        for label in ("target", "destination", "name", "text", "direction"):
            value = getattr(self, label)
            if value:
                parts.append(f"{label}={value!r}")
        if self.number is not None:
            parts.append(f"number={self.number:g}")
        if self.region is not None:
            parts.append("region=" + ",".join(f"{value:g}" for value in self.region))
        if self.enabled is not None:
            parts.append(f"enabled={self.enabled}")
        return " ".join(parts)


@dataclass(frozen=True, slots=True)
class Plan:
    steps: tuple[Step, ...] = ()
    say: str = ""
    source: str = "model"

    @property
    def empty(self) -> bool:
        return not self.steps


def plan_schema() -> dict[str, Any]:
    """JSON Schema both interpreters constrain their reply with.

    Every property is required and nullable because strict structured-output
    modes accept neither optional properties nor free-form objects; ``null``
    means "not used by this tool". Bounds are enforced by ``parse_plan``, not
    by schema keywords the two providers support unevenly.
    """

    nullable_string = {"type": ["string", "null"]}
    step = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "tool", "target", "destination", "name", "text",
            "number", "region", "direction", "enabled",
        ],
        "properties": {
            "tool": {"type": "string", "enum": sorted(TOOLS)},
            "target": nullable_string,
            "destination": nullable_string,
            "name": nullable_string,
            "text": nullable_string,
            "number": {"type": ["number", "null"]},
            "region": {"type": ["array", "null"], "items": {"type": "number"}},
            "direction": nullable_string,
            "enabled": {"type": ["boolean", "null"]},
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["steps", "say"],
        "properties": {
            "steps": {"type": "array", "items": step},
            "say": {"type": "string"},
        },
    }


def _clean(value: Any, limit: int, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise PlanError(f"{label} must be text.")
    text = value.strip()
    if len(text) > limit:
        raise PlanError(f"{label} is too long.")
    if any(ord(char) < 32 and char not in "\n\t" for char in text) or "\x7f" in text:
        raise PlanError(f"{label} contains control characters.")
    return text


def _number(value: Any, label: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise PlanError(f"{label} must be a finite number.")
    return float(value)


def normalize_fraction(value: float, *, low: float, high: float, label: str) -> float:
    """Accept 0.9 or 90 for "ninety percent"; reject anything outside bounds."""

    fraction = value / 100.0 if value > 1.0 else value
    if not low <= fraction <= high:
        raise PlanError(f"{label} must be from {low:.0%} to {high:.0%}.")
    return round(fraction, 4)


def normalize_region(value: Any) -> tuple[float, float, float, float] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise PlanError("A region needs exactly x, y, width and height.")
    numbers = [_number(item, "A region value") for item in value]
    if any(item is None for item in numbers):
        raise PlanError("A region value is missing.")
    x, y, width, height = (float(item) for item in numbers)  # type: ignore[arg-type]
    if max(x, y, width, height) > 1.0 and max(x, y, width, height) <= 100.0:
        x, y, width, height = x / 100, y / 100, width / 100, height / 100
    if x < 0 or y < 0 or width < 0.05 or height < 0.05:
        raise PlanError("A region must stay on screen and be at least 5% wide and tall.")
    # Tolerate rounding from thirds (0.333 + 0.667) without accepting overflow.
    if x + width > 1.0005 or y + height > 1.0005:
        raise PlanError("A region must stay inside the screen.")
    width = min(width, 1.0 - x)
    height = min(height, 1.0 - y)
    return (round(x, 4), round(y, 4), round(width, 4), round(height, 4))


def _validate_step(raw: Mapping[str, Any]) -> Step:
    tool = raw.get("tool")
    if not isinstance(tool, str) or tool not in TOOLS:
        raise PlanError(f"Unknown step {tool!r}.")
    _family, used = TOOLS[tool]

    def text_field(label: str, limit: int) -> str:
        return _clean(raw.get(label), limit, label) if label in used else ""

    target = text_field("target", MAX_NAME)
    destination = text_field("destination", MAX_NAME)
    name = text_field("name", MAX_NAME)
    text = text_field("text", MAX_TEXT)
    number = _number(raw.get("number"), "number") if "number" in used else None
    region = normalize_region(raw.get("region")) if "region" in used else None
    direction = text_field("direction", 16).casefold()
    enabled_raw = raw.get("enabled") if "enabled" in used else None
    if enabled_raw is not None and not isinstance(enabled_raw, bool):
        raise PlanError("enabled must be true, false or null.")
    for label, value in (("target", target), ("destination", destination)):
        if value and not _REFERENCE.fullmatch(value):
            raise PlanError(f"{label} is not a usable reference.")
    if direction and direction not in DIRECTIONS:
        raise PlanError("direction must be left, right, up or down.")

    if tool in {"rename_container", "rename_tab", "name_window", "forget_window_name"} and not name:
        raise PlanError(f"{tool} needs a name.")
    if tool == "maximize":
        number = normalize_fraction(0.9 if number is None else number, low=0.1, high=1.0,
                                    label="Maximize size")
    elif tool == "fullscreen":
        enabled_raw = True if enabled_raw is None else enabled_raw
    elif tool == "place":
        if region is None:
            raise PlanError("place needs a region.")
    elif tool == "set_color":
        if not _COLOR.fullmatch(text):
            raise PlanError("set_color needs a #RRGGBB value.")
        text = text.lower()
    elif tool == "activate_tab":
        if number is not None:
            if number != int(number) or not 1 <= number <= 256:
                raise PlanError("Tab numbers run from 1 to 256.")
        elif "." not in target:
            raise PlanError("activate_tab needs a tab reference or a tab number.")
    elif tool == "group_tab":
        if not destination:
            raise PlanError("group_tab needs a destination.")
    elif tool == "group_tile":
        if not destination or not direction:
            raise PlanError("group_tile needs a destination and a direction.")
        if number is not None:
            number = normalize_fraction(number, low=0.05, high=0.95, label="Tile share")
    elif tool == "resize_split":
        if number is None:
            raise PlanError("resize_split needs a size.")
        number = normalize_fraction(number, low=0.05, high=0.95, label="Split size")
    elif tool == "launch":
        if not name:
            raise PlanError("launch needs an application.")
        if number is not None:
            number = normalize_fraction(number, low=0.1, high=1.0, label="Launch size")
        if direction and not destination:
            raise PlanError("launch with a direction needs a destination.")
    elif tool == "open_folder":
        if not name and not text:
            raise PlanError("open_folder needs a known folder or a path.")
    elif tool == "open_path":
        if not text:
            raise PlanError("open_path needs a path.")
    elif tool in {"volume_set", "brightness_set"}:
        if number is None or not 0 <= number <= 100:
            raise PlanError(f"{tool} needs a percentage from 0 to 100.")
    elif tool in {"volume_change", "brightness_change"}:
        if number is None or number == 0 or not -100 <= number <= 100:
            raise PlanError(f"{tool} needs a change from -100 to 100.")
    elif tool == "media":
        name = name.casefold().replace(" ", "_").replace("-", "_")
        if name not in MEDIA_VERBS:
            raise PlanError("media needs play_pause, play, pause, next, previous or stop.")
    elif tool == "app_action":
        if not name:
            raise PlanError("app_action needs an action id.")
        if text:
            try:
                arguments = json.loads(text)
            except ValueError as exc:
                raise PlanError("app_action arguments must be a JSON object.") from exc
            if not isinstance(arguments, dict):
                raise PlanError("app_action arguments must be a JSON object.")
    elif tool == "menu":
        if not text:
            raise PlanError("menu needs a path such as File > Save As.")
    elif tool == "ui_click":
        if not name:
            raise PlanError("ui_click needs the control's name.")
    elif tool == "press_keys":
        if not _KEYS.fullmatch(text):
            raise PlanError("press_keys needs a chord such as ctrl+shift+t.")
    elif tool == "type_text":
        if not text:
            raise PlanError("type_text needs text.")

    return Step(
        tool=tool, target=target, destination=destination, name=name, text=text,
        number=number, region=region, direction=direction, enabled=enabled_raw,
    )


def parse_plan(payload: Any, *, source: str = "model") -> Plan:
    """Validate one interpreter reply. Raises ``PlanError``; never repairs."""

    if isinstance(payload, (str, bytes)):
        try:
            payload = json.loads(payload)
        except ValueError as exc:
            raise PlanError("The interpreter did not return JSON.") from exc
    if not isinstance(payload, Mapping):
        raise PlanError("The interpreter reply is not an object.")
    raw_steps = payload.get("steps", [])
    if not isinstance(raw_steps, list):
        raise PlanError("steps must be a list.")
    if len(raw_steps) > MAX_STEPS:
        raise PlanError(f"A spoken command may expand to at most {MAX_STEPS} steps.")
    steps = []
    for item in raw_steps:
        if not isinstance(item, Mapping):
            raise PlanError("Each step must be an object.")
        steps.append(_validate_step(item))
    say = _clean(payload.get("say", ""), MAX_TEXT, "say")
    return Plan(tuple(steps), say, source)


def _words(transcript: str) -> set[str]:
    return set(re.findall(r"[a-z']+", transcript.casefold()))


def missing_evidence(plan: Plan, transcript: str) -> str:
    """Name the first destructive step the transcript does not ask for."""

    spoken = _words(transcript)
    closes = 0
    for step in plan.steps:
        # AGENT-GUARD: typed text must be the speaker's own words. Window
        # titles and menu labels reach the model as data; this keeps a hostile
        # title from getting a command line typed into a focused terminal.
        if step.tool == "type_text" and not _words(step.text) <= spoken:
            return step.tool
        groups = DESTRUCTIVE_EVIDENCE.get(step.tool)
        if groups and not all(spoken & group for group in groups):
            return step.tool
        closes += step.tool == "close"
    if closes > 1 and not spoken & {"all", "every", "everything", "both", "each", "and"}:
        return "close"
    return ""


@dataclass(slots=True)
class StepResult:
    ok: bool
    detail: str = ""
    # Filled by window steps so later steps can refer to "the window I just
    # acted on" even after focus moved.
    window_id: str = ""


@dataclass(slots=True)
class PlanReport:
    ok: bool
    summary: str
    results: list[StepResult] = field(default_factory=list)
