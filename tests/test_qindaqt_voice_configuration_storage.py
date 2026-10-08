import os
import sys
import types
import unittest
from unittest.mock import patch
from gabbee import secret_store
from gabbee.qindaqt_voice_configuration_storage import DeadlineConnection, open_bounded_connection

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
        library = types.SimpleNamespace(get_default_collection=lambda conn: item, Collection=lambda conn: item)
        with patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent"}), \
             patch.dict(sys.modules, {"secretstorage": library}), \
             patch("gabbee.qindaqt_voice_configuration_storage.open_bounded_connection",
                   return_value=item.connection):
            return secret_store._collection(allow_prompt=allow_prompt)

    def test_generator_search_reads_one_item_and_closes(self):
        item = types.SimpleNamespace(is_locked=lambda: False,
                                     get_secret=lambda: b"test-only-dummy-key")
        collection = types.SimpleNamespace(connection=Connection(),
            search_items=lambda _attributes: (value for value in [item]))
        with patch("gabbee.secret_store._collection", return_value=collection):
            self.assertEqual(secret_store.load_api_key(), "test-only-dummy-key")
        self.assertTrue(collection.connection.closed)

    def test_duplicate_generator_is_bounded_and_never_reads_secret(self):
        def items(_attributes):
            yield object()
            yield object()
            self.fail("duplicate search must stop at two")
        collection = types.SimpleNamespace(connection=Connection(), search_items=items)
        with patch("gabbee.secret_store._collection", return_value=collection):
            self.assertIsNone(secret_store.load_api_key())
        self.assertTrue(collection.connection.closed)

    def test_missing_default_at_startup_never_creates_or_prompts(self):
        connection = Connection()
        def missing(_connection):
            raise RuntimeError("missing default")
        library = types.SimpleNamespace(Collection=missing,
            get_default_collection=lambda _conn: self.fail("startup creation or prompt"))
        with patch.dict(os.environ, {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent"}), \
             patch.dict(sys.modules, {"secretstorage": library}), \
             patch("gabbee.qindaqt_voice_configuration_storage.open_bounded_connection", return_value=connection):
            self.assertIsNone(secret_store.load_api_key())
        self.assertTrue(connection.closed)

    def test_expired_deadline_never_opens_socket(self):
        with patch("gabbee.qindaqt_voice_configuration_storage.time.monotonic", return_value=5), \
             patch("jeepney.io.blocking.prep_socket", side_effect=AssertionError("expired socket open")):
            with self.assertRaises(TimeoutError):
                open_bounded_connection(deadline=4)

    def test_socket_send_and_hello_share_remaining_deadline(self):
        timeouts = []
        socket = types.SimpleNamespace(settimeout=timeouts.append, close=lambda: None)
        class Raw:
            def __init__(self, sock):
                self.sock = sock
                self.send_message("Hello")
            def send_message(self, _message, serial=None):
                return None
            def close(self):
                pass
        with patch("gabbee.qindaqt_voice_configuration_storage.time.monotonic", return_value=4), \
             patch("jeepney.io.blocking.DBusConnection", Raw), \
             patch("jeepney.io.blocking.get_bus", return_value="unused"), \
             patch("jeepney.io.blocking.prep_socket", return_value=socket) as prep, \
             patch("secretstorage.add_match_rules", lambda conn: conn._connection.send_message("AddMatch")):
            connection = open_bounded_connection(deadline=4.5)
            connection.close()
        prep.assert_called_once_with("unused", False, timeout=0.5)
        self.assertEqual(timeouts, [0.5, 0.5])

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
