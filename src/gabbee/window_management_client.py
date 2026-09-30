"""Authenticated asynchronous client for QindaQt's native command broker."""

from __future__ import annotations

import json
import threading
from typing import Any, Callable

from PyQt6.QtCore import QByteArray, QObject, QThread, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import (
    QDBusConnection,
    QDBusMessage,
    QDBusPendingCallWatcher,
    QDBusPendingReply,
    QDBusServiceWatcher,
)


SERVICE = "org.qindaqt.Compositor"
PATH = "/org/qindaqt/WindowManagement"
INTERFACE = "org.qindaqt.WindowManagement1"
VOICE_SERVICE = "org.qindaqt.Voice1"
TIMEOUT_MS = 3_000


class WindowManagementClient(QObject):
    """Owns one-shot command contexts on the Voice1 connection.

    The caller supplies the exact Qt bus connection used to export Voice1.
    Methods are asynchronous and callbacks return bounded decoded JSON values.
    `execute_blocking` is only for Gabbee's transcription worker: it marshals
    the call onto this object's Qt thread and waits there without blocking UI.
    """

    _execute_requested = pyqtSignal(str, object, object)
    _cancel_requested = pyqtSignal(str, object)
    owner_lost = pyqtSignal(str)

    def __init__(self, connection: QDBusConnection, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.connection = connection
        self._context_id = ""
        self._capabilities: frozenset[str] = frozenset()
        self._closed = False
        self._execute_requested.connect(self._execute_from_thread)
        self._cancel_requested.connect(self._cancel_from_thread)
        self._watcher = QDBusServiceWatcher(SERVICE, connection, QDBusServiceWatcher.WatchModeFlag.WatchForRegistration | QDBusServiceWatcher.WatchModeFlag.WatchForUnregistration, self)
        self._watcher.addWatchedService(VOICE_SERVICE)
        self._watcher.serviceOwnerChanged.connect(self._on_owner_changed)

    @property
    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    @property
    def context_id(self) -> str:
        return self._context_id

    def _voice_owner_matches(self) -> bool:
        if self._closed or not self.connection.isConnected():
            return False
        unique = self.connection.baseService()
        if not unique or not unique.startswith(":"):
            return False
        try:
            owner = self.connection.interface().serviceOwner(VOICE_SERVICE)
            return owner.isValid() and owner.value() == unique
        except Exception:
            return False

    def begin(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Capture the foreground subject before the caller starts recording."""
        if not self._voice_owner_matches():
            callback({"status": "denied", "message": "Gabbee does not own the active Voice1 session."})
            return
        self._call("BeginCommand", [], lambda result: self._began(result, callback))

    def _began(self, result: dict[str, Any], callback: Callable[[dict[str, Any]], None]) -> None:
        if result.get("status") == "accepted":
            context_id = result.get("contextId")
            caps = result.get("capabilities")
            if not isinstance(context_id, str) or not context_id or not isinstance(caps, list) or not all(isinstance(x, str) for x in caps):
                callback({"status": "invalid", "message": "The window broker returned an invalid capture."})
                return
            self._context_id = context_id
            self._capabilities = frozenset(caps)
        else:
            self._context_id = ""
            self._capabilities = frozenset()
        callback(result)

    def execute(
        self,
        context_id: str,
        request: dict[str, Any],
        callback: Callable[[dict[str, Any]], None],
    ) -> None:
        """Submit once and forget the context before sending any bytes."""
        if not context_id or context_id != self._context_id:
            callback({"status": "stale", "message": "The captured command context is no longer current."})
            return
        self._context_id = ""
        self._capabilities = frozenset()
        try:
            encoded = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError):
            callback({"status": "invalid", "message": "The window command contains invalid text."})
            self.cancel(context_id)
            return
        if len(encoded) > 4096:
            callback({"status": "invalid", "message": "The window command is too large."})
            self.cancel(context_id)
            return
        self._call("ExecuteCommand", [context_id, encoded], callback)

    def cancel(
        self,
        context_id: str | None = None,
        callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        selected = context_id or self._context_id
        if selected == self._context_id:
            self._context_id = ""
            self._capabilities = frozenset()
        if not selected:
            if callback:
                callback({"status": "cancelled", "message": "No active command context."})
            return
        self._call("CancelCommand", [selected], callback or (lambda _result: None))

    def execute_blocking(self, context_id: str, request: dict[str, Any]) -> dict[str, Any]:
        """Marshal a worker-thread execute to Qt and return a bounded result."""
        if QThread.currentThread() == self.thread():
            return {"status": "unavailable", "message": "Window commands must run off the UI thread."}
        event = threading.Event()
        result: list[dict[str, Any]] = []

        def completed(value: dict[str, Any]) -> None:
            result.append(value)
            event.set()

        self._execute_requested.emit(context_id, request, completed)
        if not event.wait((TIMEOUT_MS / 1000) + 1):
            return {"status": "resource-limit", "message": "The window broker did not answer in time."}
        return result[0]

    @pyqtSlot(str, object, object)
    def cancel_blocking(self, context_id: str) -> dict[str, Any]:
        if QThread.currentThread() == self.thread():
            self.cancel(context_id)
            return {"status": "cancelled", "message": "The command context was retired."}
        event = threading.Event()
        result: list[dict[str, Any]] = []
        self._cancel_requested.emit(context_id, (result, event))
        if not event.wait((TIMEOUT_MS / 1000) + 1):
            return {"status": "resource-limit", "message": "The window broker did not confirm cancellation."}
        return result[0]

    @pyqtSlot(str, object)
    def _cancel_from_thread(self, context_id: str, state: object) -> None:
        if not isinstance(state, tuple) or len(state) != 2:
            return
        result, event = state
        if not isinstance(result, list) or not isinstance(event, threading.Event):
            return
        self.cancel(context_id, lambda value: (result.append(value), event.set()))

    @pyqtSlot(str, object, object)
    def _execute_from_thread(self, context_id: str, request: object, callback: object) -> None:
        if not isinstance(request, dict) or not callable(callback):
            return
        self.execute(context_id, request, callback)

    def _call(
        self,
        method: str,
        args: list[object],
        callback: Callable[[dict[str, Any]], None],
    ) -> None:
        if self._closed or not self.connection.isConnected():
            callback({"status": "unavailable", "message": "The desktop session bus is unavailable."})
            return
        message = QDBusMessage.createMethodCall(SERVICE, PATH, INTERFACE, method)
        for value in args:
            message << (QByteArray(value) if isinstance(value, bytes) else value)
        try:
            pending = self.connection.asyncCall(message, TIMEOUT_MS)
            watcher = QDBusPendingCallWatcher(pending, self)
        except Exception:
            callback({"status": "unavailable", "message": "The window broker could not be reached."})
            return
        watcher.finished.connect(lambda finished: self._finished(finished, callback))

    @staticmethod
    def _finished(watcher: QDBusPendingCallWatcher, callback: Callable[[dict[str, Any]], None]) -> None:
        try:
            reply = QDBusPendingReply(watcher).reply()
            if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                callback({"status": "unavailable", "message": "The window broker is unavailable."})
                return
            args = reply.arguments()
            if not args:
                callback({"status": "invalid", "message": "The window broker returned no result."})
                return
            payload = bytes(args[0])
            if len(payload) > 8192:
                callback({"status": "invalid", "message": "The window broker result is too large."})
                return
            result = json.loads(payload.decode("utf-8"))
            if not isinstance(result, dict) or result.get("version") != 1 or not isinstance(result.get("status"), str):
                callback({"status": "invalid", "message": "The window broker result is malformed."})
                return
            message = result.get("message", "")
            if not isinstance(message, str):
                result["message"] = "The window broker returned an invalid message."
            else:
                result["message"] = message[:512]
            candidates = result.get("candidates", [])
            result["candidates"] = [item[:256] for item in candidates[:8] if isinstance(item, str)] if isinstance(candidates, list) else []
            callback(result)
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            callback({"status": "invalid", "message": "The window broker returned invalid JSON."})
        finally:
            watcher.deleteLater()

    @pyqtSlot(str, str, str)
    def _on_owner_changed(self, service: str, old_owner: str, new_owner: str) -> None:
        if not old_owner or old_owner == new_owner:
            return
        if service == VOICE_SERVICE and new_owner != self.connection.baseService():
            self.cancel()
            self.owner_lost.emit("Voice1 ownership ended.")
        elif service == SERVICE:
            self.cancel()
            self.owner_lost.emit("The window-management broker stopped.")

    def close(self) -> None:
        if self._closed:
            return
        self.cancel()
        self._closed = True
        self._watcher.deleteLater()
