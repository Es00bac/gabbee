"""Regression: a surviving frontend object must not hide native session loss."""

from unittest.mock import Mock, patch

import pytest

from gabbee.voice_watchdog import COMPOSITOR_KEY, PORTAL, Watchdog


SESSION = "/org/freedesktop/portal/desktop/session/1_27/gabbee_session_shortcuts"


@pytest.mark.parametrize("backend_paths,expected", [
    (SESSION, True),
    ("/org/freedesktop/portal/desktop", False),
    (SESSION.replace("1_27", "1_99"), False),
])
def test_native_session_must_survive_at_both_portal_ends(backend_paths, expected):
    with patch("gabbee.voice_watchdog.RecoveryReports"):
        w = Watchdog({COMPOSITOR_KEY: "qindaqt-kwin", "XDG_RUNTIME_DIR": "/tmp"})
    w.bus_call = Mock(return_value=123)
    w.owner = Mock(return_value=":1.8")
    w.run = Mock(side_effect=[SESSION, backend_paths])
    assert w.shortcut_session_present(":1.20") is expected
    assert w.run.call_args.args[-1] == ":1.8"


def test_replacement_backend_cannot_validate_the_old_session():
    with patch("gabbee.voice_watchdog.RecoveryReports"):
        w = Watchdog({COMPOSITOR_KEY: "qindaqt-kwin", "XDG_RUNTIME_DIR": "/tmp"})
    w.bus_call = Mock(return_value=123)
    w.owner = Mock(side_effect=[":1.8", ":1.9"])
    w.run = Mock(side_effect=[SESSION, SESSION])
    assert not w.shortcut_session_present(":1.20")


def test_another_provider_session_does_not_count():
    with patch("gabbee.voice_watchdog.RecoveryReports"):
        w = Watchdog({COMPOSITOR_KEY: "qindaqt-kwin", "XDG_RUNTIME_DIR": "/tmp"})
    w.bus_call = Mock(side_effect=[123, 456])
    w.owner = Mock(return_value=":1.8")
    w.run = Mock(side_effect=[SESSION, SESSION])
    assert not w.shortcut_session_present(":1.20")


def test_missing_native_owner_is_not_healthy():
    with patch("gabbee.voice_watchdog.RecoveryReports"):
        w = Watchdog({COMPOSITOR_KEY: "qindaqt-kwin", "XDG_RUNTIME_DIR": "/tmp"})
    w.bus_call = Mock(return_value=123)
    w.owner = Mock(return_value="")
    w.run = Mock(return_value=SESSION)
    assert not w.shortcut_session_present(":1.20")
    assert w.run.call_count == 1


def test_an_old_session_does_not_mask_another_live_session_for_the_same_provider():
    with patch("gabbee.voice_watchdog.RecoveryReports"):
        w = Watchdog({COMPOSITOR_KEY: "qindaqt-kwin", "XDG_RUNTIME_DIR": "/tmp"})
    w.bus_call = Mock(return_value=123)
    w.owner = Mock(return_value=":1.8")
    old = SESSION.replace("1_27", "1_26")
    w.run = Mock(side_effect=[old + "\n" + SESSION, SESSION])
    assert w.shortcut_session_present(":1.20")


def test_stock_kde_keeps_its_existing_frontend_probe():
    with patch("gabbee.voice_watchdog.RecoveryReports"):
        w = Watchdog({COMPOSITOR_KEY: "kwin_wayland", "XDG_RUNTIME_DIR": "/tmp"})
    w.bus_call = Mock(return_value=123)
    w.owner = Mock()
    w.run = Mock(return_value=SESSION)
    assert w.shortcut_session_present(":1.20")
    w.owner.assert_not_called()
    assert w.run.call_args.args[-1] == PORTAL
