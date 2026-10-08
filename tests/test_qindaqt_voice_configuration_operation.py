import unittest
from types import SimpleNamespace
from gabbee.qindaqt_voice_configuration_operation import prepare
from gabbee.qindaqt_voice_configuration_wire import Operation

KEY = "test-only-dummy-key"
class OperationTests(unittest.TestCase):
    def run_operation(self, *, operation=Operation.RELOAD_CREDENTIALS, provider="elevenlabs",
                      load=None, save=None, build=None, override=None):
        config = SimpleNamespace(stt_provider=provider, secret_api_key=None,
                                 env=lambda _name: override)
        return prepare(config, operation, KEY,
                       load=load or (lambda **_kw: KEY),
                       save=save or (lambda _key, **_kw: True),
                       build=build or (lambda cfg: ("engine", cfg.secret_api_key, cfg.env("ELEVENLABS_API_KEY"))))

    def test_reload_existing_saved_key_without_reentry(self):
        self.assertEqual(self.run_operation().engine, ("engine", KEY, None))

    def test_save_failure_does_not_read_or_build(self):
        poison = lambda **_kw: self.fail("read after failed save")
        result = self.run_operation(operation=Operation.SAVE_ELEVENLABS_KEY,
                                    save=lambda _key, **_kw: False, load=poison)
        self.assertEqual(result.reason, "keyring_unavailable")
        self.assertIsNone(result.engine)

    def test_locked_cancel_missing_or_timeout_preserves_engine(self):
        for load in (lambda **_kw: None, lambda **_kw: (_ for _ in ()).throw(TimeoutError())):
            with self.subTest(load=load):
                self.assertIsNone(self.run_operation(load=load).engine)

    def test_saved_but_readback_failed_is_partial(self):
        result = self.run_operation(operation=Operation.SAVE_ELEVENLABS_KEY,
                                    load=lambda **_kw: None)
        self.assertTrue(result.saved)
        self.assertEqual(result.reason, "saved_reload_unconfirmed")

    def test_engine_failure_does_not_produce_replacement(self):
        result = self.run_operation(build=lambda _cfg: (_ for _ in ()).throw(RuntimeError(KEY)))
        self.assertEqual(result.reason, "reload_failed")
        self.assertNotIn(KEY, repr(result))
        self.assertIsNone(result.engine)

    def test_local_selection_does_not_load_model_or_change_selection(self):
        result = self.run_operation(provider="whisper_local",
                                    build=lambda _cfg: self.fail("unrelated model load"))
        self.assertEqual(result.key, KEY)
        self.assertIsNone(result.engine)

    def test_explicit_override_still_wins_prepared_engine(self):
        self.assertEqual(self.run_operation(override="dummy-environment-key").engine[2],
                         "dummy-environment-key")

    def test_save_and_read_share_one_deadline(self):
        deadlines = []
        def save(_key, *, deadline):
            deadlines.append(deadline)
            return True
        def load(*, deadline, allow_prompt):
            deadlines.append(deadline)
            self.assertTrue(allow_prompt)
            return KEY
        self.run_operation(operation=Operation.SAVE_ELEVENLABS_KEY, save=save, load=load)
        self.assertEqual(len(deadlines), 2)
        self.assertEqual(deadlines[0], deadlines[1])

    def test_invalid_key_never_reaches_store(self):
        config = SimpleNamespace(stt_provider="elevenlabs")
        result = prepare(config, Operation.SAVE_ELEVENLABS_KEY, "bad key",
                         save=lambda _key, **_kw: self.fail("invalid key store"), load=None, build=None)
        self.assertEqual(result.reason, "invalid_key")

if __name__ == "__main__":
    unittest.main()
