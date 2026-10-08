"""Optional provider-owned configuration export; no activation or secret readback.

AGENT-CONTRACT: ADR0364. Borrowed controller/config/Voice1 connection outlive
this object. The one executor owns blocking I/O; only queued GUI completion
can commit an engine. Timeout reports uncertainty but retains admission until
real settlement. Shutdown discards completion and never promises I/O abortion.
"""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from PyQt6.QtCore import QObject, QTimer, pyqtClassInfo, pyqtSignal, pyqtSlot
from PyQt6.QtDBus import QDBusConnection, QDBusMessage, QDBusServiceWatcher
from .qindaqt_voice_configuration_wire import (
    INTERFACE_NAME, OBJECT_PATH, ConfigurationSnapshot, Operation, Status,
    identifier, result, valid_identity, valid_key)
from .qindaqt_voice_configuration_operation import prepare
from .secret_store import load_api_key, save_api_key

class _Completion(QObject):
    arrived = pyqtSignal(object)
    changed = pyqtSignal()

@pyqtClassInfo("D-Bus Interface", INTERFACE_NAME)
class QindaQtVoiceConfigurationService(QObject):
    Changed = pyqtSignal("qulonglong")

    def __init__(self, controller, config, connection, *, load=load_api_key,
                 save=save_api_key, build=None):
        super().__init__()
        if build is None:
            from .controller import build_transcriber
            build = build_transcriber
        self.controller, self.config, self.connection = controller, config, connection
        self._load, self._save, self._build = load, save, build
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="gabbee-credentials")
        self._relay = _Completion(self)
        self._relay.arrived.connect(self._settled)
        self._relay.changed.connect(self._publish)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._timeout)
        self._pending = None
        self._open = False
        self._owner_watcher = None
        self._revision = 1
        self._status = "reload_required" if not config.secret_api_key else "ready"
        self._payload = self._compose()

    def _compose(self):
        configured = self.config.stt_provider
        effective = getattr(self.controller, "effective_voice_provider", "unresolved")
        try:
            configured, effective = identifier(configured), identifier(effective)
        except ValueError:
            configured, effective = "unresolved", "unresolved"
        override = bool(self.config.env("ELEVENLABS_API_KEY"))
        cached = bool(self.config.secret_api_key)
        idle = (getattr(self.controller.state, "value", "") in {"idle", "error"}
                and not self.controller.credential_configuration_busy)
        return ConfigurationSnapshot(
            configured, effective,
            "environment" if override else "secret-service" if cached else "unresolved",
            self._status, effective != configured, cached, override, idle).payload(self._revision)

    def _publish(self):
        if not self._open:
            return
        payload = self._compose()
        if {k: v for k, v in payload.items() if k != "revision"} != {
                k: v for k, v in self._payload.items() if k != "revision"}:
            self._revision += 1
            payload["revision"] = self._revision
            self._payload = payload
            self.Changed.emit(self._revision)

    def open(self):
        options = (QDBusConnection.RegisterOption.ExportAllSlots
                   | QDBusConnection.RegisterOption.ExportAllSignals)
        self._open = self.connection.registerObject(OBJECT_PATH, self, options)
        if self._open:
            self._owner_watcher = QDBusServiceWatcher(
                "org.qindaqt.Voice1", self.connection,
                QDBusServiceWatcher.WatchModeFlag.WatchForOwnerChange, self)
            self._owner_watcher.serviceOwnerChanged.connect(self._owner_changed)
            self.controller.add_listener(self._observe)
        return self._open

    def _owner_changed(self, _name, _old, new):
        # AGENT-GUARD: this optional export is valid only while this exact
        # connection owns Voice1. Owner loss withdraws replies, not reservation.
        if new != self.connection.baseService():
            self.close()

    def _observe(self, _snapshot):
        self._relay.changed.emit()

    def close(self):
        if self._open:
            self.connection.unregisterObject(OBJECT_PATH)
        self._open = False
        if self._owner_watcher is not None:
            self._owner_watcher.setWatchedServices([])
        self._timer.stop()
        # No replay or forced thread interruption; worker still holds its reservation.
        self._executor.shutdown(wait=False, cancel_futures=False)

    @pyqtSlot(result="QVariantMap")
    def GetSnapshot(self):
        self._publish()
        return dict(self._payload)

    def _answer(self, pending, status, reason):
        request, operation, generation, message = pending
        payload = result(request, self._revision, operation, status, reason)
        self.connection.send(message.createReply([payload]))

    def _submit(self, request, revision, operation, key, message):
        if not valid_identity(request) or not valid_identity(revision):
            # Typed uint64 wire admits zero; retain a valid reply identity so
            # the strict client refuses this malformed request rather than echoes it.
            return result(max(request, 1), self._revision, operation, Status.REJECTED, "malformed_request")
        if revision != self._revision:
            return result(request, self._revision, operation, Status.CONFLICT, "revision_stale")
        if self._pending is not None:
            return result(request, self._revision, operation, Status.BUSY, "busy")
        if operation == Operation.SAVE_ELEVENLABS_KEY and not valid_key(key):
            return result(request, self._revision, operation, Status.REJECTED, "invalid_key")
        reservation = self.controller.begin_credential_configuration()
        if reservation is None:
            return result(request, self._revision, operation, Status.BUSY, "busy")
        generation, copied = reservation
        message.setDelayedReply(True)
        self._pending = (request, operation, generation, QDBusMessage(message))
        self._status = "busy"
        self._publish()
        future = self._executor.submit(prepare, copied, operation, key,
                                      load=self._load, save=self._save, build=self._build)
        future.add_done_callback(lambda done: self._relay.arrived.emit((generation, done.result())))
        self._timer.start(16000)
        return {}

    @pyqtSlot("qulonglong", "qulonglong", str, QDBusMessage, result="QVariantMap")
    def SaveElevenLabsKey(self, requestId, expectedRevision, key, message):
        return self._submit(requestId, expectedRevision, Operation.SAVE_ELEVENLABS_KEY, key, message)

    @pyqtSlot("qulonglong", "qulonglong", QDBusMessage, result="QVariantMap")
    def ReloadCredentials(self, requestId, expectedRevision, message):
        return self._submit(requestId, expectedRevision, Operation.RELOAD_CREDENTIALS, None, message)

    def _timeout(self):
        if self._pending is not None and self._open:
            self._status = "uncertain"
            self._publish()
            self._answer(self._pending, Status.UNCERTAIN, "timeout")
            # Keep the generation/worker reservation, but never answer twice.
            request, operation, generation, _message = self._pending
            self._pending = (request, operation, generation, None)

    def _settled(self, completion):
        generation, prepared = completion
        if self._pending is None or generation != self._pending[2]:
            return
        self._timer.stop()
        pending = self._pending
        self._pending = None
        successful = prepared.reason == "ok"
        admitted = self.controller.finish_credential_configuration(
            generation, prepared if successful and self._open else None)
        if not self._open:
            return
        self._status = prepared.reason if admitted else "reload_failed"
        self._publish()
        if pending[3] is not None:
            self._answer(pending, Status.SUCCEEDED if successful and admitted else Status.FAILED, self._status)
