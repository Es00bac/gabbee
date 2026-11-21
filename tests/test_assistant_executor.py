from __future__ import annotations

from gabbee.assistant.aliases import WindowAliases
from gabbee.assistant.executor import Backends, PlanExecutor
from gabbee.assistant.plan import Plan, Step, StepResult
from gabbee.assistant.qindatk_agent import AgentDocument
from gabbee.assistant.snapshot import DesktopSnapshot
from gabbee.assistant.window_gateway import Capture, Scene, SceneContainer, SceneTab, SceneWindow

CAPS = frozenset({"focus", "place", "maximize", "rename", "rename-tab", "activate-tab", "group-tab",
                  "group-tile", "close", "minimize"})


class FakeGateway:
    def __init__(self, scenes=None, results=None):
        self.requests = []
        self.retired = []
        self.scenes = list(scenes or [])
        self.results = list(results or [])

    def scene(self):
        return self.scenes.pop(0) if len(self.scenes) > 1 else (self.scenes[0] if self.scenes else None)

    def request(self, operation, target, arguments, *, context_id=""):
        self.requests.append((operation, dict(target), dict(arguments), context_id))
        return self.results.pop(0) if self.results else {"status": "accepted"}

    def retire(self, context_id):
        self.retired.append(context_id)


class Recorder:
    def __init__(self, ok=True):
        self.calls = []
        self.ok = ok

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return StepResult(self.ok, f"{name} done" if self.ok else f"{name} failed")
        return call


def scene(extra=()):
    return Scene(
        windows=(
            SceneWindow("id-term", "zsh", "QQTerm", "cont-1", active=True, menu_service=":1.9", menu_path="/Menu"),
            SceneWindow("id-web", "Docs — Firefox", "firefox"),
            SceneWindow("id-edit", "notes.md", "TextEditor", "cont-1"),
            *extra,
        ),
        containers=(SceneContainer("cont-1", "Bob", renamed=True, active_tab=1, tabs=(
            SceneTab(1, "coding terminal", ("id-term",), True), SceneTab(2, "Tab 7", ("id-edit",)))),),
        active_window_id="id-web",
    )


def harness(gateway=None, *, capture_window="id-web", capture_container="", **overrides):
    gateway = gateway or FakeGateway([scene()])
    parts = {name: Recorder() for name in ("apps", "files", "system", "agent", "menu", "interaction")}
    parts.update(overrides)
    backends = Backends(windows=gateway, aliases=WindowAliases(), **parts)
    clock = iter(range(0, 10_000))
    executor = PlanExecutor(backends, sleep=lambda _seconds: None, clock=lambda: float(next(clock)))
    snapshot = DesktopSnapshot(scene=scene(), capture=Capture("hotkey", capture_window, capture_container, CAPS))
    return executor, gateway, backends, snapshot


def test_first_current_step_spends_the_hotkey_capture_and_later_steps_use_ids():
    executor, gateway, _backends, snapshot = harness()
    report = executor.run(Plan((
        Step("place", target="current", region=(0.0, 0.0, 0.5, 1.0)),
        Step("maximize", target="current", number=0.9),
        Step("focus", target="w3"),
    )), snapshot)
    assert report.ok
    assert gateway.requests == [
        ("place", {"kind": "current"}, {"region": [0.0, 0.0, 0.5, 1.0]}, "hotkey"),
        ("maximize", {"kind": "window", "id": "id-web"}, {"fraction": 0.9}, ""),
        ("focus", {"kind": "window", "id": "id-edit"}, {}, ""),
    ]
    assert gateway.retired == []  # spent, not cancelled


def test_unspent_hotkey_capture_is_retired():
    executor, gateway, backends, snapshot = harness()
    assert executor.run(Plan((Step("volume_set", number=40.0),)), snapshot).ok
    assert backends.system.calls[0][:2] == ("set_volume", (40.0,))
    assert gateway.retired == ["hotkey"]


def test_stops_at_first_failure_and_reports_the_step():
    gateway = FakeGateway([scene()], [{"status": "accepted"}, {"status": "stale", "message": "x"}])
    executor, gateway, backends, snapshot = harness(gateway)
    report = executor.run(Plan((Step("focus", target="w3"), Step("minimize", target="w1"),
                                Step("volume_set", number=10.0))), snapshot)
    assert not report.ok and report.summary.startswith("Step 2 of 3 failed")
    assert "say it again" in report.summary and backends.system.calls == []


def test_unknown_reference_never_becomes_a_request():
    executor, gateway, _backends, snapshot = harness()
    report = executor.run(Plan((Step("close", target="w42"),)), snapshot)
    assert not report.ok and "w42" in report.summary and gateway.requests == []


def test_tile_into_a_named_tab_shows_the_tab_first():
    executor, gateway, _backends, snapshot = harness()
    report = executor.run(Plan((Step("group_tile", target="current", destination="c1.t2", direction="right",
                                     number=0.3),)), snapshot)
    assert report.ok
    # Showing the tab is the plan's first broker request, and a fresh capture
    # replaces the hotkey's at the broker: the hotkey capture is retired, not
    # spent later on a request it could no longer serve.
    assert gateway.retired == ["hotkey"]
    assert gateway.requests == [
        ("activate-tab", {"kind": "container", "id": "cont-1"}, {"index": 2}, ""),
        ("group-tile", {"kind": "window", "id": "id-web"},
         {"destination": {"kind": "window", "id": "id-edit"}, "direction": "right", "ratio": 0.7}, ""),
    ]


def test_tiling_into_the_tab_that_is_already_showing_keeps_the_hotkey_capture():
    executor, gateway, _backends, snapshot = harness()
    assert executor.run(Plan((Step("group_tile", target="current", destination="c1.t1", direction="left"),)),
                        snapshot).ok
    assert gateway.requests == [
        ("group-tile", {"kind": "current"},
         {"destination": {"kind": "window", "id": "id-term"}, "direction": "left"}, "hotkey"),
    ]


def test_hotkey_capture_is_never_spent_after_another_broker_request():
    executor, gateway, _backends, snapshot = harness()
    report = executor.run(Plan((Step("focus", target="w3"), Step("maximize", target="current", number=1.0))),
                          snapshot)
    assert report.ok and gateway.retired == ["hotkey"]
    assert gateway.requests == [
        ("focus", {"kind": "window", "id": "id-edit"}, {}, ""),
        ("maximize", {"kind": "window", "id": "id-web"}, {"fraction": 1.0}, ""),
    ]


def test_group_tab_into_container_and_left_ratio_is_the_moved_share():
    executor, gateway, _backends, snapshot = harness()
    executor.run(Plan((Step("group_tab", target="w2", destination="c1"),
                       Step("group_tile", target="w2", destination="w1", direction="left", number=0.25))), snapshot)
    assert gateway.requests[0][:3] == ("group-tab", {"kind": "current"},
                                       {"destination": {"kind": "container", "id": "cont-1"}})
    assert gateway.requests[1][2]["ratio"] == 0.25


def test_tab_and_container_naming_and_recall():
    executor, gateway, _backends, snapshot = harness(capture_window="id-term", capture_container="cont-1")
    report = executor.run(Plan((
        Step("rename_tab", target="current", name="logs"),
        Step("rename_tab", target="c1.t2", name="notes"),
        Step("rename_container", target="current", name="Work"),
        Step("focus", target="c1.t2"),
        Step("activate_tab", target="c1", number=1.0),
    )), snapshot)
    assert report.ok
    assert gateway.requests == [
        ("rename-tab", {"kind": "current"}, {"name": "logs"}, "hotkey"),
        ("rename-tab", {"kind": "container", "id": "cont-1"}, {"name": "notes", "index": 2}, ""),
        ("rename", {"kind": "window", "id": "id-term"}, {"name": "Work"}, ""),
        ("activate-tab", {"kind": "container", "id": "cont-1"}, {"index": 2}, ""),
        # tab 1 is the one the scene shows as active: no request is sent
    ]


def test_renaming_a_container_for_a_free_window_explains_the_alternative():
    executor, gateway, _backends, snapshot = harness()
    report = executor.run(Plan((Step("rename_container", target="current", name="Work"),)), snapshot)
    assert not report.ok and "call this window" in report.summary and gateway.requests == []


def test_window_nicknames_are_stored_and_resolved():
    executor, gateway, backends, snapshot = harness()
    assert executor.run(Plan((Step("name_window", target="current", name="Reference"),)), snapshot).ok
    assert backends.aliases.window_for("reference") == "id-web"
    recalled = DesktopSnapshot(scene=scene(), capture=Capture("h2", "id-term", "cont-1", CAPS),
                               aliases={"Reference": "id-web"})
    executor.run(Plan((Step("focus", target="Reference"),)), recalled)
    assert gateway.requests[-1][:2] == ("focus", {"kind": "window", "id": "id-web"})
    assert executor.run(Plan((Step("forget_window_name", name="Reference"),)), recalled).ok
    assert not executor.run(Plan((Step("forget_window_name", name="Reference"),)), recalled).ok


def test_launch_places_the_window_that_arrives():
    arrived = SceneWindow("id-new", "Kate", "org.kde.kate")
    gateway = FakeGateway([scene(), scene(), scene((arrived,))])
    executor, gateway, backends, snapshot = harness(gateway)
    report = executor.run(Plan((Step("launch", name="org.kde.kate.desktop", region=(0.5, 0.0, 0.5, 1.0)),)), snapshot)
    assert report.ok and backends.apps.calls[0][:2] == ("launch", ("org.kde.kate.desktop",))
    assert gateway.requests == [("place", {"kind": "window", "id": "id-new"}, {"region": [0.5, 0.0, 0.5, 1.0]}, "")]


def test_launch_without_placement_does_not_read_the_scene_and_reports_a_missing_window():
    executor, gateway, _backends, snapshot = harness(FakeGateway([]))
    assert executor.run(Plan((Step("launch", name="kate.desktop"),)), snapshot).ok
    executor, gateway, _backends, snapshot = harness(FakeGateway([scene()]))
    report = executor.run(Plan((Step("launch", name="kate.desktop", number=0.9),)), snapshot)
    assert report.ok and "not appeared" in report.summary and gateway.requests == []


def test_files_system_menu_and_interaction_route_to_their_backends():
    executor, _gateway, backends, snapshot = harness(capture_window="id-term", capture_container="cont-1")
    report = executor.run(Plan((
        Step("open_folder", name="downloads"), Step("open_path", text="~/a.pdf"), Step("empty_trash"),
        Step("volume_change", number=-10.0), Step("mute", enabled=None), Step("mic_mute", enabled=True),
        Step("brightness_set", number=60.0), Step("brightness_change", number=10.0),
        Step("media", name="next"), Step("lock_screen"), Step("menu", text="File > Save As"),
        Step("press_keys", text="ctrl+t"), Step("type_text", text="hello"), Step("ui_click", name="OK"),
    )), snapshot)
    assert report.ok
    assert [call[0] for call in backends.files.calls] == ["open_folder", "open_path", "empty_trash"]
    assert [call[0] for call in backends.system.calls] == [
        "change_volume", "set_mute", "set_mute", "set_brightness", "change_brightness", "media", "lock_screen"]
    assert backends.system.calls[2][2] == {"microphone": True}
    assert backends.menu.calls == [("activate", (":1.9", "/Menu", "File > Save As"), {})]
    assert [call[0] for call in backends.interaction.calls] == ["press_keys", "type_text", "click"]


def test_menu_follows_a_focus_step_and_interaction_stops_when_focus_is_unknown():
    executor, _gateway, backends, snapshot = harness()  # captured window is the browser, which has no menu
    assert executor.run(Plan((Step("focus", target="w1"), Step("menu", text="File > New Tab"))), snapshot).ok
    assert backends.menu.calls == [("activate", (":1.9", "/Menu", "File > New Tab"), {})]

    executor, _gateway, backends, snapshot = harness()
    report = executor.run(Plan((Step("close", target="current"), Step("press_keys", text="ctrl+t"))), snapshot)
    assert not report.ok and "not ready" in report.summary and backends.interaction.calls == []

    executor, _gateway, backends, snapshot = harness()
    report = executor.run(Plan((Step("activate_tab", target="c1.t2"), Step("type_text", text="hi"))), snapshot)
    assert not report.ok and backends.interaction.calls == []


def test_keys_after_a_launch_wait_for_the_new_window_and_focus_it():
    arrived = SceneWindow("id-new", "Terminal", "org.qindaqt.qqterm")
    gateway = FakeGateway([scene(), scene(), scene((arrived,))])
    executor, gateway, backends, snapshot = harness(gateway)
    report = executor.run(Plan((Step("launch", name="org.qindaqt.QQTerm.desktop"),
                                Step("type_text", text="hello"))), snapshot)
    assert report.ok
    assert gateway.requests == [("focus", {"kind": "window", "id": "id-new"}, {}, "")]
    assert [call[0] for call in backends.interaction.calls] == ["type_text"]

    executor, gateway, backends, snapshot = harness(FakeGateway([scene()]))
    report = executor.run(Plan((Step("launch", name="kate.desktop"), Step("press_keys", text="ctrl+n"))), snapshot)
    assert not report.ok and backends.interaction.calls == []


def test_launch_never_places_an_ambiguous_newcomer():
    dialog = SceneWindow("id-d1", "Update available", "updater")
    other = SceneWindow("id-d2", "Something else", "other")
    executor, gateway, _backends, snapshot = harness(FakeGateway([scene(), scene((dialog, other))]))
    report = executor.run(Plan((Step("launch", name="kate.desktop", number=0.9),)), snapshot)
    assert report.ok and "not appeared" in report.summary and gateway.requests == []


def test_menu_needs_an_exported_menu_and_app_actions_need_edit_access():
    executor, _gateway, backends, snapshot = harness()  # current window id-web exports no menu
    assert "does not share its menu" in executor.run(Plan((Step("menu", text="File > Quit"),)), snapshot).summary
    document = AgentDocument("doc-1", "Budget", "sheet", "read")
    snapshot = DesktopSnapshot(scene=scene(), capture=Capture("h", "id-web", ""), documents=(document,))
    report = executor.run(Plan((Step("app_action", target="d1", name="calc.set_cells", text="{}"),)), snapshot)
    assert not report.ok and "only allows reading" in report.summary and backends.agent.calls == []
    editable = DesktopSnapshot(scene=scene(), capture=Capture("h", "id-web", ""),
                               documents=(AgentDocument("doc-1", "Budget", "sheet", "edit", "r7"),))
    assert executor.run(Plan((Step("app_action", target="d1", name="calc.set_cells", text='{"a":1}'),)), editable).ok
    assert backends.agent.calls == [("invoke", ("doc-1", "calc.set_cells", '{"a":1}'), {"seen_revision": "r7"})]


def test_a_backend_exception_is_a_failed_step_not_a_crash():
    class Broken:
        def set_volume(self, _number):
            raise RuntimeError("boom")

    executor, _gateway, _backends, snapshot = harness(system=Broken())
    report = executor.run(Plan((Step("volume_set", number=5.0),)), snapshot)
    assert not report.ok and "RuntimeError" in report.summary
