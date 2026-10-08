"""Real controller reservation and configuration completion, with poisoned live ports."""
from dataclasses import dataclass
from concurrent.futures import Future
from threading import RLock, Condition
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from PyQt6.QtCore import QCoreApplication
from gabbee.controller import GabbeeController
from gabbee.models import ControllerState
from gabbee.qindaqt_voice_configuration import QindaQtVoiceConfigurationService
from gabbee.qindaqt_voice_configuration_operation import Prepared
from gabbee.qindaqt_voice_configuration_wire import Operation, Status

@dataclass
class Config:
    stt_provider: str = "elevenlabs"
    secret_api_key: str | None = None
    def env(self, _name):
        return None

class Executor:
    def __init__(self, **_kwargs):
        self.future = Future()
        self.submissions = 0
    def submit(self, *_args, **_kwargs):
        self.submissions += 1
        return self.future
    def shutdown(self, **_kwargs):
        pass

class Message:
    def setDelayedReply(self, value):
        self.delayed = value
    def createReply(self, values):
        return values[0]

class Connection:
    def __init__(self):
        self.replies = []
    def send(self, reply):
        self.replies.append(reply)
    def unregisterObject(self, _path):
        pass
    def baseService(self):
        return ":1.20"

class LifetimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QCoreApplication.instance() or QCoreApplication([])

    def setUp(self):
        # Use the production admission and finish methods; supply only their
        # dependencies. No recorder, API client, bus or secure store is opened.
        controller = GabbeeController.__new__(GabbeeController)
        controller._lock = RLock()
        controller._queue_condition = Condition(controller._lock)
        controller._credential_generation = 0
        controller.credential_configuration_busy = False
        controller._shutting_down = False
        controller.state = ControllerState.IDLE
        controller.recorder = SimpleNamespace(is_recording=False)
        controller._pending_jobs = []
        controller._failed_chain = [object()]
        controller.config = Config()
        controller.transcriber = object()
        controller.effective_voice_provider = "whisper_local"
        controller._notify = lambda: None
        self.controller = controller
        self.old_engine = controller.transcriber
        self.connection = Connection()
        with patch("gabbee.qindaqt_voice_configuration.ThreadPoolExecutor", Executor):
            self.service = QindaQtVoiceConfigurationService(
                controller, controller.config, self.connection,
                load=lambda **_kw: self.fail("live storage read"),
                save=lambda *_a, **_kw: self.fail("live storage write"),
                build=lambda _cfg: self.fail("live engine build"))
        self.service._open = True

    def tearDown(self):
        self.service.close()

    def submit(self):
        with patch("gabbee.qindaqt_voice_configuration.QDBusMessage", lambda message: message):
            return self.service._submit(1, self.service._revision,
                                        Operation.RELOAD_CREDENTIALS, None, Message())

    def settle(self, prepared):
        self.service._settled((self.service._pending[2], prepared))

    def test_busy_reservation_covers_timeout_and_retry_until_settlement(self):
        self.submit()
        self.assertTrue(self.controller.credential_configuration_busy)
        self.assertIsNone(self.controller.begin_credential_configuration())
        self.assertFalse(self.controller.retry_last())
        self.service._timeout()
        self.assertEqual(self.connection.replies[0]["status"], int(Status.UNCERTAIN))
        self.assertTrue(self.controller.credential_configuration_busy)
        self.assertFalse(self.service.GetSnapshot()["canConfigure"])
        response = self.service._submit(2, self.service._revision,
            Operation.RELOAD_CREDENTIALS, None, Message())
        self.assertEqual(response["status"], int(Status.BUSY))
        self.assertEqual(self.service._executor.submissions, 1)
        self.settle(Prepared(reason="reload_failed"))
        self.assertFalse(self.controller.credential_configuration_busy)
        self.assertEqual(len(self.connection.replies), 1)
        self.assertIs(self.controller.transcriber, self.old_engine)

    def test_owner_loss_drops_reply_and_engine_but_retains_worker(self):
        self.submit()
        self.service._owner_changed("org.qindaqt.Voice1", ":1.20", ":1.21")
        self.assertTrue(self.controller.credential_configuration_busy)
        self.settle(Prepared("test-only-dummy-key", SimpleNamespace(provider_name="elevenlabs")))
        self.assertFalse(self.controller.credential_configuration_busy)
        self.assertIs(self.controller.transcriber, self.old_engine)
        self.assertIsNone(self.controller.config.secret_api_key)
        self.assertEqual(self.connection.replies, [])

    def test_idle_and_generation_are_rechecked_before_mutation(self):
        self.submit()
        generation = self.service._pending[2]
        self.assertFalse(self.controller.finish_credential_configuration(generation + 1, Prepared("dummy")))
        self.assertTrue(self.controller.credential_configuration_busy)
        self.controller.state = ControllerState.TRANSCRIBING
        self.settle(Prepared("test-only-dummy-key", SimpleNamespace(provider_name="elevenlabs")))
        self.assertIs(self.controller.transcriber, self.old_engine)
        self.assertIsNone(self.controller.config.secret_api_key)
        self.assertEqual(self.connection.replies[0]["status"], int(Status.FAILED))

    def test_success_updates_actual_engine_and_cached_metadata(self):
        self.submit()
        engine = SimpleNamespace(provider_name="elevenlabs")
        self.settle(Prepared("test-only-dummy-key", engine))
        self.assertIs(self.controller.transcriber, engine)
        snapshot = self.service.GetSnapshot()
        self.assertEqual(snapshot["effectiveProvider"], "elevenlabs")
        self.assertFalse(snapshot["fallbackActive"])
        self.assertTrue(snapshot["credentialCached"])
        self.assertNotIn("test-only-dummy-key", repr(snapshot))

    def test_capture_or_pending_transcription_refuses_reservation(self):
        for field, value in (("state", ControllerState.RECORDING), ("_pending_jobs", [object()])):
            original = getattr(self.controller, field)
            setattr(self.controller, field, value)
            self.assertIsNone(self.controller.begin_credential_configuration())
            setattr(self.controller, field, original)

if __name__ == "__main__":
    unittest.main()
