from __future__ import annotations

from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest
from PyQt6 import QtDBus
from PyQt6.QtWidgets import QApplication

from gabbee import desktop


NATIVE = ("org.qindaqt.KWin", "/org/qindaqt/KWin/Scripting", "org.qindaqt.KWin")
STOCK = ("org.kde.KWin", "/Scripting", "org.kde.kwin")


class Registry:
    def __init__(self, names, *, valid=True):
        self.names = set(names)
        self.valid = valid
        self.queries = []

    def isServiceRegistered(self, name):
        self.queries.append(name)
        return SimpleNamespace(isValid=lambda: self.valid, value=lambda: name in self.names)


def discover(monkeypatch, registry, *, connected=True):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/nonexistent")
    monkeypatch.setattr(desktop.shutil, "which", lambda name: "/usr/bin/qdbus6")
    connection = SimpleNamespace(isConnected=lambda: connected, interface=lambda: registry)
    monkeypatch.setattr(QtDBus, "QDBusConnection", SimpleNamespace(sessionBus=lambda: connection))
    return desktop.KWinQtScriptBridge.try_create(), app


@pytest.mark.parametrize("names, expected, queries", [
    (["org.qindaqt.KWin", "org.kde.KWin"], NATIVE, ["org.qindaqt.KWin"]),
    (["org.qindaqt.KWin"], NATIVE, ["org.qindaqt.KWin"]),
    (["org.kde.KWin"], STOCK, ["org.qindaqt.KWin", "org.kde.KWin"]),
    ([], None, ["org.qindaqt.KWin", "org.kde.KWin"]),
])
def test_registered_native_preference_and_stock_fallback(monkeypatch, names, expected, queries):
    registry = Registry(names)
    bridge, app = discover(monkeypatch, registry)
    assert app is not None
    assert registry.queries == queries
    assert (bridge._endpoint if bridge else None) == expected


@pytest.mark.parametrize("fault", ["invalid-query", "missing-interface", "disconnected", "missing-address"])
def test_unknown_bus_never_selects_a_stock_alias(monkeypatch, fault):
    registry = Registry(["org.kde.KWin"], valid=fault != "invalid-query")
    bridge, app = discover(monkeypatch, None if fault == "missing-interface" else registry,
                           connected=fault != "disconnected")
    if fault == "missing-address":
        monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS")
        bridge = desktop.KWinQtScriptBridge.try_create()
    assert app is not None
    assert bridge is None
    if fault == "invalid-query":
        assert registry.queries == ["org.qindaqt.KWin"]


class Receiver:
    activated_result = True

    def __init__(self, received=True):
        self.received = received
        self.wait_calls = 0
        self.close_calls = 0

    def wait(self):
        self.wait_calls += 1
        return self.received

    def close(self):
        self.close_calls += 1


@pytest.mark.parametrize("endpoint", [NATIVE, STOCK])
@pytest.mark.parametrize("failure", [None, "load", "empty-id", "bad-id", "run", "run-timeout", "callback", "unload-timeout"])
def test_qdbus_argv_is_consistent_and_call_cleanup_survives_failure(monkeypatch, endpoint, failure):
    registry = Registry([endpoint[0]])
    bridge, app = discover(monkeypatch, registry)
    assert app is not None and bridge is not None
    receiver = Receiver(received=failure != "callback")
    monkeypatch.setattr(bridge, "_new_receiver", lambda: ("io.gabbee.Desktop.test", receiver))
    calls, script_files = [], []

    def qdbus(argv, **options):
        calls.append((argv, options))
        if len(calls) == 1:
            script_file = Path(argv[4])
            script_files.append(script_file)
            assert script_file.is_file()
            assert 'const wanted = "window-id";' in script_file.read_text()
            # Endpoint choice belongs to the bridge, even if registrations
            # change between load and run. No fallback may reuse this script ID.
            registry.names = {"org.kde.KWin" if endpoint == NATIVE else "org.qindaqt.KWin"}
            output = "" if failure == "empty-id" else "invalid" if failure == "bad-id" else "17\n"
            return SimpleNamespace(returncode=1 if failure == "load" else 0, stdout=output)
        if argv[3].endswith(".Script.run"):
            if failure == "run-timeout":
                raise subprocess.TimeoutExpired(argv, 2)
            return SimpleNamespace(returncode=1 if failure == "run" else 0)
        if failure == "unload-timeout":
            raise subprocess.TimeoutExpired(argv, 2)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(desktop.subprocess, "run", qdbus)
    success = failure in (None, "unload-timeout")
    assert bridge._activate_on_application_thread("window-id") is success
    service, path, interface = endpoint
    first = calls[0][0]
    assert first[:4] == ["/usr/bin/qdbus6", service, path, interface + ".Scripting.loadScript"]
    assert first[5].startswith("gabbee-window-")
    if failure in ("load", "empty-id", "bad-id"):
        assert len(calls) == 1
        assert receiver.wait_calls == 0
    else:
        assert len(calls) == 3
        assert calls[1][0] == ["/usr/bin/qdbus6", service, path + "/Script17", interface + ".Script.run"]
        assert calls[2][0] == ["/usr/bin/qdbus6", service, path, interface + ".Scripting.unloadScript", first[5]]
        assert all(options["timeout"] == 2 for _, options in calls)
        assert receiver.wait_calls == (0 if failure in ("run", "run-timeout") else 1)
    assert registry.queries == (["org.qindaqt.KWin"] if endpoint == NATIVE else ["org.qindaqt.KWin", "org.kde.KWin"])
    assert receiver.close_calls == 1
    assert all(not p.exists() for p in script_files)
