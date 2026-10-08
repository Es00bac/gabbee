import os
import sys
import types
import unittest
from unittest.mock import patch
from gabbee import secret_store
from gabbee.qindaqt_voice_configuration_storage import DeadlineConnection

class Connection:
    def __init__(self):
        self.calls = []
        self.closed = False
    def send_and_get_reply(self, message, *, timeout):
        self.calls.append(timeout)
        return "dummy"
    def recv_until_filtered(self, queue, *, timeout):
        self.calls.append(timeout)
        return "dummy"
    def close(self):
        self.closed = True
    def remaining(self):
        return 3.0

class Collection:
    def __init__(self, *, dismissed=False, after=False):
        self.connection = Connection()
        self.dismissed = dismissed
        self.after = after
        self.unlocked = False
        self.prompted = False
    def is_locked(self):
        return self.after if self.unlocked else True
    def unlock(self, *, timeout):
        self.prompted = True
        self.unlocked = True
        return self.dismissed

class SecureStorageTests(unittest.TestCase):
    def collection(self, item, *, allow_prompt):
        library = types.SimpleNamespace(get_default_collection=lambda conn: item)
        with patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent"}), \
             patch.dict(sys.modules, {"secretstorage": library}), \
             patch("gabbee.qindaqt_voice_configuration_storage.open_bounded_connection",
                   return_value=item.connection):
            return secret_store._collection(allow_prompt=allow_prompt)

    def test_startup_does_not_prompt(self):
        item = Collection()
        self.assertIsNone(self.collection(item, allow_prompt=False))
        self.assertFalse(item.prompted)
        self.assertTrue(item.connection.closed)

    def test_false_means_unlock_succeeded(self):
        item = Collection(dismissed=False, after=False)
        self.assertIs(self.collection(item, allow_prompt=True), item)
        self.assertTrue(item.prompted)

    def test_true_means_cancelled(self):
        item = Collection(dismissed=True)
        self.assertIsNone(self.collection(item, allow_prompt=True))
        self.assertTrue(item.connection.closed)

    def test_lock_readback_is_authoritative(self):
        item = Collection(dismissed=False, after=True)
        self.assertIsNone(self.collection(item, allow_prompt=True))

    def test_prompt_timeout_is_closed(self):
        item = Collection()
        item.unlock = lambda **kwargs: (_ for _ in ()).throw(TimeoutError("dummy"))
        self.assertIsNone(self.collection(item, allow_prompt=True))
        self.assertTrue(item.connection.closed)

    def test_deadline_covers_reply_and_prompt_and_expires(self):
        clock = [1.0]
        connection = Connection()
        deadline = DeadlineConnection(connection, deadline=5, clock=lambda: clock[0])
        deadline.send_and_get_reply("dummy")
        clock[0] = 3
        deadline.recv_until_filtered("dummy")
        self.assertEqual(connection.calls, [4, 2])
        clock[0] = 5
        with self.assertRaises(TimeoutError):
            deadline.send_and_get_reply("dummy")
        self.assertEqual(len(connection.calls), 2)

if __name__ == "__main__":
    unittest.main()
