"""One deadline for Secret Service replies and native prompt completion.

This adapter does not persist anything. Secret Service owns persistence and
unlock UI; all callers must execute this potentially blocking I/O off the
Qt main loop. A UI timeout is not proof that kernel I/O was interrupted.
"""
from __future__ import annotations
import time
from collections.abc import Callable

OPERATION_SECONDS = 15.0

class DeadlineConnection:
    def __init__(self, connection, *, deadline: float,
                 clock: Callable[[], float] = time.monotonic):
        self._connection = connection
        self._deadline = deadline
        self._clock = clock

    def remaining(self, requested: float | None = None) -> float:
        value = self._deadline - self._clock()
        if value <= 0:
            raise TimeoutError("Secret Service operation deadline expired")
        return value if requested is None else min(value, requested)

    def send_and_get_reply(self, message, *, timeout=None):
        return self._connection.send_and_get_reply(
            message, timeout=self.remaining(timeout))

    def recv_until_filtered(self, queue, *, timeout=None):
        return self._connection.recv_until_filtered(
            queue, timeout=self.remaining(timeout))

    def filter(self, rule):
        return self._connection.filter(rule)

    def close(self):
        self._connection.close()

def open_bounded_connection(*, deadline=None):
    # SecretStorage.dbus_init() adds match rules before a caller can set its
    # deadline. Build the same session connection with the deadline in place.
    from jeepney.io.blocking import DBusConnection, get_bus, prep_socket
    import secretstorage
    deadline = deadline if deadline is not None else time.monotonic() + OPERATION_SECONDS

    def remaining():
        value = deadline - time.monotonic()
        if value <= 0:
            raise TimeoutError("Secret Service operation deadline expired")
        return value

    class OpeningConnection(DBusConnection):
        def __init__(self, sock):
            self._hello_deadline = min(deadline, time.monotonic() + 1.0)
            super().__init__(sock)
            self._hello_deadline = None

        def io_remaining(self):
            value = remaining()
            if self._hello_deadline is not None:
                value = min(value, self._hello_deadline - time.monotonic())
            if value <= 0:
                raise TimeoutError("Secret Service operation deadline expired")
            return value

        def send_message(self, message, serial=None):
            # Jeepney times receives but its sendall otherwise blocks forever.
            # Apply the same total operation budget to Hello and every send.
            self.sock.settimeout(self.io_remaining())
            return super().send_message(message, serial=serial)

        send = send_message

        # DBusConnection.__init__ sends Hello before a facade can wrap it.
        # Override that same public reply method during construction as well.
        def send_and_get_reply(self, message, *, timeout=None):
            available = self.io_remaining()
            bound = available if timeout is None else min(available, timeout)
            return super().send_and_get_reply(message, timeout=bound)

    socket = prep_socket(get_bus("SESSION"), False, timeout=min(1.0, remaining()))
    try:
        raw = OpeningConnection(socket)
    except Exception:
        socket.close()
        raise
    connection = DeadlineConnection(raw, deadline=deadline)
    try:
        secretstorage.add_match_rules(connection)
    except Exception:
        connection.close()
        raise
    return connection
