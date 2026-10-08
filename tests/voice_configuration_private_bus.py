"""Disposable bus-only ABI smoke: all storage, API and audio dependencies injected."""
import os
import sys
import time
from threading import RLock
from types import SimpleNamespace
from dataclasses import dataclass
from PyQt6.QtCore import QCoreApplication
from PyQt6.QtDBus import QDBusConnection, QDBusMessage, QDBusPendingCallWatcher, QDBusPendingReply
from gabbee.controller import GabbeeController
from gabbee.models import ControllerState
from gabbee.qindaqt_voice_configuration import QindaQtVoiceConfigurationService

assert os.environ.get("QINDAQT_PRIVATE_VOICE_TEST") == "1"
app = QCoreApplication([])
@dataclass
class Config:
    stt_provider: str = "elevenlabs"
    secret_api_key: str | None = None
    def env(self, _name):
        return None
controller = GabbeeController.__new__(GabbeeController)
controller._lock = RLock()
controller._credential_generation = 0
controller.credential_configuration_busy = False
controller._shutting_down = False
controller.state = ControllerState.IDLE
controller.recorder = SimpleNamespace(is_recording=False)
controller._pending_jobs = []
controller.config = Config()
controller.transcriber = object()
controller.effective_voice_provider = "whisper_local"
controller._notify = lambda: None
controller.add_listener = lambda callback: None
server = QDBusConnection.sessionBus()
assert server.registerService("org.qindaqt.Voice1")
service = QindaQtVoiceConfigurationService(controller, controller.config, server,
    load=lambda **_kwargs: "test-only-dummy-key",
    save=lambda _key, **_kwargs: True,
    build=lambda _cfg: SimpleNamespace(provider_name="elevenlabs"))
assert service.open()
if "--serve" in sys.argv:
    app.aboutToQuit.connect(service.close)
    print("READY", flush=True)
    sys.exit(app.exec())
client = QDBusConnection.connectToBus(QDBusConnection.BusType.SessionBus,"voice-private-consumer")
def call(method, arguments):
    message = QDBusMessage.createMethodCall(server.baseService(),
        "/org/qindaqt/VoiceConfiguration1", "org.qindaqt.VoiceConfiguration1",method)
    message.setArguments(arguments)
    watcher = QDBusPendingCallWatcher(client.asyncCall(message, 3000))
    deadline = time.monotonic() + 4
    while not watcher.isFinished() and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.001)
    assert watcher.isFinished(), "private-bus call timed out"
    reply = QDBusPendingReply(watcher)
    assert not reply.isError(), reply.error().name()
    return reply.argumentAt(0)
snapshot = call("GetSnapshot", [])
# PyQt maps plain Python ints to int32; the public method requires uint64.
from PyQt6.QtCore import QVariant, QMetaType
def uint64(value):
    variant = QVariant(value)
    assert variant.convert(QMetaType(QMetaType.Type.ULongLong.value))
    return variant
result = call("ReloadCredentials", [uint64(1), uint64(snapshot["revision"])])
assert result["status"] == 0, result["reasonCode"]
snapshot = call("GetSnapshot", [])
assert snapshot["effectiveProvider"] == "elevenlabs" and snapshot["credentialCached"]
assert not snapshot["fallbackActive"]
result = call("SaveElevenLabsKey", [uint64(2), uint64(snapshot["revision"]), "test-only-dummy-key"])
assert result["status"] == 0, result["reasonCode"]
assert server.unregisterService("org.qindaqt.Voice1")
for _ in range(10):
    app.processEvents()
    time.sleep(0.001)
assert not service._open
service.close()
print("PASS: private-bus snapshot/reload/save ABI and owner withdrawal; all live ports injected")
