from __future__ import annotations

from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gabbee.app_paths import AppPaths
from gabbee.config import AppConfig
from gabbee.controller import GabbeeController
from gabbee.macro_runtime import MacroResult
from gabbee.models import DeliveryResult, TranscriptionResult
from gabbee.window_commands import CommandRequest, parse_window_command


class WindowCommandParserTests(unittest.TestCase):
    def test_composes_operation_target_fraction_and_region(self) -> None:
        cases = {
            "maximize current window": ("maximize", {"kind": "current"}, {"fraction": 0.9}),
            "maximize Firefox to 90 percent": ("maximize", {"kind": "window", "name": "Firefox"}, {"fraction": 0.9}),
            "put current window in top left quadrant": ("place", {"kind": "current"}, {"region": [0.0, 0.0, 0.5, 0.5]}),
            "place window Firefox in left third": ("place", {"kind": "window", "name": "Firefox"}, {"region": [0.0, 0.0, 1 / 3, 1.0]}),
            "place 0.5 by 0.25 at 0.25, 0.5": ("place", {"kind": "current"}, {"region": [0.25, 0.5, 0.5, 0.25]}),
            "resize split to 70 percent": ("resize-split", {"kind": "current"}, {"ratio": 0.7}),
            "activate tab 3": ("activate-tab", {"kind": "current"}, {"index": 3}),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                outcome = parse_window_command(text)
                self.assertTrue(outcome.recognized)
                self.assertEqual(outcome.request, CommandRequest(*expected))

    def test_parses_target_names_and_composable_actions(self) -> None:
        cases = {
            "close window called Inbox": ("close", {"kind": "window", "name": "Inbox"}, {}),
            "shade container named Research": ("shade", {"kind": "container", "name": "Research"}, {}),
            "uniconify current": ("uniconify", {"kind": "current"}, {}),
            "fullscreen current window": ("fullscreen", {"kind": "current"}, {"enabled": True}),
            "exit fullscreen": ("fullscreen", {"kind": "current"}, {"enabled": False}),
            "set color to #aabbcc": ("color", {"kind": "current"}, {"value": "#aabbcc"}),
            "rename container Research to Planning": ("rename", {"kind": "container", "name": "Research"}, {"name": "Planning"}),
            "group window to right of container named Research": (
                "group-tile", {"kind": "current"}, {"destination": {"kind": "container", "name": "Research"}, "direction": "right"}
            ),
            "group current window with container Research as tab": (
                "group-tab", {"kind": "current"}, {"destination": {"kind": "container", "name": "Research"}}
            ),
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                outcome = parse_window_command(text)
                self.assertTrue(outcome.recognized)
                self.assertEqual(outcome.request, CommandRequest(*expected))

    def test_launch_uses_an_injected_installed_entry_id(self) -> None:
        outcome = parse_window_command("launch Kate", applications={"Kate": "org.kde.kate.desktop"})
        self.assertEqual(
            outcome.request,
            CommandRequest("launch", {"kind": "current"}, {"desktopEntryId": "org.kde.kate.desktop", "placement": "independent"}),
        )
        self.assertIn("installed application", parse_window_command("launch Unknown").message)
        placed = parse_window_command(
            "launch Kate in the left half of container Research",
            applications={"Kate": "org.kde.kate.desktop"},
        )
        self.assertEqual(placed.request.arguments["containerName"], "Research")

    def test_recognized_malformed_or_unsupported_words_are_consumed(self) -> None:
        for text in ("maximize 500 percent", "resize split to 100 percent", "group current", "color neon"):
            with self.subTest(text=text):
                outcome = parse_window_command(text)
                self.assertTrue(outcome.recognized)
                self.assertIsNone(outcome.request)
                self.assertTrue(outcome.message)

    def test_ordinary_speech_is_not_a_window_command(self) -> None:
        self.assertFalse(parse_window_command("please delete the last paragraph").recognized)
        self.assertFalse(parse_window_command("I want a window seat").recognized)


class _Recorder:
    def __init__(self) -> None:
        self.is_recording = False
        self.path: Path | None = None

    def start(self, path: Path, source_name: str | None = None) -> None:
        self.is_recording = True
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"test wav")

    def stop(self) -> Path:
        self.is_recording = False
        assert self.path is not None
        return self.path

    def cancel(self) -> None:
        self.is_recording = False
        if self.path:
            self.path.unlink(missing_ok=True)


class _Sink:
    def __init__(self) -> None:
        self.text: list[str] = []
        self.keys: list[str] = []

    def deliver(self, text: str) -> DeliveryResult:
        self.text.append(text)
        return DeliveryResult(ok=True, method="test", detail="ok")

    def deliver_key(self, key: str) -> DeliveryResult:
        self.keys.append(key)
        return DeliveryResult(ok=True, method="test", detail="ok")


class _Transcriber:
    provider_name = "test"

    def __init__(self, text: str) -> None:
        self.text = text

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        return TranscriptionResult(self.text, "test", "en")


class _Broker:
    context_id = "context-1"

    def __init__(self, capabilities: list[str], result: dict[str, object] | None = None) -> None:
        self.advertised = capabilities
        self.result = result or {"status": "accepted", "message": "Done."}
        self.requests: list[dict[str, object]] = []
        self.cancelled: list[str] = []

    def begin(self, callback) -> None:
        callback({"status": "accepted", "contextId": self.context_id, "capabilities": self.advertised})

    def execute_blocking(self, context_id: str, request: dict[str, object]) -> dict[str, object]:
        self.requests.append(request)
        return self.result

    def cancel(self, context_id: str | None = None) -> None:
        self.cancelled.append(context_id or self.context_id)

    def cancel_blocking(self, context_id: str) -> dict[str, str]:
        self.cancelled.append(context_id)
        return {"status": "cancelled"}


class WindowCommandDispatchTests(unittest.TestCase):
    def _controller(self, text: str, broker: _Broker):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        config = AppConfig(
            paths=AppPaths(config_dir=root / "config", state_dir=root / "state", cache_dir=root / "cache", runtime_dir=root / "runtime"),
            env_file=root / ".env", env_values={}, stt_provider="mock", language_code="en",
            elevenlabs_model_id="scribe_v2", elevenlabs_base_url="https://api.elevenlabs.io/v1",
            audio_source=None, sample_rate=16000, fallback_sink="clipboard", ui_title="Gabbee",
        )
        sink = _Sink()
        controller = GabbeeController(config, recorder=_Recorder(), transcriber=_Transcriber(text), sink=sink)
        controller.set_window_management_client(broker)
        return controller, sink

    def test_capture_finishes_before_recording_starts(self) -> None:
        order: list[str] = []
        broker = _Broker(["maximize"])
        broker.begin = lambda callback: (order.append("capture"), callback({"status": "accepted", "contextId": "ctx", "capabilities": ["maximize"]}))
        controller, _sink = self._controller("maximize current window", broker)
        original_start = controller.recorder.start
        controller.recorder.start = lambda *args, **kwargs: (order.append("listen"), original_start(*args, **kwargs))
        controller.start_command()
        self.assertEqual(order[:2], ["capture", "listen"])
        controller.cancel()

    def test_release_before_capture_reply_cancels_without_listening(self) -> None:
        broker = _Broker(["maximize"])
        pending = []
        broker.begin = lambda callback: pending.append(callback)
        controller, _sink = self._controller("maximize current window", broker)
        controller.start_command()
        controller.stop()
        pending[0]({"status": "accepted", "contextId": "late-context", "capabilities": ["maximize"]})
        self.assertFalse(controller.recorder.is_recording)
        self.assertIn("late-context", broker.cancelled)

    def test_supported_request_executes_as_semantic_json(self) -> None:
        broker = _Broker(["maximize"])
        controller, sink = self._controller("maximize current window", broker)
        controller.start_command()
        controller.stop()
        controller.wait_for_background(timeout=2)
        self.assertEqual(broker.requests[0]["operation"], "maximize")
        self.assertEqual(broker.requests[0]["arguments"], {"fraction": 0.9})
        self.assertEqual(sink.text, [])
        self.assertEqual(sink.keys, [])
        self.assertIn("accepted", controller.macro_progress)

    def test_unsupported_recognized_request_is_visible_and_never_typed(self) -> None:
        broker = _Broker(["focus"])
        controller, sink = self._controller("maximize current window", broker)
        controller.start_command()
        controller.stop()
        controller.wait_for_background(timeout=2)
        self.assertEqual(broker.requests, [])
        self.assertTrue(broker.cancelled)
        self.assertEqual(sink.text, [])
        self.assertEqual(sink.keys, [])
        self.assertIn("not supported", controller.macro_progress)

    def test_ambiguous_target_result_is_visible_and_never_typed(self) -> None:
        broker = _Broker(["focus"], {"status": "ambiguous", "message": "More than one window matches.", "candidates": ["Editor", "Editor 2"]})
        controller, sink = self._controller("focus Editor", broker)
        controller.start_command()
        controller.stop()
        controller.wait_for_background(timeout=2)
        self.assertEqual(len(broker.requests), 1)
        self.assertEqual(sink.text, [])
        self.assertEqual(sink.keys, [])
        self.assertIn("Editor, Editor 2", controller.macro_progress)

    def test_malformed_recognized_request_is_consumed_without_dictation(self) -> None:
        broker = _Broker(["maximize"])
        controller, sink = self._controller("maximize 500 percent", broker)
        controller.start_command()
        controller.stop()
        controller.wait_for_background(timeout=2)
        self.assertEqual(broker.requests, [])
        self.assertEqual(sink.text, [])
        self.assertEqual(sink.keys, [])
        self.assertIn("10%", controller.macro_progress)

    def test_saved_custom_command_precedes_native_parser(self) -> None:
        broker = _Broker(["maximize"])
        controller, sink = self._controller("maximize current window", broker)
        entry = SimpleNamespace(spoken="maximize current window")
        controller.command_dispatcher = SimpleNamespace(
            resolve=lambda *_: SimpleNamespace(entry=entry),
            dispatch=lambda *_: MacroResult(True, 1, 1, "saved command"),
        )
        controller.start_command()
        controller.stop()
        controller.wait_for_background(timeout=2)
        self.assertEqual(broker.requests, [])
        self.assertTrue(broker.cancelled)
        self.assertEqual(sink.text, [])
        self.assertEqual(sink.keys, [])
