from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

from gabbee.app_paths import AppPaths
from gabbee.assistant.aliases import WindowAliases
from gabbee.assistant.anthropic_messages import AnthropicInterpreter
from gabbee.assistant.codex_app_server import CodexAppServerInterpreter
from gabbee.assistant.executor import Backends
from gabbee.assistant.interpreters import InterpreterError
from gabbee.assistant.plan import StepResult
from gabbee.assistant.service import AssistantOutcome, MacroInteraction, VoiceAssistant, build_interpreter
from gabbee.assistant.window_gateway import Capture, Scene, SceneWindow
from gabbee.config import AppConfig
from gabbee.controller import GabbeeController
from gabbee.models import ClickAction, ControllerState, PressKeysAction, TranscriptionResult, TypeTextAction
from gabbee.utterance_queue import UtteranceJob

from test_assistant_executor import FakeGateway, Recorder


def step(tool, **fields):
    row = {key: None for key in ("target", "destination", "name", "text", "number", "region", "direction", "enabled")}
    row.update(fields, tool=tool)
    return row


class FakeInterpreter:
    name = "fake"
    label = "Fake model"

    def __init__(self, reply=None, error=None, usable=(True, "")):
        self.reply = reply
        self.error = error
        self.usable = usable
        self.calls = []
        self.prewarmed = 0
        self.closed = 0

    def available(self):
        return self.usable

    def prewarm(self):
        self.prewarmed += 1

    def close(self):
        self.closed += 1

    def interpret(self, instructions, request, schema, timeout):
        self.calls.append((instructions, request, schema, timeout))
        if self.error:
            raise self.error
        return self.reply if isinstance(self.reply, str) else json.dumps(self.reply)


def scene():
    return Scene(windows=(SceneWindow("id-a", "Editor", "kate", active=True), SceneWindow("id-b", "Docs", "firefox")),
                 active_window_id="id-a")


def assistant(interpreter=None, *, enabled=True, gateway=None):
    statuses = []
    gateway = gateway or FakeGateway([scene()])
    backends = Backends(windows=gateway, aliases=WindowAliases(), apps=Recorder(), files=Recorder(),
                        system=Recorder(), agent=Recorder(), menu=Recorder(), interaction=Recorder())
    backends.apps.entries = lambda: []          # type: ignore[attr-defined]
    backends.apps.candidates = lambda transcript, extra_ids=(): []  # type: ignore[attr-defined]
    backends.files.known_folders = lambda: {"downloads": "/d"}  # type: ignore[attr-defined]
    backends.system.status = lambda: {"volume": 50}             # type: ignore[attr-defined]
    backends.agent.documents = lambda: []                       # type: ignore[attr-defined]
    made = VoiceAssistant(enabled=enabled, interpreter=interpreter, backends=backends,
                          on_status=lambda message, failed: statuses.append((message, failed)), timeout=7.0)
    return made, gateway, backends, statuses


CAPTURE = Capture("hotkey", "id-a", "", frozenset({"focus", "place", "close"}))


class VoiceAssistantTests(unittest.TestCase):
    def test_offline_phrase_runs_without_the_model_or_the_scene(self):
        fake = FakeInterpreter()
        made, gateway, backends, statuses = assistant(fake)
        gateway.scenes = []  # reading the scene would return None; it must not be needed
        outcome = made.fast("volume up", CAPTURE)
        self.assertEqual(outcome, AssistantOutcome(True, True, "change_volume done"))
        self.assertEqual(fake.calls, [])
        self.assertEqual(statuses, [("change_volume done", False)])
        self.assertEqual(gateway.retired, ["hotkey"])
        self.assertIsNone(made.fast("put the editor next to the browser", CAPTURE))

    def test_offline_placement_spends_the_hotkey_capture(self):
        made, gateway, _backends, _statuses = assistant(None)
        self.assertTrue(made.fast("move window to the north west quadrant", CAPTURE).ok)
        self.assertEqual(gateway.requests, [("place", {"kind": "current"}, {"region": [0.0, 0.0, 0.5, 0.5]}, "hotkey")])

    def test_model_plan_is_validated_and_executed_with_references(self):
        fake = FakeInterpreter({"steps": [step("focus", target="w2"), step("volume_set", number=30)], "say": ""})
        made, gateway, backends, statuses = assistant(fake)
        outcome = made.interpret("switch to the docs and set volume to thirty", CAPTURE)
        self.assertTrue(outcome.handled and outcome.ok)
        self.assertEqual(gateway.requests, [("focus", {"kind": "window", "id": "id-b"}, {}, "")])
        self.assertEqual(backends.system.calls[0][:2], ("set_volume", (30.0,)))
        instructions, request, schema, timeout = fake.calls[0]
        self.assertIn("NORTH-WEST", instructions)
        self.assertIn('"ref":"w2"', request)
        self.assertNotIn("id-b", request)
        self.assertIn("switch to the docs", request)
        self.assertEqual(timeout, 7.0)
        self.assertEqual(statuses[0], ("Working out the command…", False))
        made.interpret("again", CAPTURE)
        self.assertIn("switch to the docs and set volume to thirty", fake.calls[1][1])  # recent commands

    def test_unavailable_or_failing_model_hands_back_to_the_legacy_path(self):
        for fake in (None, FakeInterpreter(usable=(False, "signed out")),
                     FakeInterpreter(error=InterpreterError("offline"))):
            made, gateway, _backends, _statuses = assistant(fake)
            outcome = made.interpret("do something clever", CAPTURE)
            self.assertFalse(outcome.handled)
            self.assertEqual(gateway.retired, [])  # the capture is still the legacy path's to use
        made, _gateway, _backends, _statuses = assistant(FakeInterpreter({"steps": []}), enabled=False)
        self.assertFalse(made.interpret("volume up", CAPTURE).handled)
        self.assertIsNone(made.fast("volume up", CAPTURE))

    def test_bad_or_empty_plans_are_consumed_with_a_message_and_do_nothing(self):
        for reply, fragment in (("not json", "did not understand"),
                                ({"steps": [step("launch")], "say": ""}, "did not understand"),
                                ({"steps": [], "say": "Which editor: Kate or Notes?"}, "Which editor"),
                                ({"steps": [], "say": ""}, "did not catch")):
            made, gateway, backends, statuses = assistant(FakeInterpreter(reply))
            outcome = made.interpret("mumble", CAPTURE)
            self.assertTrue(outcome.handled)
            self.assertFalse(outcome.ok)
            self.assertIn(fragment, outcome.message)
            self.assertEqual(gateway.requests, [])
            self.assertEqual(gateway.retired, ["hotkey"])
            self.assertTrue(statuses[-1][1])

    def test_close_of_a_window_that_was_not_named_is_refused(self):
        fake = FakeInterpreter({"steps": [step("close", target="w2")], "say": ""})
        made, gateway, _backends, _statuses = assistant(fake)
        outcome = made.interpret("close the editor", CAPTURE)  # w2 is "Docs" in firefox
        self.assertFalse(outcome.ok)
        self.assertIn("did not name it", outcome.message)
        self.assertEqual(gateway.requests, [])

    def test_hostile_replies_and_broken_helpers_never_leak_the_capture(self):
        made, gateway, _backends, _statuses = assistant(FakeInterpreter("[" * 100_000))
        self.assertFalse(made.interpret("mumble", CAPTURE).ok)
        self.assertEqual(gateway.retired, ["hotkey"])

        made, gateway, backends, _statuses = assistant(FakeInterpreter({"steps": [], "say": ""}))
        gateway.scene = lambda: (_ for _ in ()).throw(RuntimeError("bus gone"))
        outcome = made.interpret("mumble", CAPTURE)
        self.assertTrue(outcome.handled)
        self.assertIn("RuntimeError", outcome.message)
        self.assertEqual(gateway.retired, ["hotkey"])
        self.assertTrue(made.fast("switch to bob", Capture("h2", "", "")) is None)

    def test_a_hostile_say_is_only_ever_displayed(self):
        shown = []
        payload = "--address=unixexec:path=/bin/sh,argv1=-c,argv2=touch /tmp/pwned"
        made, _gateway, _backends, _statuses = assistant(FakeInterpreter({"steps": [], "say": payload}))
        made._notify = lambda message, failed: shown.append(message)
        made.interpret("mumble", CAPTURE)
        self.assertEqual(shown, [payload])

    def test_destructive_plan_without_spoken_evidence_is_refused(self):
        fake = FakeInterpreter({"steps": [step("close", target="w2")], "say": ""})
        made, gateway, _backends, _statuses = assistant(fake)
        outcome = made.interpret("focus the docs", CAPTURE)
        self.assertTrue(outcome.handled)
        self.assertFalse(outcome.ok)
        self.assertIn("will not close", outcome.message)
        self.assertEqual(gateway.requests, [])
        made, gateway, _backends, _statuses = assistant(fake)
        self.assertTrue(made.interpret("close the docs", CAPTURE).ok)
        self.assertEqual(gateway.requests[0][0], "close")

    def test_results_are_announced_except_silent_offline_successes(self):
        shown = []
        made, _gateway, _backends, _statuses = assistant(
            FakeInterpreter({"steps": [step("volume_set", number=30)], "say": ""}))
        made._notify = lambda message, failed: shown.append((message, failed))
        made.fast("volume up", CAPTURE)
        self.assertEqual(shown, [])
        made.interpret("set the volume to thirty", CAPTURE)
        self.assertEqual(shown, [("set_volume done", False)])
        made.backends.system.ok = False
        made.fast("volume up", CAPTURE)
        self.assertEqual(shown[-1], ("change_volume failed", True))

    def test_only_plausible_and_running_apps_are_listed_unless_a_launch_matches_nothing(self):
        from gabbee.assistant.apps import AppCatalog, AppEntry

        entries = [AppEntry("firefox.desktop", "Firefox"), AppEntry("kate.desktop", "Kate"),
                   AppEntry("gimp.desktop", "GIMP"), AppEntry("org.qinda.QindaCalc.desktop", "QindaCalc")]
        fake = FakeInterpreter({"steps": [], "say": "x"})
        made, _gateway, backends, _statuses = assistant(fake)
        backends.apps = AppCatalog(loader=lambda: entries)

        def listed(command):
            made.interpret(command, CAPTURE)
            request = fake.calls[-1][1]
            return [row[1] for row in json.loads(request.split("\n")[1]).get("apps", [])]

        self.assertEqual(listed("put the gimp window on the left"), ["GIMP", "Kate", "Firefox"])
        self.assertEqual(listed("open kinda calc"), ["QindaCalc", "Kate", "Firefox"])
        self.assertEqual(listed("open the spreadsheet thing"), ["Firefox", "Kate", "GIMP", "QindaCalc"])
        self.assertEqual(listed("make it bigger"), ["Kate", "Firefox"])

    def test_notifier_modes_and_replacement(self):
        import subprocess
        from gabbee.assistant.feedback import Notifier

        calls = []

        def runner(argv):
            calls.append(list(argv))
            return subprocess.CompletedProcess(argv, 0, "u 41\n", "")

        notifier = Notifier(runner=runner, which=lambda name: f"/usr/bin/{name}")
        notifier.show("Opened Firefox.", failed=False)
        notifier.show("--address=unixexec:path=/bin/sh <a href='x'>Which</a>\none?", failed=True)
        self.assertEqual(calls[0][:4], ["/usr/bin/busctl", "--user", "--", "call"])
        self.assertEqual(calls[0][9:14], ["Gabbee", "0", "gabbee", "Voice command", "Opened Firefox."])
        self.assertEqual(calls[1][10], "41")  # replaces the earlier bubble
        self.assertEqual(calls[1][12], "Voice command not done")
        # Option-looking, markup-bearing text stays one escaped data argument
        # after the "--" terminator.
        self.assertEqual(calls[1][13], "--address=unixexec:path=/bin/sh &lt;a href='x'&gt;Which&lt;/a&gt; one?")
        self.assertLess(calls[1].index("--"), calls[1].index(calls[1][13]))
        quiet = Notifier(mode="failures", runner=runner, which=lambda name: f"/usr/bin/{name}")
        quiet.show("fine", failed=False)
        Notifier(mode="none", runner=runner, which=lambda name: name).show("x", failed=True)
        Notifier(runner=runner, which=lambda _name: None).show("x", failed=True)
        self.assertEqual(len(calls), 2)

    def test_lifecycle_and_description(self):
        fake = FakeInterpreter()
        made, _gateway, _backends, _statuses = assistant(fake)
        made.prewarm()
        made.close()
        self.assertEqual((fake.prewarmed, fake.closed), (1, 1))
        self.assertEqual(made.describe(), "Fake model")
        self.assertEqual(assistant(FakeInterpreter(usable=(False, "signed out")))[0].describe(),
                         "Fake model: signed out")
        self.assertEqual(assistant(None)[0].describe(), "offline phrases only")
        self.assertEqual(assistant(fake, enabled=False)[0].describe(), "off")

    def test_macro_interaction_maps_to_existing_actions(self):
        ran = []

        class Result:
            ok = True
            detail = ""

        port = MacroInteraction(lambda action: (ran.append(action), Result())[1])
        self.assertTrue(port.press_keys("ctrl+t").ok and port.type_text("hi").ok and port.click("OK").ok)
        self.assertEqual(ran, [PressKeysAction("ctrl+t"), TypeTextAction("hi"), ClickAction("OK")])
        failing = MacroInteraction(lambda _action: (_ for _ in ()).throw(RuntimeError("busy")))
        self.assertEqual(failing.press_keys("x"), StepResult(False, "busy"))


def config(root: Path, **overrides) -> AppConfig:
    return AppConfig(
        paths=AppPaths(config_dir=root / "config", state_dir=root / "state", cache_dir=root / "cache",
                       runtime_dir=root / "runtime"),
        env_file=root / ".env", env_values={}, stt_provider="mock", language_code="en",
        elevenlabs_model_id="scribe_v2", elevenlabs_base_url="https://api.elevenlabs.io/v1",
        audio_source=None, sample_rate=16000, fallback_sink="none", ui_title="Gabbee", **overrides)


class StubAssistant:
    enabled = True

    def __init__(self, fast=None, interpreted=AssistantOutcome(True, True, "done")):
        self.fast_result = fast
        self.interpreted = interpreted
        self.calls = []
        self.prewarmed = 0
        self.closed = 0

    def prewarm(self):
        self.prewarmed += 1

    def close(self):
        self.closed += 1

    def fast(self, text, capture):
        self.calls.append(("fast", text, capture))
        return self.fast_result

    def interpret(self, text, capture):
        self.calls.append(("interpret", text, capture))
        return self.interpreted


class ControllerOrderingTests(unittest.TestCase):
    def controller(self, stub, root):
        class Recorder_:
            is_recording = False

        controller = GabbeeController(config(Path(root)), recorder=Recorder_(), transcriber=object(),
                                      sink=object(), assistant=stub)
        self.addCleanup(controller.shutdown)
        return controller

    def job(self, context_id="ctx"):
        return UtteranceJob(sequence=1, audio_path=None, app_context=None, profile_name="", command_mode=True,
                            window_command_context_id=context_id, window_command_capabilities=("focus",))

    def test_configuration_defaults_keep_the_assistant_off(self):
        with tempfile.TemporaryDirectory() as root:
            made = config(Path(root))
            self.assertFalse(made.assistant_enabled)
            self.assertEqual((made.assistant_provider, made.assistant_codex_model, made.assistant_anthropic_model),
                             ("codex", "gpt-5.6-luna", "claude-haiku-5-5"))
            controller = GabbeeController(made, recorder=type("R", (), {"is_recording": False})(),
                                          transcriber=object(), sink=object())
            self.addCleanup(controller.shutdown)
            self.assertFalse(controller.assistant.enabled)
            self.assertFalse(controller._dispatch_assistant("volume up", self.job()))
            self.assertIsInstance(build_interpreter(made), CodexAppServerInterpreter)
            self.assertIsInstance(build_interpreter(config(Path(root), assistant_provider="anthropic")),
                                  AnthropicInterpreter)
            self.assertIsNone(build_interpreter(config(Path(root), assistant_provider="none")))

    def test_offline_grammar_wins_then_exact_legacy_then_the_model(self):
        with tempfile.TemporaryDirectory() as root:
            stub = StubAssistant(fast=AssistantOutcome(True, True, "ok"))
            controller = self.controller(stub, root)
            controller.window_command_session._captures["ctx"] = ("win-1", "cont-1")
            self.assertTrue(controller._dispatch_assistant("volume up", self.job()))
            kind, _text, capture = stub.calls[0]
            self.assertEqual(kind, "fast")
            self.assertEqual(capture, Capture("ctx", "win-1", "cont-1", frozenset({"focus"})))
            self.assertEqual(len(stub.calls), 1)

            stub = StubAssistant()
            controller = self.controller(stub, root)
            for exact in ("minimize", "maximize current window to 80 percent", "show numbers", "click 12",
                          "scroll down", "click save", "next tab"):
                self.assertFalse(controller._dispatch_assistant(exact, self.job()), exact)
            self.assertEqual([call[0] for call in stub.calls], ["fast"] * 7)

            for flexible in ("focus firefox", "open downloads please", "rename this to Bob",
                             "move it over by the editor", "launch kate on the right", "what is this"):
                stub.calls.clear()
                self.assertTrue(controller._dispatch_assistant(flexible, self.job()), flexible)
                self.assertEqual([call[0] for call in stub.calls], ["fast", "interpret"])

    def test_model_declining_falls_through_to_the_legacy_path(self):
        with tempfile.TemporaryDirectory() as root:
            stub = StubAssistant(interpreted=AssistantOutcome(False, False, "offline"))
            controller = self.controller(stub, root)
            self.assertFalse(controller._dispatch_assistant("focus firefox", self.job()))

    def test_command_key_prewarms_and_shutdown_closes(self):
        with tempfile.TemporaryDirectory() as root:
            stub = StubAssistant()
            controller = GabbeeController(config(Path(root)), recorder=type("R", (), {
                "is_recording": False, "start": lambda self, *a, **k: None})(), transcriber=object(),
                sink=object(), assistant=stub)
            controller.start_command()
            self.assertEqual(stub.prewarmed, 1)
            controller.shutdown()
            self.assertEqual(stub.closed, 1)


if __name__ == "__main__":
    unittest.main()
