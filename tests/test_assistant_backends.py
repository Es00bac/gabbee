from __future__ import annotations

import json
from pathlib import Path
import subprocess

from gabbee.assistant.aliases import WindowAliases
from gabbee.assistant.app_menu import AppMenu, MenuItem, clean_label
from gabbee.assistant.apps import AppCatalog, AppEntry
from gabbee.assistant.files import FileActions, folder_key
from gabbee.assistant.qindatk_agent import QindaTkAgent
from gabbee.assistant.system_controls import SystemControls


class Runner:
    """Records argv and answers from a table keyed by a substring of argv."""

    def __init__(self, answers=None, default=(0, "", "")):
        self.calls: list[list[str]] = []
        self.answers = answers or {}
        self.default = default

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        joined = " ".join(argv)
        for needle, answer in self.answers.items():
            if needle in joined:
                if isinstance(answer, list):
                    answer = answer.pop(0) if len(answer) > 1 else answer[0]
                code, out, err = answer
                return subprocess.CompletedProcess(argv, code, out, err)
        return subprocess.CompletedProcess(argv, *self.default)


def which(name):
    return f"/usr/bin/{name}"


# -- files ---------------------------------------------------------------------

def files(tmp_path: Path, runner=None) -> FileActions:
    for name in ("Downloads", ".local/bin", ".local/share/Trash/files"):
        (tmp_path / name).mkdir(parents=True)
    (tmp_path / "notes.txt").write_text("x")
    return FileActions(home=tmp_path, runner=runner or Runner(), user_dir=lambda _name: None)


def test_spoken_folder_names():
    assert folder_key("my Downloads folder") == "downloads"
    assert folder_key("user's local binary directory") == "local_bin"
    assert folder_key("recycle bin") == "trash" and folder_key("photos") == "pictures"
    assert folder_key("bin") == ""  # ambiguous with ~/.local/bin: left to the interpreter
    assert folder_key("firefox") == ""


def test_open_known_folder_trash_and_paths(tmp_path, monkeypatch):
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    runner = Runner()
    actions = files(tmp_path, runner)
    assert actions.open_folder("downloads").ok
    assert runner.calls[-1][1:] == ["open", str(tmp_path / "Downloads")]
    assert actions.open_folder("trash").ok
    assert runner.calls[-1][-1] == str(tmp_path / ".local/share/Trash/files")
    assert actions.open_folder("", "~/.local/bin").ok and runner.calls[-1][-1] == str(tmp_path / ".local/bin")
    assert actions.open_path("notes.txt").ok and runner.calls[-1][-1] == str(tmp_path / "notes.txt")
    assert actions.resolve_folder("trash").endswith("Trash/files")
    assert set(actions.known_folders()) >= {"home", "downloads", "local_bin", "trash", "root"}


def test_missing_and_hostile_paths_are_refused_without_running_anything(tmp_path):
    runner = Runner()
    actions = files(tmp_path, runner)
    assert not actions.open_folder("music").ok                 # not present on this account
    assert not actions.open_folder("", "~/nope").ok
    assert not actions.open_path("--help").ok
    assert not actions.open_folder("", "notes.txt").ok         # a file is not a folder
    script = tmp_path / "tool.txt"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    (tmp_path / "launcher.desktop").write_text("[Desktop Entry]\n")
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh" / "config").write_text("x")
    (tmp_path / "page.html").write_text("<script>")
    (tmp_path / "macro.docm").write_text("x")
    for refused in ("tool.txt", "launcher.desktop", ".ssh/config", "/etc/hostname", "page.html", "macro.docm"):
        assert not actions.open_path(refused).ok, refused
    assert runner.calls == []


def test_empty_trash_uses_gio_and_reports_failure(tmp_path):
    runner = Runner()
    assert files(tmp_path, runner).empty_trash().ok
    assert runner.calls[-1][1:] == ["trash", "--empty"]
    failing = Runner(default=(1, "", "denied"))
    result = FileActions(home=tmp_path, runner=failing, user_dir=lambda _name: None).empty_trash()
    assert not result.ok and result.detail == "denied"


# -- system ----------------------------------------------------------------------

BRIGHTNESS = json.dumps({"type": "(ustta(sbbu))", "data": [[1, "epoch-1", 1, 7, [
    ["conn:DP-3", True, True, 10000], ["conn:HDMI-A-1", True, True, 5000], ["conn:eDP-1", False, False, 0]]]]})


def test_volume_set_change_and_mute():
    runner = Runner({"get-volume": (0, "Volume: 0.80\n", "")})
    controls = SystemControls(runner=runner, which=which, backlight_root=Path("/nonexistent"))
    assert controls.volume() == (80, False)
    assert controls.set_volume(140).detail == "Volume 100%."
    assert ["/usr/bin/wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "100%"] in runner.calls
    assert controls.change_volume(-30).detail == "Volume 50%."
    assert controls.set_mute(None, microphone=True).ok
    assert ["/usr/bin/wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "toggle"] in runner.calls
    muted = SystemControls(runner=Runner({"get-volume": (0, "Volume: 0.30 [MUTED]\n", "")}), which=which)
    assert muted.set_mute(True).detail == "Sound muted."


def test_brightness_sets_every_capable_display_and_never_blacks_out():
    runner = Runner({"GetBrightness": (0, BRIGHTNESS, ""), "SetOutputBrightness": (0, "{}", "")})
    controls = SystemControls(runner=runner, which=which, backlight_root=Path("/nonexistent"))
    assert controls.brightness() == 75
    assert controls.set_brightness(0).detail == "Brightness 5%."
    writes = [call for call in runner.calls if "SetOutputBrightness" in call]
    assert [call[-4:] for call in writes] == [["epoch-1", "7", "conn:DP-3", "500"],
                                             ["epoch-1", "7", "conn:HDMI-A-1", "500"]]
    # Every busctl call ends its options before the first data argument.
    for call in runner.calls:
        if call[0].endswith("busctl"):
            marker = call.index("--")
            assert all(argument.startswith("--") for argument in call[1:marker])
            assert call[marker + 1] in {"call", "get-property"}
    assert controls.change_brightness(10).detail == "Brightness 85%."


def test_laptop_backlight_goes_through_logind(tmp_path):
    panel = tmp_path / "amdgpu_bl1"
    panel.mkdir()
    (panel / "brightness").write_text("128\n")
    (panel / "max_brightness").write_text("255\n")
    runner = Runner({"GetBrightness": (1, "", "no such name")})
    controls = SystemControls(runner=runner, which=which, backlight_root=tmp_path)
    assert controls.brightness() == 50
    assert controls.set_brightness(40).ok
    assert runner.calls[-1][-6:] == ["SetBrightness", "ssu", "backlight", "amdgpu_bl1", "102"][-6:] or \
        runner.calls[-1][-4:] == ["ssu", "backlight", "amdgpu_bl1", "102"]
    nothing = SystemControls(runner=Runner(default=(1, "", "")), which=which, backlight_root=Path("/nonexistent"))
    assert not nothing.set_brightness(50).ok and not nothing.change_brightness(5).ok


def test_media_prefers_the_playing_player_and_lock_falls_back():
    names = json.dumps({"type": "as", "data": [["org.freedesktop.DBus", "org.mpris.MediaPlayer2.mpv",
                                                "org.mpris.MediaPlayer2.firefox.instance_1"]]})
    runner = Runner({
        "ListNames": (0, names, ""),
        "MediaPlayer2.mpv /org/mpris/MediaPlayer2 org.mpris.MediaPlayer2.Player PlaybackStatus":
            (0, json.dumps({"type": "s", "data": "Playing"}), ""),
        "PlaybackStatus": (0, json.dumps({"type": "s", "data": "Paused"}), ""),
    })
    controls = SystemControls(runner=runner, which=which)
    assert controls.media("next").detail == "Next sent to mpv."
    assert runner.calls[-1][-4:] == ["org.mpris.MediaPlayer2.mpv", "/org/mpris/MediaPlayer2",
                                      "org.mpris.MediaPlayer2.Player", "Next"]
    assert not SystemControls(runner=Runner({"ListNames": (0, json.dumps({"data": [[]]}), "")}),
                              which=which).media("play").ok
    locked = Runner({"RequestLock": (0, json.dumps({"type": "b", "data": [True]}), "")})
    assert SystemControls(runner=locked, which=which).lock_screen().ok and len(locked.calls) == 1
    fallback = Runner({"RequestLock": (1, "", "x")})
    assert SystemControls(runner=fallback, which=which).lock_screen().ok
    assert fallback.calls[-1] == ["/usr/bin/loginctl", "lock-session"]


# -- applications ------------------------------------------------------------------

ENTRIES = [
    AppEntry("firefox-bin.desktop", "Firefox", "Web Browser", ("internet",), "/usr/share/applications/firefox-bin.desktop"),
    AppEntry("org.qindaqt.SystemMonitor.desktop", "System Monitor", "", (), "/a/sm.desktop"),
    AppEntry("org.kde.kate.desktop", "Kate", "Text Editor", ("editor",), ""),
]


def test_candidates_and_identity_lookup():
    catalog = AppCatalog(loader=lambda: list(ENTRIES), runner=Runner(), which=which)
    assert catalog.candidates("open fire fox please")[0].desktop_id == "firefox-bin.desktop"
    assert catalog.candidates("start the system monitor")[0].name == "System Monitor"
    assert catalog.candidates("open my text editor")[0].name == "Kate"
    assert catalog.candidates("lock the screen") == []
    assert [entry.name for entry in catalog.candidates("nothing", extra_ids=["org.kde.kate"])] == ["Kate"]
    assert catalog.by_id("FIREFOX-BIN").name == "Firefox" and catalog.by_id("rm") is None


def test_launch_runs_only_installed_entries_in_their_own_scope():
    runner = Runner()
    catalog = AppCatalog(loader=lambda: list(ENTRIES), runner=runner, which=which)
    assert catalog.launch("firefox-bin.desktop").detail == "Opened Firefox."
    argv = runner.calls[-1]
    assert argv[:5] == ["/usr/bin/systemd-run", "--user", "--scope", "--quiet", "--collect"]
    assert argv[5].startswith("--unit=app-gabbee-firefox_bin-") and argv[6:] == [
        "--", "/usr/bin/gio", "launch", "/usr/share/applications/firefox-bin.desktop"]
    assert catalog.launch("org.kde.kate").ok and runner.calls[-1][-2:] == ["/usr/bin/gtk-launch", "org.kde.kate"]
    before = len(runner.calls)
    assert not catalog.launch("evil; rm -rf ~").ok and len(runner.calls) == before
    assert not AppCatalog(loader=lambda: list(ENTRIES), runner=Runner(default=(1, "", "")), which=which).launch(
        "firefox-bin.desktop").ok


# -- QindaTK agent --------------------------------------------------------------------

def test_agent_documents_actions_and_invoke():
    actions = {"revision": "g7:abc", "actions": [
        {"id": "calc.set_cells", "description": "Set cells", "inputSchema": {"type": "object"}, "enabled": True},
        {"id": "calc.undo", "description": "Undo", "inputSchema": {}, "enabled": False, "disabled_reason": "Nothing to undo"}]}
    runner = Runner({
        "documents": (0, json.dumps({"documents": [
            {"document_id": "d-1", "title": "Budget", "type": "sheet", "access": "edit"},
            {"document_id": "d-2", "title": "Notes", "type": "text", "access": "read"}]}), ""),
        "actions d-1": (0, json.dumps(actions), ""),
        "invoke": (0, json.dumps({"status": "completed", "message": "2 cells changed"}), ""),
    })
    agent = QindaTkAgent(runner=runner, which=which)
    documents = agent.documents()
    assert [(d.title, d.access, len(d.actions)) for d in documents] == [("Budget", "edit", 2), ("Notes", "read", 0)]
    assert documents[0].revision == "g7:abc"
    result = agent.invoke("d-1", "calc.set_cells", '{"cells":{"B5":"2"}}')
    assert result.ok and result.detail == "2 cells changed"
    argv = runner.calls[-1]
    assert argv[1:6] == ["invoke", "d-1", "calc.set_cells", "--args", '{"cells":{"B5":"2"}}']
    assert argv[6:8] == ["--if-revision", "g7:abc"] and argv[9].startswith("gabbee-")
    agent.invoke("d-1", "calc.set_cells", "{}", seen_revision="g6:old")
    assert runner.calls[-1][6:8] == ["--if-revision", "g6:old"]   # the revision the model was shown
    before = len(runner.calls)
    assert not agent.invoke("--socket=/tmp/x", "calc.set_cells", "{}").ok
    assert not agent.invoke("d-1", "-h", "{}").ok and len(runner.calls) == before
    assert agent.invoke("d-1", "calc.undo", "{}").detail == "Nothing to undo"
    assert not agent.invoke("d-1", "calc.missing", "{}").ok
    assert QindaTkAgent(runner=runner, which=lambda _name: None).documents() == []


# -- application menu ------------------------------------------------------------------

class FakeMenu:
    def __init__(self):
        self.events = []
        self.shown = []

    def GetLayout(self, parent, _depth, _properties, timeout=None):
        tree = (0, {}, [
            (1, {"label": "_File", "children-display": "submenu"}, [
                (11, {"label": "_New Tab"}, []),
                (12, {"type": "separator"}, []),
                (13, {"label": "Save _As…"}, []),
                (14, {"label": "Print", "enabled": False}, []),
                (15, {"label": "Hidden", "visible": False}, []),
            ]),
            (2, {"label": "_Edit", "children-display": "submenu"}, []),
            (3, {"label": "_View", "children-display": "submenu"}, [(31, {"label": "Save As…"}, [])]),
        ])
        if parent == 2:
            return 1, (2, {"label": "_Edit"}, [(21, {"label": "_Undo"}, [])])
        return 1, tree

    def AboutToShow(self, item_id, timeout=None):
        self.shown.append(item_id)
        return True

    def Event(self, item_id, event, _data, _timestamp, timeout=None):
        self.events.append((int(item_id), event))


class FakeBus:
    closed = 0

    def close(self):
        FakeBus.closed += 1


def menu_with(fake: FakeMenu) -> AppMenu:
    menu = AppMenu(bus_factory=FakeBus)
    menu._interface = lambda _bus, _service, _path: fake  # type: ignore[method-assign]
    return menu


def test_menu_listing_fills_lazy_submenus_and_skips_separators():
    fake = FakeMenu()
    items = menu_with(fake).items(":1.42", "/MenuBar/1")
    assert [item.label for item in items] == ["File > New Tab", "File > Save As…", "File > Print",
                                              "Edit > Undo", "View > Save As…"]
    assert fake.shown == [2] and not items[2].enabled
    assert clean_label("Save _As…\x07") == "Save As…"
    assert AppMenu(bus_factory=FakeBus).items("not a bus name!", "/x") == []
    assert AppMenu(bus_factory=FakeBus).items(":1.2", "relative/path") == []


def test_menu_activation_matches_spoken_paths():
    fake = FakeMenu()
    menu = menu_with(fake)
    assert menu.activate(":1.42", "/MenuBar/1", "file > new tab").detail == "Chose File > New Tab."
    assert menu.activate(":1.42", "/MenuBar/1", "Edit, undo").ok
    assert menu.activate(":1.42", "/MenuBar/1", "undo").ok              # unique leaf
    assert fake.events == [(11, "clicked"), (21, "clicked"), (21, "clicked")]
    ambiguous = menu.activate(":1.42", "/MenuBar/1", "save as")
    assert not ambiguous.ok and "File > Save As…; View > Save As…" in ambiguous.detail
    assert "not available" in menu.activate(":1.42", "/MenuBar/1", "File > Print").detail
    assert "no menu item" in menu.activate(":1.42", "/MenuBar/1", "File > Explode").detail
    assert len(fake.events) == 3
    item, candidates = menu.resolve([MenuItem(1, ("File", "Export", "PDF"))], "file pdf")
    assert item is None and candidates == []


# -- window nicknames -------------------------------------------------------------------

def test_aliases_persist_replace_and_prune(tmp_path):
    store = tmp_path / "state" / "window-names.json"
    aliases = WindowAliases(store)
    assert aliases.assign("Bob", "w-1") and aliases.assign("Reference", "w-2")
    assert aliases.assign("Robert", "w-1")  # one name per window
    assert sorted(aliases.names()) == ["Reference", "Robert"] and aliases.window_for("bob") == ""
    assert WindowAliases(store).window_for("ROBERT") == "w-1"
    aliases.prune(["w-2"])
    assert aliases.names() == ["Reference"] and WindowAliases(store).names() == ["Reference"]
    assert aliases.forget("reference") and not aliases.forget("reference")
    assert not aliases.assign("", "w-3") and not aliases.assign("x", "")
    for reserved in ("w1", "c2.t3", "current", "this", "D1"):
        assert not aliases.assign(reserved, "w-9"), reserved
    store.write_text("{broken")
    assert WindowAliases(store).names() == []
