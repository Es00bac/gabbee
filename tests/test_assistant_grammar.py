from __future__ import annotations

import pytest

from gabbee.assistant import spatial
from gabbee.assistant.fast_grammar import fast_plan, normalize, spoken_number
from gabbee.assistant.plan import Step


def only(text: str, **kwargs) -> Step | None:
    plan = fast_plan(text, **kwargs)
    if plan is None:
        return None
    assert len(plan.steps) == 1 and plan.source == "grammar"
    return plan.steps[0]


@pytest.mark.parametrize("phrase,point,unit,expected", [
    ("north west", "nw", "quadrant", (0.0, 0.0, 0.5, 0.5)),
    ("northeast", "ne", "", (0.5, 0.0, 0.5, 0.5)),
    ("south-west", "sw", "corner", (0.0, 0.5, 0.5, 0.5)),
    ("lower right", "se", "quarter", (0.5, 0.5, 0.5, 0.5)),
    ("north", "n", "half", (0.0, 0.0, 1.0, 0.5)),
    ("west", "w", "", (0.0, 0.0, 0.5, 1.0)),
    ("east", "e", "third", (0.6667, 0.0, 0.3333, 1.0)),
    ("middle", "c", "third", (0.3333, 0.0, 0.3334, 1.0)),
])
def test_compass_regions(phrase, point, unit, expected):
    assert spatial.compass_point(phrase) == point
    assert spatial.region_for(point, unit) == expected


def test_origin_is_north_west_and_regions_stay_on_screen():
    for point in ("n", "s", "e", "w", "nw", "ne", "sw", "se", "c"):
        x, y, width, height = spatial.region_for(point)
        assert 0 <= x and 0 <= y and x + width <= 1.0 and y + height <= 1.0
    assert spatial.region_for("nw")[:2] == (0.0, 0.0)
    assert spatial.region_for("n", "quadrant") is None  # an edge has no quadrant
    assert spatial.centered(0.9) == (0.05, 0.05, 0.9, 0.9)
    assert spatial.parse_region("the upper left quadrant of the screen") == (0.0, 0.0, 0.5, 0.5)
    assert spatial.parse_region("somewhere nice") is None


@pytest.mark.parametrize("text,expected", [
    ("Volume up.", Step("volume_change", number=10.0)),
    ("set volume to forty percent", Step("volume_set", number=40.0)),
    ("turn the volume down by 20", Step("volume_change", number=-20.0)),
    ("mute", Step("mute", enabled=True)),
    ("unmute the microphone", Step("mic_mute", enabled=False)),
    ("brightness 70", Step("brightness_set", number=70.0)),
    ("dim the screen", Step("brightness_change", number=-10.0)),
    ("next track", Step("media", name="next")),
    ("pause the music", Step("media", name="pause")),
    ("lock the screen", Step("lock_screen")),
    ("empty the trash", Step("empty_trash")),
    ("open my downloads", Step("open_folder", name="downloads")),
    ("show me my pictures folder", Step("open_folder", name="pictures")),
    ("open my user's local binary directory", Step("open_folder", name="local_bin")),
    ("open trash", Step("open_folder", name="trash")),
    ("move window to northwest quadrant", Step("place", target="current", region=(0.0, 0.0, 0.5, 0.5))),
    ("put this on the east half", Step("place", target="current", region=(0.5, 0.0, 0.5, 1.0))),
    ("position window in the center of the screen 90% as if maximized",
     Step("maximize", target="current", number=0.9)),
    ("center this window", Step("place", target="current", region=(0.25, 0.25, 0.5, 0.5))),
    ("put the window in the middle third", Step("place", target="current", region=(0.3333, 0.0, 0.3334, 1.0))),
    ("Name this window Bob", Step("name_window", target="current", name="Bob")),
    ("call this window Big Monitor Notes", Step("name_window", target="current", name="Big Monitor Notes")),
    ("rename this tab to coding terminal", Step("rename_tab", target="current", name="coding terminal")),
    ("rename the container Research", Step("rename_container", target="current", name="Research")),
    ("forget the window named Bob", Step("forget_window_name", name="Bob")),
    ("hey Gabbee, please turn the volume up", Step("volume_change", number=10.0)),
])
def test_whole_utterance_commands(text, expected):
    assert only(text) == expected


@pytest.mark.parametrize("text", [
    "open firefox",
    "volume up and open downloads",
    "close this window",
    "put this in Bob's container on the right",
    "move the editor to the left half",
    "set volume to two hundred",
    "type hello",
    "what time is it",
    "call it a day",
    "call it quits",
    "name this window",
    "remember that I need milk",
    "call this meeting",
    "label this as important",
    "open bin",
    "go to bin",
    "",
    "x" * 200,
])
def test_everything_else_is_left_for_the_interpreter(text):
    assert fast_plan(text) is None


def test_recall_only_matches_a_known_window_name():
    assert only("switch to bob", aliases=["Bob"]) == Step("focus", target="Bob")
    assert only("bring up the Bob window", aliases=["Bob"]) == Step("focus", target="Bob")
    assert fast_plan("switch to firefox", aliases=["Bob"]) is None
    assert fast_plan("switch to bob") is None


def test_number_and_normalization_helpers():
    assert spoken_number("forty percent") == 40 and spoken_number("40%") == 40
    assert spoken_number("half") == 50 and spoken_number("window") is None
    assert normalize("  Could you  open downloads, please. ") == "open downloads"
