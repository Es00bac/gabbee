"""A portal-ended shortcut Session comes back without Gabbee restarting.

Regression gate for "the hotkeys for dictation stop working sometimes": the
portal ended Gabbee's Session (frontend restart, desktop retirement) and
Gabbee, which never listened, kept a dead binding until the watchdog killed
it. No bus, portal or desktop is contacted; GLib timers are patched.
"""
from __future__ import annotations

from pathlib import Path
import os
import sys
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gabbee.ui import global_shortcuts
from gabbee.ui.global_shortcuts import PortalPushToTalkBinding, PortalShortcutSpec

SESSION = "/org/freedesktop/portal/desktop/session/1_234/gabbee_session_shortcuts"


class FakeBus:
    def __init__(self) -> None:
        self.receivers: list[dict] = []
        self.closed = False

    def get_unique_name(self) -> str:
        return ":1.234"

    def add_signal_receiver(self, handler, **kwargs) -> None:
        self.receivers.append({"handler": handler, **kwargs})

    def close(self) -> None:
        self.closed = True


class FakePortal:
    def __init__(self) -> None:
        self.created = 0
        self.listed = 0
        self.bound = 0

    def CreateSession(self, options):
        self.created += 1
        return None

    def ListShortcuts(self, _session, _options):
        self.listed += 1
        return None

    def BindShortcuts(self, _session, _shortcuts, _parent, _options):
        self.bound += 1
        return None


def binding_with(events: list) -> PortalPushToTalkBinding:
    def spec(shortcut_id: str, text: str) -> PortalShortcutSpec:
        return PortalShortcutSpec(
            shortcut_id,
            text,
            shortcut_id,
            lambda: None,
            lambda: None,
            lambda ok, message: events.append((shortcut_id, ok, message)),
        )

    binding = PortalPushToTalkBinding(
        shortcut_specs=[spec("dictation_push_to_talk", "Media Next"), spec("command_push_to_talk", "Media Stop")]
    )
    binding._bus = FakeBus()
    binding._portal = lambda: binding._fake_portal
    binding._fake_portal = FakePortal()
    binding._session_handle = SESSION
    binding._registered_ids = {"dictation_push_to_talk", "command_push_to_talk"}
    binding._registered = True
    return binding


class PortalSessionRecoveryTests(unittest.TestCase):
    def test_desktop_closing_the_session_recreates_it(self) -> None:
        events: list = []
        binding = binding_with(events)
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds", return_value=7) as timer:
            binding._on_session_closed({}, path=SESSION)
        self.assertIsNone(binding._session_handle)
        self.assertEqual(binding._registered_ids, set())
        self.assertFalse(binding._registered)
        self.assertEqual(timer.call_args.args[0], 1)
        self.assertTrue(events and all(not ok for _id, ok, _message in events))
        self.assertIn("restoring Media Next", events[0][2])
        # The timer re-creates the Session with the same pinned token.
        timer.call_args.args[1]()
        self.assertEqual(binding._fake_portal.created, 1)

    def test_closed_signal_for_another_session_is_ignored(self) -> None:
        binding = binding_with([])
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds") as timer:
            binding._on_session_closed({}, path=SESSION.replace("1_234", "1_999"))
        self.assertEqual(binding._session_handle, SESSION)
        timer.assert_not_called()

    def test_portal_frontend_restart_recreates_the_session(self) -> None:
        binding = binding_with([])
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds", return_value=3) as timer:
            binding._on_portal_owner_changed("org.freedesktop.portal.Desktop", ":1.5", ":1.9")
        self.assertIsNone(binding._session_handle)
        timer.assert_called_once()
        # A frontend appearing while no Session existed is not a loss.
        fresh = binding_with([])
        fresh._session_handle = None
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds") as timer:
            fresh._on_portal_owner_changed("org.freedesktop.portal.Desktop", "", ":1.9")
        timer.assert_not_called()

    def test_refused_session_backs_off_and_success_resets(self) -> None:
        binding = binding_with([])
        delays = []

        def schedule(delay, _callback):
            delays.append(delay)
            return len(delays)

        with patch.object(global_shortcuts.GLib, "timeout_add_seconds", side_effect=schedule):
            binding._on_session_closed({}, path=SESSION)
            for _ in range(7):
                binding._reconnect()  # the timer fired: CreateSession again
                binding._on_create_session_response(2, {})  # still refused
            self.assertEqual(delays, [1, 2, 5, 10, 30, 60, 60, 60])
            self.assertEqual(binding._fake_portal.created, 7)
            binding._reconnect()
            binding._on_create_session_response(0, {"session_handle": SESSION})
            self.assertEqual(binding._fake_portal.listed, 1)
            binding._on_list_shortcuts_response(
                0, {"shortcuts": [("dictation_push_to_talk", {}), ("command_push_to_talk", {})]}
            )
        self.assertEqual(binding._session_handle, SESSION)
        self.assertEqual(binding._registered_ids, {"dictation_push_to_talk", "command_push_to_talk"})
        self.assertFalse(binding._reconnecting)
        self.assertEqual(binding._reconnect_attempts, 0)
        self.assertEqual(len(delays), 8)

    def test_declined_rebind_is_never_asked_again_from_here(self) -> None:
        binding = binding_with([])
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds", return_value=1):
            binding._on_session_closed({}, path=SESSION)
        binding._reconnect_source = None
        binding._session_handle = SESSION
        binding._bind_shortcuts_done = False  # a re-bind was asked
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds") as timer:
            binding._on_bind_shortcuts_response(1, {})  # the user declined
            binding._create_session_done = False
            binding._on_create_session_response(2, {})
        timer.assert_not_called()
        self.assertFalse(binding._reconnecting)

    def test_initial_refusal_keeps_the_old_single_attempt(self) -> None:
        binding = binding_with([])
        binding._session_handle = None
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds") as timer:
            binding._on_create_session_response(2, {})
        timer.assert_not_called()

    def test_closed_binding_never_reconnects(self) -> None:
        binding = binding_with([])
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds", return_value=4), patch.object(
            global_shortcuts.GLib, "source_remove"
        ) as remove:
            binding._on_session_closed({}, path=SESSION)
            binding.close()
            remove.assert_called_once_with(4)
        binding._reconnect()
        self.assertEqual(binding._fake_portal.created, 0)
        with patch.object(global_shortcuts.GLib, "timeout_add_seconds") as timer:
            binding._session_handle = SESSION
            binding._on_session_closed({}, path=SESSION)
        timer.assert_not_called()

    def test_each_binding_owns_and_closes_a_private_connection(self) -> None:
        binding = binding_with([])
        bus = FakeBus()
        loop = MagicMock()
        with patch.object(global_shortcuts.dbus, "SessionBus", return_value=bus) as session_bus, patch.object(
            global_shortcuts, "DBusGMainLoop"
        ), patch.object(global_shortcuts.GLib, "MainLoop", return_value=loop), patch.object(
            global_shortcuts.GLib, "idle_add"
        ):
            binding._run_loop()
        session_bus.assert_called_once_with(private=True)
        loop.run.assert_called_once()
        self.assertTrue(bus.closed)
        self.assertIsNone(binding._bus)
        signals = {(r["signal_name"], r.get("dbus_interface")) for r in bus.receivers}
        self.assertIn(("Closed", "org.freedesktop.portal.Session"), signals)
        self.assertIn(("NameOwnerChanged", "org.freedesktop.DBus"), signals)
        owner = next(r for r in bus.receivers if r["signal_name"] == "NameOwnerChanged")
        self.assertEqual(owner["arg0"], "org.freedesktop.portal.Desktop")


if __name__ == "__main__":
    unittest.main()
