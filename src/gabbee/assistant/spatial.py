"""Compass placement on the normalized work area.

The work area is a unit square whose origin (0, 0) is the north-west corner:
x grows east, y grows south. A region is (x, y, width, height). This is the
same convention the QindaQt ``place`` operation uses, so a region computed
here goes on the wire unchanged.
"""

from __future__ import annotations

import re

Region = tuple[float, float, float, float]

_THIRD = 0.3333
_TWO_THIRDS = 0.6667

# Spoken spellings -> canonical compass point. "upper left" style words are
# accepted alongside the compass ones so both vocabularies mean one thing.
_POINTS: dict[str, str] = {
    "north west": "nw", "northwest": "nw", "north-west": "nw",
    "upper left": "nw", "top left": "nw",
    "north east": "ne", "northeast": "ne", "north-east": "ne",
    "upper right": "ne", "top right": "ne",
    "south west": "sw", "southwest": "sw", "south-west": "sw",
    "lower left": "sw", "bottom left": "sw",
    "south east": "se", "southeast": "se", "south-east": "se",
    "lower right": "se", "bottom right": "se",
    "north": "n", "top": "n", "upper": "n",
    "south": "s", "bottom": "s", "lower": "s",
    "east": "e", "right": "e",
    "west": "w", "left": "w",
    "center": "c", "centre": "c", "middle": "c",
}

_HALVES: dict[str, Region] = {
    "n": (0.0, 0.0, 1.0, 0.5),
    "s": (0.0, 0.5, 1.0, 0.5),
    "e": (0.5, 0.0, 0.5, 1.0),
    "w": (0.0, 0.0, 0.5, 1.0),
    "nw": (0.0, 0.0, 0.5, 0.5),
    "ne": (0.5, 0.0, 0.5, 0.5),
    "sw": (0.0, 0.5, 0.5, 0.5),
    "se": (0.5, 0.5, 0.5, 0.5),
    "c": (0.25, 0.25, 0.5, 0.5),
}

_THIRDS: dict[str, Region] = {
    "n": (0.0, 0.0, 1.0, _THIRD),
    "s": (0.0, _TWO_THIRDS, 1.0, _THIRD),
    "w": (0.0, 0.0, _THIRD, 1.0),
    "e": (_TWO_THIRDS, 0.0, _THIRD, 1.0),
    "c": (_THIRD, 0.0, 0.3334, 1.0),
}

_POINT_PATTERN = "|".join(
    re.escape(words).replace(r"\ ", r"[ -]?")
    for words in sorted(_POINTS, key=len, reverse=True)
)
_PLACE = re.compile(
    rf"(?:the\s+)?(?P<point>{_POINT_PATTERN})"
    r"(?:\s+(?:hand\s+)?(?P<unit>half|third|quadrant|quarter|corner|side|edge|part))?"
    r"(?:\s+of\s+(?:the\s+|my\s+)?(?:screen|display|monitor|desktop))?",
    re.IGNORECASE,
)


def centered(fraction: float) -> Region:
    """A centered rectangle covering ``fraction`` of the width and height."""

    fraction = min(1.0, max(0.1, fraction))
    margin = (1.0 - fraction) / 2
    return (round(margin, 4), round(margin, 4), round(fraction, 4), round(fraction, 4))


def compass_point(words: str) -> str:
    return _POINTS.get(re.sub(r"[\s-]+", " ", words.casefold().strip()), "")


def region_for(point: str, unit: str = "") -> Region | None:
    """Region for a canonical point and an optional spoken size word.

    A bare edge ("east") or "east half" is that half. A bare corner or
    "quadrant"/"quarter"/"corner" is that quarter. "third" is the outer third
    along the named edge; a centered third is the middle column.
    """

    unit = unit.casefold()
    if unit == "third":
        return _THIRDS.get(point)
    if point in {"n", "s", "e", "w"} and unit in {"quadrant", "quarter", "corner"}:
        return None
    return _HALVES.get(point)


def parse_region(phrase: str) -> Region | None:
    """Region named by a whole phrase such as "the north west quadrant"."""

    match = _PLACE.fullmatch(re.sub(r"\s+", " ", phrase.strip(" .,!?")))
    if not match:
        return None
    return region_for(compass_point(match.group("point")), match.group("unit") or "")
