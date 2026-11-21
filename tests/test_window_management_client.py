from __future__ import annotations

import json
from pathlib import Path
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QByteArray, QEventLoop, QObject, QTimer, pyqtClassInfo, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication
from PyQt6.QtDBus import QDBusConnection
from gabbee.window_management_client import (
    INTERFACE, PATH, SERVICE, VOICE_SERVICE, WindowManagementClient,
)


@pyqtClassInfo("D-Bus Interface", INTERFACE)
class _Endpoint(QObject):
    """Private-bus protocol endpoint used to test the live QtDBus client."""

    begin_entered = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.begins = 0
        self.executes: list[tuple[str, dict]] = []
        self.cancels: list[str] = []
        self.hold_begin = False

    @pyqtSlot(result=QByteArray)
    def BeginCommand(self) -> QByteArray:
        self.begins += 1
        if self.hold_begin:
            self.begin_entered.emit()
            loop = QEventLoop()
            QTimer.singleShot(150, loop.quit)
            loop.exec()
        # Like the real broker: a new capture replaces this provider's old one.
        self.live_context = f"ctx-{self.begins}"
        result = {"version": 1, "status": "accepted", "contextId": self.live_context,
                  "windowId": "w-captured", "capabilities": ["focus", "maximize"]}
        return QByteArray(json.dumps(result).encode())

    @pyqtSlot(str, QByteArray, result=QByteArray)
    def ExecuteCommand(self, context_id: str, request: QByteArray) -> QByteArray:
        decoded = json.loads(bytes(request).decode())
        self.executes.append((context_id, decoded))
        if context_id != getattr(self, "live_context", context_id):
            return QByteArray(json.dumps({"version": 1, "status": "stale", "message": "expired"}).encode())
        self.live_context = ""  # single use
        return QByteArray(json.dumps({"version": 1, "status": "accepted", "message": "Done."}).encode())

    @pyqtSlot(str, result=QByteArray)
    def CancelCommand(self, context_id: str) -> QByteArray:
        self.cancels.append(context_id)
        return QByteArray(json.dumps({"version": 1, "status": "cancelled", "message": "Cancelled."}).encode())

    @pyqtSlot(result=QByteArray)
    def DescribeScene(self) -> QByteArray:
        self.describes = getattr(self, "describes", 0) + 1
        # Larger than a command result (8 KiB) on purpose: scenes may be.
        windows = [{"id": f"w-{n}", "title": "T" * 120, "appId": "app", "containerId": "", "active": n == 0,
                    "region": [0, 0, 0.5, 1]} for n in range(64)]
        return QByteArray(json.dumps({"version": 1, "status": "accepted", "message": "",
                                      "activeWindowId": "w-0", "windows": windows, "containers": []}).encode())


@pyqtClassInfo("D-Bus Interface", INTERFACE)
class _OldEndpoint(QObject):
    """A broker from before DescribeScene existed."""

    @pyqtSlot(result=QByteArray)
    def BeginCommand(self) -> QByteArray:
        return QByteArray(json.dumps({"version": 1, "status": "accepted", "contextId": "ctx-old",
                                      "capabilities": ["focus"]}).encode())


class WindowManagementClientBusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["window-client-tests"])

    def setUp(self) -> None:
        self.voice = QDBusConnection.sessionBus()
        self.server = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, "gabbee-window-test-server")
        self.assertTrue(self.voice.isConnected())
        self.assertTrue(self.server.isConnected())
        self.assertTrue(self.voice.registerService(VOICE_SERVICE))
        self.endpoint = _Endpoint()
        self.assertTrue(self.server.registerService(SERVICE))
        self.assertTrue(self.server.registerObject(PATH, self.endpoint, QDBusConnection.RegisterOption.ExportAllSlots))
        self.client = WindowManagementClient(self.voice)
        self.addCleanup(self.client.close)

    def tearDown(self) -> None:
        self.server.unregisterObject(PATH)
        self.server.unregisterService(SERVICE)
        self.voice.unregisterService(VOICE_SERVICE)
        QDBusConnection.disconnectFromBus("gabbee-window-test-server")

    def _await(self, start) -> dict:
        loop = QEventLoop()
        result: list[dict] = []
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(1500)
        start(lambda value: (result.append(value), loop.quit()))
        loop.exec()
        self.assertTrue(result, "D-Bus request did not complete")
        return result[0]

    def _spin_until(self, predicate, timeout: float = 1.5) -> bool:
        deadline = time.monotonic() + timeout
        while not predicate() and time.monotonic() < deadline:
            loop = QEventLoop()
            QTimer.singleShot(10, loop.quit)
            loop.exec()
        return predicate()

    def test_begin_execute_uses_voice_owner_and_sends_typed_payload_once(self) -> None:
        capture = self._await(self.client.begin)
        self.assertEqual(capture["contextId"], "ctx-1")
        self.assertEqual(self.client.capabilities, frozenset({"focus", "maximize"}))
        request = {"version": 1, "operation": "maximize", "target": {"kind": "current"}, "arguments": {"fraction": 0.9}}
        result = self._await(lambda done: self.client.execute(capture["contextId"], request, done))
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(self.endpoint.executes, [("ctx-1", request)])
        self.assertEqual(self.client.context_id, "")
        stale = self._await(lambda done: self.client.execute(capture["contextId"], request, done))
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(len(self.endpoint.executes), 1)

    def test_cancel_consumes_context_and_stale_execute_is_not_replayed(self) -> None:
        capture = self._await(self.client.begin)
        cancelled = self._await(lambda done: self.client.cancel(capture["contextId"], done))
        self.assertEqual(cancelled["status"], "cancelled")
        stale = self._await(lambda done: self.client.execute(capture["contextId"], {"version": 1}, done))
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(self.endpoint.cancels, ["ctx-1"])
        self.assertEqual(self.endpoint.executes, [])

    def test_voice_owner_loss_invalidates_the_live_context(self) -> None:
        capture = self._await(self.client.begin)
        self.assertEqual(self.client.context_id, capture["contextId"])
        lost: list[str] = []
        self.client.owner_lost.connect(lost.append)
        self.voice.unregisterService(VOICE_SERVICE)
        self.assertTrue(self._spin_until(lambda: bool(lost)))
        self.assertEqual(self.client.context_id, "")
        self.assertEqual(self.client.capabilities, frozenset())

    def test_describe_reads_a_large_scene_without_creating_a_context(self) -> None:
        result = self._await(self.client.describe)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(len(result["windows"]), 64)
        self.assertEqual(self.client.context_id, "")
        self.assertEqual((self.endpoint.describes, self.endpoint.begins), (1, 0))

    def test_describe_is_denied_for_a_connection_that_does_not_own_voice(self) -> None:
        stranger = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, "gabbee-window-test-stranger2")
        client = WindowManagementClient(stranger)
        try:
            self.assertEqual(self._await(client.describe)["status"], "denied")
            self.assertEqual(getattr(self.endpoint, "describes", 0), 0)
        finally:
            client.close()
            QDBusConnection.disconnectFromBus("gabbee-window-test-stranger2")

    def test_describe_on_an_older_broker_is_unavailable_not_an_error(self) -> None:
        self.server.unregisterObject(PATH)
        old = _OldEndpoint()
        self.assertTrue(self.server.registerObject(PATH, old, QDBusConnection.RegisterOption.ExportAllSlots))
        self.assertEqual(self._await(self.client.describe)["status"], "unavailable")
        self.assertEqual(self._await(self.client.begin)["status"], "accepted")

    def test_blocking_calls_from_a_worker_thread_use_one_context_per_request(self) -> None:
        import threading

        outcome: dict = {}

        def work() -> None:
            outcome["scene"] = self.client.describe_blocking()
            first = self.client.begin_blocking()
            outcome["first"] = self.client.execute_blocking(first["contextId"], {
                "version": 1, "operation": "focus", "target": {"kind": "window", "id": "w-1"}, "arguments": {}})
            second = self.client.begin_blocking()
            outcome["second"] = self.client.execute_blocking(second["contextId"], {
                "version": 1, "operation": "maximize", "target": {"kind": "current"}, "arguments": {"fraction": 0.9}})
            outcome["contexts"] = (first["contextId"], second["contextId"])

        worker = threading.Thread(target=work)
        worker.start()
        self.assertTrue(self._spin_until(lambda: not worker.is_alive(), timeout=10))
        worker.join()
        self.assertEqual(outcome["scene"]["status"], "accepted")
        self.assertEqual(outcome["contexts"], ("ctx-1", "ctx-2"))
        self.assertEqual([context for context, _request in self.endpoint.executes], ["ctx-1", "ctx-2"])
        self.assertEqual((outcome["first"]["status"], outcome["second"]["status"]), ("accepted", "accepted"))
        self.assertEqual(self.client.begin_blocking()["status"], "unavailable")  # refused on the UI thread

    def _plan(self, steps, capture_window="w-captured"):
        """Run a plan through the real executor, gateway and client."""
        import threading
        from gabbee.assistant.aliases import WindowAliases
        from gabbee.assistant.executor import Backends, PlanExecutor
        from gabbee.assistant.plan import Plan
        from gabbee.assistant.snapshot import DesktopSnapshot
        from gabbee.assistant.window_gateway import Capture, WindowGateway

        hotkey = self._await(self.client.begin)
        self.assertEqual(hotkey["status"], "accepted")
        gateway = WindowGateway(lambda: self.client, sleep=lambda _seconds: None)
        executor = PlanExecutor(Backends(windows=gateway, aliases=WindowAliases(), apps=None, files=None,
                                         system=None, agent=None, menu=None))
        outcome: dict = {}

        def work() -> None:
            snapshot = DesktopSnapshot(scene=gateway.scene(), capture=Capture(
                hotkey["contextId"], capture_window, "", frozenset(hotkey["capabilities"])))
            outcome["report"] = executor.run(Plan(tuple(steps)), snapshot)

        worker = threading.Thread(target=work)
        worker.start()
        self.assertTrue(self._spin_until(lambda: not worker.is_alive(), timeout=15))
        worker.join()
        return hotkey["contextId"], outcome["report"]

    def test_plan_spends_the_hotkey_capture_first_then_fresh_contexts(self) -> None:
        from gabbee.assistant.plan import Step

        hotkey, report = self._plan([Step("maximize", target="current", number=0.9), Step("focus", target="w2")])
        self.assertTrue(report.ok, report.summary)
        self.assertEqual([context for context, _request in self.endpoint.executes], [hotkey, "ctx-2"])
        self.assertEqual(self.endpoint.executes[0][1]["target"], {"kind": "current"})
        self.assertEqual(self.endpoint.executes[1][1]["target"], {"kind": "window", "id": "w-1"})

    def test_plan_that_starts_elsewhere_retires_the_hotkey_capture_and_still_works(self) -> None:
        # The regression the review found: the broker keeps one context per
        # provider, so "focus the editor and maximize this window" must not
        # try to spend the hotkey capture after the focus step replaced it.
        from gabbee.assistant.plan import Step

        hotkey, report = self._plan([Step("focus", target="w2"), Step("maximize", target="current", number=1.0)])
        self.assertTrue(report.ok, report.summary)
        self.assertEqual(self.endpoint.cancels, [hotkey])
        self.assertEqual([context for context, _request in self.endpoint.executes], ["ctx-2", "ctx-3"])
        self.assertEqual(self.endpoint.executes[1][1]["target"], {"kind": "window", "id": "w-captured"})

    def test_non_voice_unique_connection_is_denied_before_begin(self) -> None:
        stranger = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus, "gabbee-window-test-stranger")
        client = WindowManagementClient(stranger)
        try:
            result = self._await(client.begin)
            self.assertEqual(result["status"], "denied")
            self.assertEqual(self.endpoint.begins, 0)
        finally:
            client.close()
            QDBusConnection.disconnectFromBus("gabbee-window-test-stranger")

    def test_close_settles_held_begin_once_and_cancels_its_late_capture(self) -> None:
        self.endpoint.hold_begin = True
        results: list[dict] = []
        self.endpoint.begin_entered.connect(self.client.close)
        self.client.begin(results.append)
        self.assertTrue(self._spin_until(lambda: bool(results)))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "unavailable")
        self.assertTrue(self._spin_until(lambda: bool(self.endpoint.cancels)))
        self.assertEqual(self.endpoint.cancels, ["ctx-1"])
        self.assertEqual(len(results), 1)
        self.assertEqual(self.client.context_id, "")
        self.assertEqual(self.client.capabilities, frozenset())
        stale = self._await(lambda done: self.client.execute("ctx-1", {"version": 1}, done))
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(self.endpoint.executes, [])

    def test_broker_replacement_settles_begin_and_never_replays_to_new_owner(self) -> None:
        self.endpoint.hold_begin = True
        replacement = QDBusConnection.connectToBus(
            QDBusConnection.BusType.SessionBus,
            "gabbee-window-test-replacement",
        )
        replacement_endpoint = _Endpoint()
        self.assertTrue(replacement.isConnected())
        self.assertTrue(replacement.registerObject(
            PATH,
            replacement_endpoint,
            QDBusConnection.RegisterOption.ExportAllSlots,
        ))
        results: list[dict] = []

        def replace_broker() -> None:
            self.assertTrue(self.server.unregisterService(SERVICE))
            self.assertTrue(replacement.registerService(SERVICE))

        self.endpoint.begin_entered.connect(replace_broker)
        self.client.begin(results.append)
        self.assertTrue(self._spin_until(lambda: bool(results)))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "unavailable")
        self.assertTrue(self._spin_until(lambda: bool(self.endpoint.cancels)))
        self.assertEqual(self.endpoint.cancels, ["ctx-1"])
        self.assertEqual(replacement_endpoint.begins, 0)
        self.assertEqual(replacement_endpoint.executes, [])
        self.assertEqual(self.client.context_id, "")
        self.assertEqual(self.client.capabilities, frozenset())
        stale = self._await(lambda done: self.client.execute("ctx-1", {"version": 1}, done))
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(len(results), 1)
        replacement.unregisterObject(PATH)
        replacement.unregisterService(SERVICE)
        QDBusConnection.disconnectFromBus("gabbee-window-test-replacement")


    def test_voice_owner_replacement_retires_held_begin_before_late_reply(self) -> None:
        self.endpoint.hold_begin = True
        replacement = QDBusConnection.connectToBus(
            QDBusConnection.BusType.SessionBus,
            "gabbee-voice-test-replacement",
        )
        self.assertTrue(replacement.isConnected())
        results: list[dict] = []

        def replace_voice() -> None:
            self.assertTrue(self.voice.unregisterService(VOICE_SERVICE))
            self.assertTrue(replacement.registerService(VOICE_SERVICE))

        self.endpoint.begin_entered.connect(replace_voice)
        self.client.begin(results.append)
        self.assertTrue(self._spin_until(lambda: bool(results)))
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["status"], "unavailable")
        self.assertTrue(self._spin_until(lambda: bool(self.endpoint.cancels)))
        self.assertEqual(self.endpoint.cancels, ["ctx-1"])
        self.assertEqual(self.client.context_id, "")
        self.assertEqual(self.client.capabilities, frozenset())
        stale = self._await(lambda done: self.client.execute("ctx-1", {"version": 1}, done))
        self.assertEqual(stale["status"], "stale")
        self.assertEqual(self.endpoint.executes, [])
        self.assertEqual(len(results), 1)
        replacement.unregisterService(VOICE_SERVICE)
        QDBusConnection.disconnectFromBus("gabbee-voice-test-replacement")


if __name__ == "__main__":
    unittest.main()
