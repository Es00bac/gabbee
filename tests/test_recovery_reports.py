import json
from unittest.mock import Mock, patch

from gabbee.recovery_reports import RecoveryReports
from gabbee.desktop_recovery import check_desktop_services


def test_immediate_recurrence_stops_restarts_and_reports(tmp_path):
    r = RecoveryReports(tmp_path)
    with patch("gabbee.recovery_reports.time.time", return_value=100):
        assert r.begin("dictation", {})
        r.finish("dictation", True, {})
    with patch("gabbee.recovery_reports.time.time", return_value=120):
        assert not r.begin("dictation", {})
    assert r.states["dictation"]["blocked"]
    assert len(list((tmp_path / "pending").glob("*.json"))) == 3
    assert not RecoveryReports(tmp_path).begin("dictation", {})


def test_failed_repair_stays_blocked_across_reboot(tmp_path):
    r = RecoveryReports(tmp_path)
    r.begin("audio", {})
    r.finish("audio", False, {})
    assert not RecoveryReports(tmp_path).begin("audio", {})


def test_replaced_dependency_allows_one_reconnect_without_disabling_crash_limit(tmp_path):
    r = RecoveryReports(tmp_path)
    r.finish("dictation", False, {})
    assert r.begin("dictation", {}, dependency_generation=":1.2|:1.3")
    r.finish("dictation", False, {})
    assert not r.begin("dictation", {}, dependency_generation=":1.2|:1.3")
    assert not r.begin("dictation", {})
    assert r.begin("dictation", {}, dependency_generation=":1.4|:1.5")


def test_manual_recovery_rearms_after_healthy_minute(tmp_path):
    r = RecoveryReports(tmp_path)
    r.finish("audio", False, {})
    with patch("gabbee.recovery_reports.time.time", return_value=100):
        r.healthy("audio")
    with patch("gabbee.recovery_reports.time.time", return_value=161):
        r.healthy("audio")
        assert r.begin("audio", {})


def test_offline_qinda_retains_private_report_for_retry(tmp_path):
    r = RecoveryReports(tmp_path)
    r.report("audio", "test", {})
    p = next((tmp_path / "pending").glob("*.json"))
    assert p.stat().st_mode & 0o777 == 0o600
    with patch("gabbee.recovery_reports.subprocess.run", return_value=Mock(returncode=255)):
        r.deliver_one()
    assert p.exists()
    with patch("gabbee.recovery_reports.subprocess.run", return_value=Mock(returncode=0)):
        r.deliver_one()
    assert not p.exists()
    assert (tmp_path / "sent" / p.name).exists()


def test_systemd_start_limit_is_reported_without_clearing_it(tmp_path):
    r = RecoveryReports(tmp_path)
    w = Mock()
    w.owner.return_value = ""
    current = {"LoadState": "loaded", "ActiveState": "failed", "Result": "start-limit-hit", "NRestarts": "2"}
    with patch("gabbee.desktop_recovery.SERVICES", {"test.service": "org.test"}), \
         patch("gabbee.desktop_recovery.inspect_unit", return_value=current):
        check_desktop_services(w, r)
    w.run.assert_not_called()
    assert r.states["test.service"]["blocked"]


def test_missing_service_recovers_once(tmp_path):
    r = RecoveryReports(tmp_path)
    w = Mock()
    w.owner.side_effect = ["", ":1.2", ":1.2"]
    current = {"LoadState": "loaded", "ActiveState": "inactive", "Result": "success", "NRestarts": "0"}
    with patch("gabbee.desktop_recovery.SERVICES", {"test.service": "org.test"}), \
         patch("gabbee.desktop_recovery.inspect_unit", return_value=current):
        check_desktop_services(w, r)
    assert w.run.call_count == 2
    assert not r.states["test.service"]["blocked"]
