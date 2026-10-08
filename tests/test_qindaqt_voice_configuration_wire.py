from __future__ import annotations
import unittest
from gabbee.qindaqt_voice_configuration_wire import (
    ConfigurationSnapshot, Operation, Status, result, valid_key, valid_identity)

class VoiceConfigurationWireTests(unittest.TestCase):
    def test_secret_bounds_and_controls(self):
        for value in ("", "x" * 513, " key", "key\n", "\0", "雪", "\ud800", None):
            self.assertFalse(valid_key(value))
        self.assertTrue(valid_key("test-only-dummy-key"))
        self.assertTrue(valid_key("x" * 512))

    def test_identity_is_unsigned_nonzero_not_boolean(self):
        for value in (0, -1, True, False, 1 << 64, "1"):
            self.assertFalse(valid_identity(value))
        self.assertTrue(valid_identity((1 << 64) - 1))

    def test_no_secret_fields_or_reflection(self):
        state = ConfigurationSnapshot("elevenlabs", "whisper_local", "unresolved",
                                      "reload_required", True, False, False, True)
        payload = state.payload(1)
        self.assertEqual(len(payload), 10)
        self.assertTrue(payload["fallbackActive"])
        self.assertEqual(payload["effectiveProvider"], "whisper_local")
        self.assertNotIn("key", payload)
        self.assertNotIn("secret", payload)
        self.assertNotIn("test-only-dummy-key", repr(payload))

    def test_environment_override_remains_truthful(self):
        state = ConfigurationSnapshot("elevenlabs", "elevenlabs", "environment",
                                      "ready", False, True, True, True)
        payload = state.payload(2)
        self.assertTrue(payload["environmentOverride"])
        self.assertEqual(payload["credentialSource"], "environment")

    def test_values_refuse_hostile_diagnostics(self):
        with self.assertRaises(ValueError):
            ConfigurationSnapshot("elevenlabs", "whisper_local", "unresolved",
                                  "dummy-key=credential", True, False, False, True).payload(1)
        payload = result(1, 2, Operation.RELOAD_CREDENTIALS, Status.FAILED, "keyring_unavailable")
        self.assertEqual(payload["status"], 2)
        self.assertEqual(payload["reasonCode"], "keyring_unavailable")

if __name__ == "__main__":
    unittest.main()
