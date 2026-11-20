from __future__ import annotations

import json

from gabbee.assistant.app_menu import MenuItem
from gabbee.assistant.apps import AppEntry
from gabbee.assistant.snapshot import DesktopSnapshot
from gabbee.assistant.window_gateway import Capture, Scene, SceneContainer, SceneTab, SceneWindow, parse_scene


def scene() -> Scene:
    return Scene(
        windows=(
            SceneWindow("id-term", "zsh — ~/work", "org.qindaqt.QQTerm", "cont-1", active=True,
                        region=(0.0, 0.0, 0.5, 1.0), menu_service=":1.50", menu_path="/MenuBar/1"),
            SceneWindow("id-web", "Docs — Firefox", "firefox", "", minimized=True),
            SceneWindow("id-edit", "notes.md", "org.qindaqt.TextEditor", "cont-1"),
        ),
        containers=(
            SceneContainer("cont-1", "Bob", renamed=True, active_tab=1, tabs=(
                SceneTab(1, "coding terminal", ("id-term",), renamed=True),
                SceneTab(2, "Tab 7", ("id-edit",)),
            )),
        ),
        active_window_id="id-term", active_container_id="cont-1",
    )


def snapshot(**extra) -> DesktopSnapshot:
    return DesktopSnapshot(scene=scene(), capture=Capture("ctx", "id-term", "cont-1", frozenset({"focus"})), **extra)


def test_references_resolve_to_broker_identities():
    snap = snapshot(aliases={"Reference": "id-web"})
    assert snap.resolve("current").window_id == "id-term" and snap.resolve("").current
    assert snap.resolve("w2").window_id == "id-web"
    container = snap.resolve("c1")
    assert (container.kind, container.container_id, container.window_id) == ("container", "cont-1", "id-term")
    tab = snap.resolve("C1.T2")
    assert (tab.kind, tab.tab_index, tab.window_id) == ("tab", 2, "id-edit")
    assert snap.resolve("current_tab").tab_index == 1
    assert snap.resolve("current_container").container_id == "cont-1"
    assert snap.resolve("reference").window_id == "id-web"  # spoken nickname
    assert snap.resolve("bob").kind == "container"            # unique label
    assert snap.resolve("coding terminal").kind == "tab"
    assert snap.resolve("w9") is None and snap.resolve("made up") is None
    assert snap.resolve("tab 7") is None  # an unrenamed tab label is not an address


def test_prompt_view_is_compact_and_hides_identities():
    snap = snapshot(
        aliases={"Reference": "id-web"},
        apps=(AppEntry("firefox-bin.desktop", "Firefox"),),
        folders={"downloads": "/home/u/Downloads"},
        system={"volume": 80},
        menu=(MenuItem(4, ("File", "Save As…")), MenuItem(5, ("Edit", "Undo"), enabled=False)),
        recent=("volume up",),
    )
    text = snap.to_prompt()
    view = json.loads(text)
    assert "id-term" not in text and "cont-1" not in text and "/home/u" not in text
    assert view["current"] == "w1"
    assert view["windows"][0]["in"] == "c1.t1" and view["windows"][0]["at"] == [0.0, 0.0, 0.5, 1.0]
    assert view["windows"][1] == {"ref": "w2", "title": "Docs — Firefox", "app": "firefox",
                                  "name": "Reference", "minimized": True}
    assert view["containers"][0]["tabs"] == [{"ref": "c1.t1", "name": "coding terminal", "active": True},
                                             {"ref": "c1.t2", "name": ""}]
    assert view["apps"] == [["firefox-bin.desktop", "Firefox"]] and view["folders"] == ["downloads"]
    assert view["menu"] == ["File > Save As…"] and view["recent_commands"] == ["volume up"]


def test_background_tab_windows_are_not_reported_as_minimized():
    base = scene()
    hidden = Scene(windows=(base.windows[0], base.windows[1],
                            SceneWindow("id-edit", "notes.md", "org.qindaqt.TextEditor", "cont-1", minimized=True)),
                   containers=base.containers, active_window_id="id-term")
    view = json.loads(DesktopSnapshot(scene=hidden).to_prompt())
    assert "minimized" not in view["windows"][2] and view["windows"][1]["minimized"] is True


def test_without_a_scene_only_current_is_offered():
    snap = DesktopSnapshot(capture=Capture("ctx", "id-x", ""))
    assert json.loads(snap.to_prompt())["windows"] is None
    assert snap.resolve("current").window_id == "id-x" and snap.resolve("w1") is None


def test_title_only_fallback_addresses_by_title():
    legacy = Scene(windows=(SceneWindow("legacy-0", "Editor"),), addressable=False)
    snap = DesktopSnapshot(scene=legacy)
    resolved = snap.resolve("w1")
    assert (resolved.addressable, resolved.title) == (False, "Editor")
    assert "titles are known" in json.loads(snap.to_prompt())["note"]


def test_parse_scene_drops_malformed_rows():
    parsed = parse_scene({
        "version": 1, "status": "accepted", "activeWindowId": "a", "truncated": True,
        "windows": [{"id": "a", "title": "A", "appId": "x", "region": [0, 0, 2, 1], "menuService": ":1.2",
                     "menuPath": "/m", "active": True}, {"title": "no id"}, "junk"],
        "containers": [{"id": "c", "name": "N", "renamed": True, "activeTab": 1,
                        "tabs": [{"index": 1, "name": "T", "renamed": True, "windowIds": ["a", 7]}, {"name": "x"}]}],
    })
    assert [window.id for window in parsed.windows] == ["a"]
    assert parsed.windows[0].region is None and parsed.windows[0].menu_service == ":1.2"
    assert parsed.containers[0].tabs == (SceneTab(1, "T", ("a",), True),) and parsed.truncated
    assert parse_scene({"status": "denied"}) is None
