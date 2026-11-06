"""Re-create a GlobalShortcuts portal Session that the portal ended.

Mixed into ``PortalPushToTalkBinding``. The host owns the Session state
(``_session_handle``, ``_registered_ids`` and the request-done flags), the
status reporting (``_emit_all_statuses``) and ``_request_session``. Everything
here runs on the binding's GLib thread, except ``_stop_session_recovery``,
which ``close()`` calls from the owning thread.
"""
from __future__ import annotations

from gi.repository import GLib

PORTAL_SERVICE = "org.freedesktop.portal.Desktop"
SESSION_INTERFACE = "org.freedesktop.portal.Session"
DBUS_SERVICE = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"


class PortalSessionRecovery:
    # AGENT-GUARD: the portal can end this binding's Session on its own. Its
    # frontend restarts (NameOwnerChanged; the dictation watchdog restarts
    # xdg-desktop-portal after a login), or the desktop retires the Session
    # (Session.Closed). Nothing reports anything at press time, so without
    # re-creating the Session here a working hotkey silently stays dead until
    # Gabbee restarts. Only creating the Session is retried, with backoff
    # capped at a minute. A bind the user declined or that failed is never
    # re-asked from here, so a refused prompt cannot come back in a loop.
    RECONNECT_DELAYS = (1, 2, 5, 10, 30, 60)

    def _init_session_recovery(self) -> None:
        self._closing = False
        self._reconnecting = False
        self._reconnect_attempts = 0
        self._reconnect_source: int | None = None

    def _watch_session_lifetime(self, bus) -> None:
        bus.add_signal_receiver(
            self._on_session_closed,
            signal_name="Closed",
            dbus_interface=SESSION_INTERFACE,
            bus_name=PORTAL_SERVICE,
            path_keyword="path",
        )
        bus.add_signal_receiver(
            self._on_portal_owner_changed,
            signal_name="NameOwnerChanged",
            dbus_interface=DBUS_SERVICE,
            bus_name=DBUS_SERVICE,
            path=DBUS_PATH,
            arg0=PORTAL_SERVICE,
        )

    def _stop_session_recovery(self) -> None:
        self._closing = True
        source, self._reconnect_source = self._reconnect_source, None
        if source is not None:
            GLib.source_remove(source)

    def _on_session_closed(self, *_details, path=None) -> None:
        if self._session_handle is None or str(path) != self._session_handle:
            return
        self._session_lost("The desktop ended the global shortcut session")

    def _on_portal_owner_changed(self, _name, old_owner, _new_owner) -> None:
        # The frontend that held this Session is gone, and the Session with
        # it, even when a new frontend already took the name.
        if old_owner and self._session_handle is not None:
            self._session_lost("The desktop portal restarted")

    def _session_lost(self, reason: str) -> None:
        self._session_handle = None
        self._registered_ids.clear()
        self._registered = False
        self._binding_specs_pending = []
        # Late replies to the lost Session's requests must not revive it.
        self._create_session_done = True
        self._list_shortcuts_done = True
        self._bind_shortcuts_done = True
        if self._closing:
            return
        self._reconnecting = True
        self._emit_all_statuses(
            False,
            lambda spec: f"{reason}; restoring {spec.shortcut_text}. Focus Gabbee to use it locally meanwhile.",
        )
        self._schedule_reconnect()

    def _schedule_reconnect(self) -> None:
        if self._closing or not self._reconnecting or self._reconnect_source is not None:
            return
        delay = self.RECONNECT_DELAYS[min(self._reconnect_attempts, len(self.RECONNECT_DELAYS) - 1)]
        self._reconnect_attempts += 1
        self._reconnect_source = GLib.timeout_add_seconds(delay, self._reconnect)

    def _reconnect(self) -> bool:
        self._reconnect_source = None
        if not self._closing:
            self._request_session()
        return False

    def _reconnected(self) -> None:
        self._reconnecting = False
        self._reconnect_attempts = 0
