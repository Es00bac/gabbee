import os
from pathlib import Path
import subprocess
from unittest.mock import Mock, patch

import pytest

from gabbee.voice_watchdog import (BACKEND, COMPOSITOR_KEY, SESSION_KEY, NATIVE_BACKEND, NATIVE_UNITS,
                                  PORTAL, UNITS, VOICE, Watchdog, desktop_environment)


class Harness(Watchdog):
    def __init__(self, native=False):
        with patch("gabbee.voice_watchdog.RecoveryReports"):
            super().__init__({"XDG_RUNTIME_DIR": "/tmp",
                              COMPOSITOR_KEY: "qindaqt-kwin" if native else "kwin_wayland"})
        self.events = []
        self.reports = Mock()
        self.reports.begin.return_value = True
        self.owners = {VOICE: ":1.1", PORTAL: ":1.2", self.backend: ":1.3"}
        self.status = {"state": 1, "enabled": True, "reasonCode": "ok"}
        self.saved = {"voice": ":1.1", "peers": [":1.2", ":1.3"], "last_repair": 0}
        self.has_session = True
        self.correct_display = True
        self.current_native_backend = False

    def restore_environment(self):
        self.events.append("environment")

    def owner(self, name):
        return self.owners[name]

    def snapshot(self):
        if not self.owners[VOICE]:
            self.owners[VOICE] = ":1.9"
            self.events.append("activate")
        return dict(self.status)

    def portal_on_desktop(self, owner):
        return bool(owner) and self.correct_display

    def native_session_owner(self, owner):
        return self.current_native_backend and owner == self.owners[self.backend]

    def shortcut_session_present(self, owner):
        return self.has_session

    def load_state(self):
        return dict(self.saved)

    def save_state(self, state):
        self.saved = dict(state)

    def run(self, *args, **kwargs):
        self.events.append(args)
        if "restart" in args:
            self.owners[PORTAL], self.owners[self.backend] = ":1.7", ":1.8"

    def restart_voice(self, owner):
        self.events.append("rebind")
        self.has_session = True
        self.owners[VOICE] = ":1.9"
        return True


@pytest.fixture(autouse=True)
def no_delays():
    with patch("gabbee.voice_watchdog.time.sleep"):
        yield


@pytest.mark.parametrize("native", [True, False])
def test_healthy_service_is_not_restarted(native):
    w = Harness(native=native)
    w.check()
    assert w.events == ["environment"]


def test_missing_portals_are_repaired_and_shortcuts_rebound():
    w = Harness()
    w.owners[PORTAL] = ""
    w.check()
    assert "rebind" in w.events
    assert any(isinstance(e, tuple) and "restart" in e for e in w.events)
    assert w.saved["peers"] == [":1.7", ":1.8"]


@pytest.mark.parametrize("state", [0, 2, 3, 4, 5])
def test_busy_or_unknown_voice_defers_repair_without_forgetting_it(state):
    w = Harness()
    w.status["state"] = state
    w.owners[BACKEND] = ""
    before = dict(w.saved)
    w.check()
    assert w.events == ["environment"]
    assert w.saved == before
    w.status["state"] = 1
    w.check()
    assert "rebind" in w.events


def test_error_does_not_trigger_restart_when_transport_healthy():
    w = Harness()
    w.status["state"] = 6
    w.check()
    assert w.events == ["environment"]


def test_error_can_reconnect_a_broken_transport_without_retrying_audio():
    w = Harness()
    w.status["state"] = 6
    w.has_session = False
    w.check()
    assert w.events == ["environment", "rebind"]


def test_disabled_voice_is_respected():
    w = Harness()
    w.status["enabled"] = False
    w.owners[PORTAL] = ""
    w.check()
    assert w.events == ["environment"]


def test_replaced_backend_rebinds_even_with_existing_frontend_session():
    w = Harness()
    w.owners[BACKEND] = ":1.4"
    w.check()
    assert w.events == ["environment", "rebind"]
    assert w.reports.begin.call_args.kwargs["dependency_generation"] == ":1.2|:1.4"


def test_missing_provider_does_not_bypass_crash_limit_as_dependency_restart():
    w = Harness()
    w.owners[VOICE] = ""
    w.owners[BACKEND] = ":1.4"
    w.reports.begin.return_value = False
    w.check()
    assert w.events == ["environment"]
    assert w.reports.begin.call_args.kwargs["dependency_generation"] is None


def test_missing_provider_is_activated():
    w = Harness()
    w.owners[VOICE] = ""
    w.check()
    assert w.events == ["environment", "activate"]


def test_wrong_portal_display_is_repaired():
    w = Harness()
    w.correct_display = False
    w.check()
    assert "rebind" in w.events
    assert any(isinstance(e, tuple) and "restart" in e for e in w.events)


def test_protected_native_portal_uses_exact_systemd_main_pid():
    w = Watchdog({"XDG_RUNTIME_DIR": "/tmp", "DISPLAY": ":1",
                  "WAYLAND_DISPLAY": "qindaqt-0", COMPOSITOR_KEY: "qindaqt-kwin"})
    with patch.object(w, "bus_call", return_value=31950), \
         patch("gabbee.voice_watchdog.process_environment", side_effect=PermissionError), \
         patch.object(w, "run", return_value="31950\n") as run:
        assert w.portal_on_desktop(":1.3")
        run.assert_called_once_with("systemctl", "--user", "show", "--property=MainPID",
                                    "--value", "xdg-desktop-portal-qindaqt.service")
        run.return_value = "31951\n"
        assert not w.portal_on_desktop(":1.3")


def test_protected_native_portal_accepts_only_current_physical_session_child():
    w = Watchdog({"XDG_RUNTIME_DIR": "/tmp", "DISPLAY": ":1",
                  "WAYLAND_DISPLAY": "qindaqt-0", COMPOSITOR_KEY: "qindaqt-kwin",
                  SESSION_KEY: "64076:current-birth"})
    with patch.object(w, "bus_call", return_value=77879), \
         patch("gabbee.voice_watchdog.process_environment", side_effect=PermissionError), \
         patch("gabbee.voice_watchdog.process_arguments",
               return_value=["/usr/libexec/xdg-desktop-portal-qindaqt"]), \
         patch("gabbee.voice_watchdog.Path.stat", return_value=type("Owner", (), {"st_uid": os.getuid()})()), \
         patch("gabbee.voice_watchdog.process_parent_and_birth",
               side_effect=[(64076, "portal-birth"), (1000, "current-birth")]) as lineage, \
         patch.object(w, "run") as run:
        assert w.portal_on_desktop(":1.3")
        assert lineage.call_count == 2
        run.assert_not_called()
    with patch("gabbee.voice_watchdog.process_arguments",
               return_value=["/usr/libexec/xdg-desktop-portal-qindaqt"]), \
         patch("gabbee.voice_watchdog.Path.stat", return_value=type("Owner", (), {"st_uid": os.getuid()})()), \
         patch("gabbee.voice_watchdog.process_parent_and_birth",
               side_effect=[(64076, "portal-birth"), (1000, "reused-birth")]):
        assert not w.native_session_portal(77879)


def test_readable_portal_with_wrong_display_is_not_accepted_by_pid():
    w = Watchdog({"XDG_RUNTIME_DIR": "/tmp", "DISPLAY": ":1",
                  "WAYLAND_DISPLAY": "qindaqt-0", COMPOSITOR_KEY: "qindaqt-kwin"})
    with patch.object(w, "bus_call", return_value=31950), \
         patch("gabbee.voice_watchdog.process_environment",
               return_value={"DISPLAY": ":2", "WAYLAND_DISPLAY": "qindaqt-0"}), \
         patch.object(w, "run") as run:
        assert not w.portal_on_desktop(":1.3")
        run.assert_not_called()


def test_repair_cooldown_bounds_repeated_failure():
    w = Harness()
    w.saved["last_repair"] = 95
    w.has_session = False
    with patch("gabbee.voice_watchdog.time.time", return_value=100):
        w.check()
    assert w.events == ["environment"]


def test_new_physical_login_restarts_old_portals_even_with_the_same_display():
    w = Harness(native=True)
    w.session_generation = "64076:next-birth"
    w.saved["session_generation"] = "11031:prior-birth"
    w.saved["last_repair"] = 95
    with patch("gabbee.voice_watchdog.time.time", return_value=100):
        w.check()
    assert ("systemctl", "--user", "restart", *NATIVE_UNITS) in w.events
    assert "rebind" in w.events
    assert w.reports.begin.call_args.kwargs["dependency_generation"] == w.session_generation
    assert w.saved["session_generation"] == w.session_generation


def test_new_physical_login_keeps_already_replaced_native_portal_pair():
    w = Harness(native=True)
    w.session_generation = "77836:current-birth"
    w.saved["session_generation"] = "64076:prior-birth"
    w.owners[VOICE] = ":1.9"
    w.owners[PORTAL] = ":1.7"
    w.owners[w.backend] = ":1.8"
    w.check()
    assert w.events == ["environment"]
    assert w.saved["session_generation"] == w.session_generation


def test_new_physical_login_restarts_only_frontend_retained_from_old_session():
    w = Harness(native=True)
    w.session_generation = "77836:current-birth"
    w.saved["session_generation"] = "64076:prior-birth"
    w.owners[VOICE] = ":1.9"
    w.owners[w.backend] = ":1.8"
    w.check()
    assert ("systemctl", "--user", "restart", "xdg-desktop-portal.service") in w.events
    assert not any(isinstance(e, tuple) and "restart" in e and
                   "xdg-desktop-portal-qindaqt.service" in e for e in w.events)


def test_reused_bus_name_does_not_restart_current_physical_backend_child():
    w = Harness(native=True)
    w.session_generation = "77836:current-birth"
    w.saved["session_generation"] = "64076:prior-birth"
    w.current_native_backend = True
    w.check()
    assert ("systemctl", "--user", "restart", "xdg-desktop-portal.service") in w.events
    assert not any(isinstance(e, tuple) and "restart" in e and
                   "xdg-desktop-portal-qindaqt.service" in e for e in w.events)


def test_matching_physical_login_does_not_restart_healthy_portals():
    w = Harness(native=True)
    w.session_generation = "64076:current-birth"
    w.saved["session_generation"] = w.session_generation
    w.check()
    assert w.events == ["environment"]


@pytest.mark.parametrize("state,enabled", [(3, True), (4, True), (1, False)])
def test_restart_rechecks_state_immediately_before_signalling(state, enabled):
    w = Harness()
    w.status.update(state=state, enabled=enabled)
    with patch("gabbee.voice_watchdog.os.pidfd_open") as pidfd:
        assert not Watchdog.restart_voice(w, ":1.1")
        pidfd.assert_not_called()


@pytest.mark.parametrize("compositor", ["qindaqt-kwin", "kwin_wayland"])
def test_virtual_desktop_is_never_authoritative(tmp_path, compositor):
    proc = tmp_path / "12"
    proc.mkdir()
    (proc / "comm").write_text("qindaqt-session\n")
    (proc / "stat").write_text("12 (qindaqt-session) S 11 0 0")
    with patch("gabbee.voice_watchdog.Path", side_effect=lambda p: tmp_path if p == "/proc" else Path(p)), \
         patch("gabbee.voice_watchdog.process_arguments", return_value=[compositor, "--drm", "--virtual"]), \
         patch("gabbee.voice_watchdog.process_environment") as env:
        assert desktop_environment() is None
        env.assert_not_called()


@pytest.mark.parametrize("compositor", ["qindaqt-kwin", "kwin_wayland"])
def test_physical_desktop_environment_excludes_secrets(tmp_path, compositor):
    proc = tmp_path / "12"
    proc.mkdir()
    (proc / "comm").write_text("qindaqt-session\n")
    (proc / "stat").write_text("12 (qindaqt-session) S 11 0 0")
    source = {"DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
              "WAYLAND_DISPLAY": "qindaqt-0", "XDG_RUNTIME_DIR": "/run/user/1000",
              "PRIVATE_KEY": "do-not-copy"}
    with patch("gabbee.voice_watchdog.Path", side_effect=lambda p: tmp_path if p == "/proc" else Path(p)), \
         patch("gabbee.voice_watchdog.process_arguments", return_value=[f"/usr/bin/{compositor}", "--drm"]), \
         patch("gabbee.voice_watchdog.process_environment", return_value=source):
        env = desktop_environment()
        assert env["WAYLAND_DISPLAY"] == "qindaqt-0"
        assert "PRIVATE_KEY" not in env
        assert env[COMPOSITOR_KEY] == compositor
        assert env[SESSION_KEY].startswith("12:")
        with patch("gabbee.voice_watchdog.RecoveryReports"):
            watchdog = Watchdog(env)
        assert COMPOSITOR_KEY not in watchdog.desktop
        assert COMPOSITOR_KEY not in watchdog.env
        assert SESSION_KEY not in watchdog.desktop
        assert SESSION_KEY not in watchdog.env
        assert watchdog.backend == (NATIVE_BACKEND if compositor == "qindaqt-kwin" else BACKEND)


def test_snapshot_drops_transcript_fields():
    w = Watchdog({"XDG_RUNTIME_DIR": "/tmp"})
    with patch.object(w, "call", return_value={k: {"data": v} for k, v in
                      {"state": 1, "enabled": True, "reasonCode": "ok",
                       "lastText": "private", "partialText": "private"}.items()}):
        assert w.snapshot() == {"state": 1, "enabled": True, "reasonCode": "ok"}


def test_display_probe_discards_the_complete_snapshot(tmp_path):
    w = Watchdog({"XDG_RUNTIME_DIR": str(tmp_path)})
    with patch("gabbee.voice_watchdog.subprocess.run", return_value=Mock(returncode=0)) as run:
        assert w.display_snapshot_responds()
    assert run.call_args.args[0][-1] == "GetSnapshot"
    assert run.call_args.kwargs["stdout"] == subprocess.DEVNULL
    assert run.call_args.kwargs["stderr"] == subprocess.DEVNULL


def test_unloaded_unit_reset_failure_does_not_prevent_restart():
    w = Harness()
    w.owners[PORTAL] = ""
    original = w.run
    def run(*args, **kwargs):
        if "reset-failed" in args:
            assert kwargs["check"] is False
            return ""
        return original(*args, **kwargs)
    w.run = run
    w.check()
    assert "rebind" in w.events


def test_new_login_replaces_manager_environment_without_runtime_pins(tmp_path):
    first = {"XDG_RUNTIME_DIR": str(tmp_path), "XDG_CURRENT_DESKTOP": "QindaQt",
             "WAYLAND_DISPLAY": "qindaqt-old", "DISPLAY": ":0",
             "DBUS_SESSION_BUS_ADDRESS": "unix:path=old", "XDG_SESSION_DESKTOP": "QindaQt"}
    current = dict(first)
    calls = []
    def run(*args, **kwargs):
        calls.append(args)
        if args[0] == "systemctl":
            return "\n".join(f"{key}={value}" for key, value in current.items())
        current.update(w.desktop)
        return ""
    w = Watchdog(first)
    w.run = run
    w.restore_environment()
    assert len(calls) == 1
    w = Watchdog(dict(first, WAYLAND_DISPLAY="qindaqt-new", DISPLAY=":1",
                     DBUS_SESSION_BUS_ADDRESS="unix:path=new"))
    w.run = run
    w.restore_environment()
    assert current == w.desktop
    assert calls[-1][0] == 'dbus-update-activation-environment'
    assert not (tmp_path / 'gabbee-voice-watchdog').exists()


def test_packaged_dropins_do_not_override_new_login_environment():
    root = Path(__file__).resolve().parents[1] / 'share/systemd/user'
    for path in root.glob('*.service.d/90-gabbee-physical-session.conf'):
        assert 'EnvironmentFile=' not in path.read_text()
    backend = root / 'plasma-xdg-desktop-portal-kde.service.d/90-gabbee-physical-session.conf'
    assert 'Environment=XDG_CURRENT_DESKTOP=KDE' in backend.read_text()


def test_qindaqt_units_keep_their_own_restart_policy():
    # QindaQt services own Restart= and StartLimit*= (stability round
    # 2026-10-16). Gabbee must not ship drop-ins that tighten them: the former
    # StartLimitBurst=2 per 60 s could leave a desktop service dead until the
    # next login.
    root = Path(__file__).resolve().parents[1] / 'share/systemd/user'
    assert not (root / 'desktop-recovery.conf').exists()
    for path in root.glob('qindaqt-*.service.d/*.conf'):
        text = path.read_text()
        assert 'StartLimit' not in text and 'Restart' not in text


@pytest.mark.parametrize("native", [True, False])
def test_repair_is_bound_to_physical_compositor_backend_and_units(native):
    w = Harness(native=native)
    selected = NATIVE_BACKEND if native else BACKEND
    other = BACKEND if native else NATIVE_BACKEND
    units = NATIVE_UNITS if native else UNITS
    w.owners[selected] = ""
    w.owner = Mock(wraps=w.owner)
    w.check()
    assert ("systemctl", "--user", "restart", units[0]) in w.events
    assert [("systemctl", "--user", "reset-failed", units[0])] == [
        event for event in w.events if isinstance(event, tuple) and "reset-failed" in event]
    assert all(call.args[0] != other for call in w.owner.call_args_list)
    assert w.saved["peers"] == [":1.7", ":1.8"]


@pytest.mark.parametrize("native", [True, False])
def test_backend_restart_failure_never_switches_to_other_mode(native):
    w = Harness(native=native)
    w.owners[w.backend] = ""
    run = w.run
    def fail_restart(*args, **kwargs):
        if "restart" in args:
            raise RuntimeError("selected backend failed")
        return run(*args, **kwargs)
    w.run = fail_restart
    with pytest.raises(RuntimeError, match="selected backend failed"):
        w.check()
    assert "rebind" not in w.events
    assert w.saved["peers"] == [":1.2", ":1.3"]
    assert all(event[-1] in w.units for event in w.events
               if isinstance(event, tuple) and "reset-failed" in event)


def test_multiple_native_and_stock_physical_desktops_are_not_chosen(tmp_path):
    for pid, parent in ((12, 11), (22, 21)):
        proc = tmp_path / str(pid)
        proc.mkdir()
        (proc / "comm").write_text("qindaqt-session\n")
        (proc / "stat").write_text(f"{pid} (qindaqt-session) S {parent} 0 0")
    source = {"DBUS_SESSION_BUS_ADDRESS": "unix:path=test", "WAYLAND_DISPLAY": "test",
              "XDG_RUNTIME_DIR": "/tmp"}
    with patch("gabbee.voice_watchdog.Path", side_effect=lambda p: tmp_path if p == "/proc" else Path(p)), \
         patch("gabbee.voice_watchdog.process_arguments", side_effect=lambda pid: [
             "qindaqt-kwin" if pid == 11 else "kwin_wayland", "--drm"]), \
         patch("gabbee.voice_watchdog.process_environment", return_value=source):
        assert desktop_environment() is None
