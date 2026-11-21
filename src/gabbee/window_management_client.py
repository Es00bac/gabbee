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
DBUS_SERVICE = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"
DBUS_INTERFACE = "org.freedesktop.DBus"
TIMEOUT_MS = 3_000
MAX_RESULT_BYTES = 8192
# DescribeScene is bounded by the broker to under 64 KiB (QindaQt ADR-0462).
MAX_SCENE_BYTES = 65536


class WindowManagementClient(QObject):
    """Owns one-shot command contexts on the Voice1 connection.

    The caller supplies the exact Qt bus connection used to export Voice1.
    Every command call targets the asynchronously resolved broker unique name.
    Callbacks are settled once on the Qt thread; owner changes retire all
    in-flight work before a late reply can publish a capture.
    """

    _execute_requested = pyqtSignal(str, object, object)
    _cancel_requested = pyqtSignal(str, object)
    _begin_requested = pyqtSignal(object)
    _describe_requested = pyqtSignal(object)
    owner_lost = pyqtSignal(str)

    def __init__(self, connection: QDBusConnection, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.connection = connection
        self._context_id = ""
        self._capabilities: frozenset[str] = frozenset()
        self._context_broker_owner = ""
        self._context_voice_owner = ""
        self._context_generation = -1
        self._closed = False
        self._generation = 0
        self._next_request_id = 0
        self._callbacks: dict[int, Callable[[dict[str, Any]], None]] = {}
        self._execute_requested.connect(self._execute_from_thread)
        self._cancel_requested.connect(self._cancel_from_thread)
        self._begin_requested.connect(self._begin_from_thread)
        self._describe_requested.connect(self._describe_from_thread)
        self._watcher = QDBusServiceWatcher(
            SERVICE,
            connection,
            QDBusServiceWatcher.WatchModeFlag.WatchForRegistration
            | QDBusServiceWatcher.WatchModeFlag.WatchForUnregistration,
            self,
        )
        self._watcher.addWatchedService(VOICE_SERVICE)
        self._watcher.serviceOwnerChanged.connect(self._on_owner_changed)

    @property
    def capabilities(self) -> frozenset[str]:
        return self._capabilities

    @property
    def context_id(self) -> str:
        return self._context_id

    def _track(self, callback: Callable[[dict[str, Any]], None]) -> tuple[int, int]:
        self._next_request_id += 1
        request_id = self._next_request_id
        self._callbacks[request_id] = callback
        return request_id, self._generation

    def _is_current(self, request_id: int, generation: int) -> bool:
        return (
            not self._closed
            and generation == self._generation
            and request_id in self._callbacks
        )

    def _deliver(self, request_id: int, result: dict[str, Any]) -> None:
        callback = self._callbacks.pop(request_id, None)
        if callback is not None:
            callback(result)

    def _retire_in_flight(self, message: str) -> None:
        callbacks = list(self._callbacks.values())
        self._callbacks.clear()
        result = {"status": "unavailable", "message": message}
        for callback in callbacks:
            callback(result.copy())

    def _clear_context(self, *, cancel: bool) -> None:
        context_id = self._context_id
        owner = self._context_broker_owner
        self._context_id = ""
        self._capabilities = frozenset()
        self._context_broker_owner = ""
        self._context_voice_owner = ""
        self._context_generation = -1
        if cancel and context_id and owner:
            self._best_effort_cancel(owner, context_id)

    def begin(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Resolve both owners asynchronously, then capture before recording."""
        if self._closed or not self.connection.isConnected():
            callback({"status": "unavailable", "message": "The desktop session bus is unavailable."})
            return
        voice_connection_owner = self.connection.baseService()
        if not voice_connection_owner.startswith(":"):
            callback({"status": "denied", "message": "Gabbee does not own the active Voice1 session."})
            return
        request_id, generation = self._track(callback)

        def voice_resolved(owner: str | None) -> None:
            if not self._is_current(request_id, generation):
                return
            if owner != voice_connection_owner:
                self._deliver(request_id, {
                    "status": "denied",
                    "message": "Gabbee does not own the active Voice1 session.",
                })
                return

            def broker_resolved(broker_owner: str | None) -> None:
                if not self._is_current(request_id, generation):
                    return
                if not broker_owner:
                    self._deliver(request_id, {
                        "status": "unavailable",
                        "message": "The window-management broker is unavailable.",
                    })
                    return
                self._call_owner(
                    broker_owner,
                    "BeginCommand",
                    [],
                    request_id,
                    generation,
                    lambda result: self._begin_reply(
                        request_id,
                        generation,
                        voice_connection_owner,
                        broker_owner,
                        result,
                    ),
                )

            self._resolve_owner(SERVICE, request_id, generation, broker_resolved)

        self._resolve_owner(VOICE_SERVICE, request_id, generation, voice_resolved)

    def _begin_reply(
        self,
        request_id: int,
        generation: int,
        voice_owner: str,
        broker_owner: str,
        result: dict[str, Any],
    ) -> None:
        if not self._is_current(request_id, generation):
            self._cancel_late_capture(result, broker_owner)
            return
        if result.get("status") != "accepted":
            self._clear_context(cancel=False)
            self._deliver(request_id, result)
            return
        context_id = result.get("contextId")
        caps = result.get("capabilities")
        if (
            not isinstance(context_id, str)
            or not context_id
            or not isinstance(caps, list)
            or not all(isinstance(item, str) for item in caps)
        ):
            self._cancel_late_capture(result, broker_owner)
            self._deliver(request_id, {
                "status": "invalid",
                "message": "The window broker returned an invalid capture.",
            })
            return

        # Re-resolve both owners asynchronously before exposing the capture.
        # This closes the gap where a name can move while BeginCommand is in
        # flight, even if its owner-change signal has not run in this thread.
        def voice_verified(current_voice_owner: str | None) -> None:
            if not self._is_current(request_id, generation):
                self._cancel_late_capture(result, broker_owner)
                return
            if current_voice_owner != voice_owner:
                self._cancel_late_capture(result, broker_owner)
                self._deliver(request_id, {
                    "status": "unavailable",
                    "message": "Voice1 ownership changed during command capture.",
                })
                return

            def broker_verified(current_broker_owner: str | None) -> None:
                if not self._is_current(request_id, generation):
                    self._cancel_late_capture(result, broker_owner)
                    return
                if current_broker_owner != broker_owner:
                    self._cancel_late_capture(result, broker_owner)
                    self._deliver(request_id, {
                        "status": "unavailable",
                        "message": "The window broker changed during command capture.",
                    })
                    return
                self._context_id = context_id
                self._capabilities = frozenset(caps)
                self._context_broker_owner = broker_owner
                self._context_voice_owner = voice_owner
                self._context_generation = generation
                self._deliver(request_id, result)

            self._resolve_owner(SERVICE, request_id, generation, broker_verified)

        self._resolve_owner(VOICE_SERVICE, request_id, generation, voice_verified)

    def _cancel_late_capture(self, result: dict[str, Any], broker_owner: str) -> None:
        context_id = result.get("contextId")
        if (
            result.get("status") == "accepted"
            and isinstance(context_id, str)
            and context_id
        ):
            self._best_effort_cancel(broker_owner, context_id)

    def _resolve_owner(
        self,
        service: str,
        request_id: int,
        generation: int,
        resolved: Callable[[str | None], None],
    ) -> None:
        if not self._is_current(request_id, generation):
            return
        self._call_async(
            DBUS_SERVICE,
            DBUS_PATH,
            DBUS_INTERFACE,
            "GetNameOwner",
            [service],
            lambda reply: self._owner_reply(
                request_id, generation, reply, resolved
            ),
        )

    def _owner_reply(
        self,
        request_id: int,
        generation: int,
        reply: QDBusMessage | None,
        resolved: Callable[[str | None], None],
    ) -> None:
        if not self._is_current(request_id, generation):
            return
        if reply is None:
            resolved(None)
            return
        try:
            if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                resolved(None)
                return
            args = reply.arguments()
            owner = args[0] if args else None
            if not isinstance(owner, str) or not owner.startswith(":"):
                resolved(None)
                return
            resolved(owner)
        except Exception:
            resolved(None)

    def describe(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Read the broker's bounded scene listing; creates no command context.

        AGENT-CONTRACT: QindaQt ADR-0462. Admitted like ``begin`` (this exact
        Voice1 owner, confirmed opt-in, unlocked). A broker that predates the
        method answers with a D-Bus error, reported here as ``unavailable`` so
        callers can fall back instead of failing the spoken command.
        """
        if self._closed or not self.connection.isConnected():
            callback({"status": "unavailable", "message": "The desktop session bus is unavailable."})
            return
        voice_connection_owner = self.connection.baseService()
        if not voice_connection_owner.startswith(":"):
            callback({"status": "denied", "message": "Gabbee does not own the active Voice1 session."})
            return
        request_id, generation = self._track(callback)

        def voice_resolved(owner: str | None) -> None:
            if not self._is_current(request_id, generation):
                return
            if owner != voice_connection_owner:
                self._deliver(request_id, {
                    "status": "denied",
                    "message": "Gabbee does not own the active Voice1 session.",
                })
                return

            def broker_resolved(broker_owner: str | None) -> None:
                if not self._is_current(request_id, generation):
                    return
                if not broker_owner:
                    self._deliver(request_id, {
                        "status": "unavailable",
                        "message": "The window-management broker is unavailable.",
                    })
                    return
                self._call_async(
                    broker_owner,
                    PATH,
                    INTERFACE,
                    "DescribeScene",
                    [],
                    lambda reply: self._deliver(
                        request_id, self._decode_result(reply, MAX_SCENE_BYTES)
                    ) if self._is_current(request_id, generation) else None,
                )

            self._resolve_owner(SERVICE, request_id, generation, broker_resolved)

        self._resolve_owner(VOICE_SERVICE, request_id, generation, voice_resolved)

    def _blocking(self, signal, *, timeout_message: str) -> dict[str, Any]:
        """Run one async client call from a worker thread and wait, bounded."""
        if QThread.currentThread() == self.thread():
            return {"status": "unavailable", "message": "Window commands must run off the UI thread."}
        event = threading.Event()
        result: list[dict[str, Any]] = []
        abandoned = threading.Event()

        def completed(value: dict[str, Any]) -> None:
            # Runs on the Qt thread. A capture that arrives after the caller
            # gave up belongs to nobody: cancel it instead of leaving it live.
            if abandoned.is_set():
                context_id = value.get("contextId")
                if value.get("status") == "accepted" and isinstance(context_id, str) and context_id:
                    self.cancel(context_id)
                return
            result.append(value)
            event.set()

        signal.emit(completed)
        # Owner resolution adds up to four bus round trips around the call,
        # each bounded by TIMEOUT_MS.
        if not event.wait((TIMEOUT_MS / 1000) * 5 + 1):
            abandoned.set()
            if not result:
                return {"status": "resource-limit", "message": timeout_message}
        return result[0]

    def begin_blocking(self) -> dict[str, Any]:
        """Capture a fresh context from a worker thread (one per plan step)."""
        return self._blocking(
            self._begin_requested, timeout_message="The window broker did not answer in time.")

    def describe_blocking(self) -> dict[str, Any]:
        return self._blocking(
            self._describe_requested, timeout_message="The window broker did not describe the scene in time.")

    @pyqtSlot(object)
    def _begin_from_thread(self, callback: object) -> None:
        if callable(callback):
            self.begin(callback)

    @pyqtSlot(object)
    def _describe_from_thread(self, callback: object) -> None:
        if callable(callback):
            self.describe(callback)

    def execute(
        self,
        context_id: str,
        request: dict[str, Any],
        callback: Callable[[dict[str, Any]], None],
    ) -> None:
        """Submit once to the exact broker that created this context."""
        if (
            not context_id
            or context_id != self._context_id
            or self._context_generation != self._generation
            or not self._context_broker_owner
        ):
            callback({"status": "stale", "message": "The captured command context is no longer current."})
            return
        broker_owner = self._context_broker_owner
        self._clear_context(cancel=False)
        try:
            encoded = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError):
            callback({"status": "invalid", "message": "The window command contains invalid text."})
            self._best_effort_cancel(broker_owner, context_id)
            return
        if len(encoded) > 4096:
            callback({"status": "invalid", "message": "The window command is too large."})
            self._best_effort_cancel(broker_owner, context_id)
            return
        self._dispatch_owner(
            broker_owner,
            "ExecuteCommand",
            [context_id, encoded],
            callback,
        )

    def cancel(
        self,
        context_id: str | None = None,
        callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        selected = context_id or self._context_id
        done = callback or (lambda _result: None)
        if not selected or selected != self._context_id:
            done({"status": "stale", "message": "The captured command context is no longer current."})
            return
        owner = self._context_broker_owner
        self._clear_context(cancel=False)
        if not owner:
            done({"status": "unavailable", "message": "The window broker is unavailable."})
            return
        self._dispatch_owner(owner, "CancelCommand", [selected], done)

    def execute_blocking(self, context_id: str, request: dict[str, Any]) -> dict[str, Any]:
        """Marshal a worker-thread execute to Qt and return a bounded result."""
        if QThread.currentThread() == self.thread():
            return {"status": "unavailable", "message": "Window commands must run off the UI thread."}
        event = threading.Event()
        result: list[dict[str, Any]] = []

        def completed(value: dict[str, Any]) -> None:
            if not event.is_set():
                result.append(value)
                event.set()

        self._execute_requested.emit(context_id, request, completed)
        if not event.wait((TIMEOUT_MS / 1000) + 1):
            return {"status": "resource-limit", "message": "The window broker did not answer in time."}
        return result[0]

    def cancel_blocking(self, context_id: str) -> dict[str, Any]:
        if QThread.currentThread() == self.thread():
            self.cancel(context_id)
            return {"status": "cancelled", "message": "The command context was retired."}
        event = threading.Event()
        result: list[dict[str, Any]] = []

        def completed(value: dict[str, Any]) -> None:
            if not event.is_set():
                result.append(value)
                event.set()

        self._cancel_requested.emit(context_id, (result, event, completed))
        if not event.wait((TIMEOUT_MS / 1000) + 1):
            return {"status": "resource-limit", "message": "The window broker did not confirm cancellation."}
        return result[0]

    @pyqtSlot(str, object)
    def _cancel_from_thread(self, context_id: str, state: object) -> None:
        if not isinstance(state, tuple) or len(state) != 3:
            return
        result, event, completed = state
        if not isinstance(result, list) or not isinstance(event, threading.Event) or not callable(completed):
            return
        self.cancel(context_id, completed)

    @pyqtSlot(str, object, object)
    def _execute_from_thread(self, context_id: str, request: object, callback: object) -> None:
        if not isinstance(request, dict) or not callable(callback):
            return
        self.execute(context_id, request, callback)

    def _dispatch_owner(
        self,
        owner: str,
        method: str,
        args: list[object],
        callback: Callable[[dict[str, Any]], None],
    ) -> None:
        if self._closed or not self.connection.isConnected() or not owner.startswith(":"):
            callback({"status": "unavailable", "message": "The desktop session bus is unavailable."})
            return
        request_id, generation = self._track(callback)
        self._call_owner(
            owner,
            method,
            args,
            request_id,
            generation,
            lambda result: self._deliver(request_id, result),
        )

    def _call_owner(
        self,
        owner: str,
        method: str,
        args: list[object],
        request_id: int,
        generation: int,
        complete: Callable[[dict[str, Any]], None],
    ) -> None:
        if not self._is_current(request_id, generation):
            return
        self._call_async(
            owner,
            PATH,
            INTERFACE,
            method,
            args,
            lambda reply: self._command_reply(
                request_id, generation, reply, complete
            ),
        )

    def _command_reply(
        self,
        request_id: int,
        generation: int,
        reply: QDBusMessage | None,
        complete: Callable[[dict[str, Any]], None],
    ) -> None:
        result = self._decode_result(reply)
        complete(result)

    @staticmethod
    def _decode_result(reply: QDBusMessage | None, limit: int = MAX_RESULT_BYTES) -> dict[str, Any]:
        try:
            if reply is None:
                return {"status": "unavailable", "message": "The desktop session bus is unavailable."}
            if reply.type() == QDBusMessage.MessageType.ErrorMessage:
                return {"status": "unavailable", "message": "The window broker is unavailable."}
            args = reply.arguments()
            if not args:
                return {"status": "invalid", "message": "The window broker returned no result."}
            payload_value = args[0]
            payload = bytes(payload_value)
            if len(payload) > limit:
                return {"status": "invalid", "message": "The window broker result is too large."}
            result = json.loads(payload.decode("utf-8"))
            if not isinstance(result, dict) or result.get("version") != 1 or not isinstance(result.get("status"), str):
                return {"status": "invalid", "message": "The window broker result is malformed."}
            message = result.get("message", "")
            result["message"] = message[:512] if isinstance(message, str) else "The window broker returned an invalid message."
            candidates = result.get("candidates", [])
            result["candidates"] = (
                [item[:256] for item in candidates[:8] if isinstance(item, str)]
                if isinstance(candidates, list)
                else []
            )
            return result
        except (UnicodeDecodeError, json.JSONDecodeError, TypeError, ValueError):
            return {"status": "invalid", "message": "The window broker returned invalid JSON."}

    def _call_async(
        self,
        destination: str,
        path: str,
        interface: str,
        method: str,
        args: list[object],
        completed: Callable[[QDBusMessage | None], None],
    ) -> None:
        if self._closed or not self.connection.isConnected():
            completed(None)
            return
        message = QDBusMessage.createMethodCall(destination, path, interface, method)
        for value in args:
            message << (QByteArray(value) if isinstance(value, bytes) else value)
        try:
            pending = self.connection.asyncCall(message, TIMEOUT_MS)
            watcher = QDBusPendingCallWatcher(pending, self)
        except Exception:
            completed(None)
            return
        watcher.finished.connect(
            lambda finished: self._finished(finished, completed)
        )

    @staticmethod
    def _finished(
        watcher: QDBusPendingCallWatcher,
        completed: Callable[[QDBusMessage | None], None],
    ) -> None:
        try:
            completed(QDBusPendingReply(watcher).reply())
        finally:
            watcher.deleteLater()

    def _best_effort_cancel(self, owner: str, context_id: str) -> None:
        if not self.connection.isConnected() or not owner.startswith(":"):
            return
        message = QDBusMessage.createMethodCall(owner, PATH, INTERFACE, "CancelCommand")
        message << context_id
        try:
            self.connection.asyncCall(message, TIMEOUT_MS)
        except Exception:
            pass

    @pyqtSlot(str, str, str)
    def _on_owner_changed(self, service: str, old_owner: str, new_owner: str) -> None:
        if old_owner == new_owner:
            return
        if service not in {VOICE_SERVICE, SERVICE}:
            return
        self._generation += 1
        context_owner = self._context_broker_owner
        context_id = self._context_id
        if context_id and context_owner:
            self._best_effort_cancel(context_owner, context_id)
        self._context_id = ""
        self._capabilities = frozenset()
        self._context_broker_owner = ""
        self._context_voice_owner = ""
        self._context_generation = -1
        self._retire_in_flight(
            "Voice1 ownership changed." if service == VOICE_SERVICE
            else "The window-management broker changed."
        )
        if old_owner:
            self.owner_lost.emit(
                "Voice1 ownership ended." if service == VOICE_SERVICE
                else "The window-management broker stopped."
            )

    def close(self) -> None:
        if self._closed:
            return
        self._clear_context(cancel=True)
        self._closed = True
        self._generation += 1
        self._retire_in_flight("The command capture was retired before the broker replied.")
        self._watcher.deleteLater()
