from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gabbee.push_to_talk import PushToTalkBindings


class RecordingController:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def start(self) -> None:
        self.calls.append("start")

    def start_command(self) -> None:
        self.calls.append("start_command")

    def stop(self) -> None:
        self.calls.append("stop")


class PushToTalkTests(unittest.TestCase):
    def _bindings(self, command: str = "Media Stop") -> tuple[PushToTalkBindings, RecordingController]:
        controller = RecordingController()
        return PushToTalkBindings(
            controller,
            toggle_shortcut="Media Previous",
            command_shortcut=command,
        ), controller

    def test_hold_and_release_dictates_once(self) -> None:
        bindings, controller = self._bindings()
        bindings._press_dictation()
        bindings._release_dictation()
        self.assertEqual(controller.calls, ["start", "stop"])

    def test_a_repeating_held_key_does_not_restart_capture(self) -> None:
        # The portal repeats Activated while a key is held. Without the latch
        # each repeat restarts capture and the recording so far is discarded.
        bindings, controller = self._bindings()
        bindings._press_dictation()
        bindings._press_dictation()
        bindings._press_dictation()
        bindings._release_dictation()
        self.assertEqual(controller.calls, ["start", "stop"])

    def test_release_without_press_does_nothing(self) -> None:
        bindings, controller = self._bindings()
        bindings._release_dictation()
        self.assertEqual(controller.calls, [])

    def test_command_key_starts_command_mode(self) -> None:
        bindings, controller = self._bindings()
        bindings._press_command()
        bindings._release_command()
        self.assertEqual(controller.calls, ["start_command", "stop"])

    def test_specs_carry_both_shortcuts(self) -> None:
        bindings, _ = self._bindings()
        ids = [spec.shortcut_id for spec in bindings.specs()]
        self.assertEqual(ids, ["dictation_push_to_talk", "command_push_to_talk"])
        self.assertEqual(bindings.specs()[0].shortcut_text, "Media Previous")

    def test_command_shortcut_is_optional(self) -> None:
        bindings, _ = self._bindings(command="")
        self.assertEqual(len(bindings.specs()), 1)

    def test_rebinding_clears_a_held_key(self) -> None:
        # A shortcut changed mid-hold must not leave the latch set, or the
        # next press is swallowed and dictation never starts again.
        bindings, controller = self._bindings()
        bindings._press_dictation()
        bindings.apply("Media Next", "Media Stop")
        bindings._press_dictation()
        self.assertEqual(controller.calls, ["start", "start"])
