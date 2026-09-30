from __future__ import annotations

import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QByteArray, QEventLoop, QObject, QTimer, pyqtClassInfo, pyqtSlot
from PyQt6.QtWidgets import QApplication
from PyQt6.QtDBus import QDBusConnection
from gabbee.window_management_client import (
    INTERFACE, PATH, SERVICE, VOICE_SERVICE, WindowManagementClient,
)


@pyqtClassInfo("D-Bus Interface", INTERFACE)
class _Endpoint(QObject):
    """Private-bus protocol endpoint used to test the live QtDBus client."""

    def __init__(self) -> None:
        super().__init__()
        self.begins = 0
        self.executes: list[tuple[str, dict]] = []
        self.cancels: list[str] = []

    @pyqtSlot(result=QByteArray)
    def BeginCommand(self) -> QByteArray:
        self.begins += 1
        result = {"version": 1, "status": "accepted", "contextId": f"ctx-{self.begins}", "capabilities": ["focus", "maximize"]}
        return QByteArray(json.dumps(result).encode())

    @pyqtSlot(str, QByteArray, result=QByteArray)
    def ExecuteCommand(self, context_id: str, request: QByteArray) -> QByteArray:
        decoded = json.loads(bytes(request).decode())
        self.executes.append((context_id, decoded))
        return QByteArray(json.dumps({"version": 1, "status": "accepted", "message": "Done."}).encode())

    @pyqtSlot(str, result=QByteArray)
    def CancelCommand(self, context_id: str) -> QByteArray:
        self.cancels.append(context_id)
        return QByteArray(json.dumps({"version": 1, "status": "cancelled", "message": "Cancelled."}).encode())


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
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(500)
        loop.exec()
        self.assertEqual(self.client.context_id, "")
        self.assertTrue(lost)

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
