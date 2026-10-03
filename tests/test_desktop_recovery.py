from unittest.mock import Mock, patch
import subprocess
import json

from gabbee.desktop_recovery import (DISPLAY_UNIT, SERVICES, check_desktop_services,
                                     check_settings_service)
from gabbee.recovery_reports import RecoveryReports


def test_resident_coverage():
    assert set(SERVICES.values()) == {
        'org.qindaqt.Audio1', 'org.qindaqt.Clipboard1', 'org.qindaqt.Display1',
        'org.qindaqt.Network1', 'org.qindaqt.Bluetooth1', 'org.qindaqt.Power1',
        'org.freedesktop.impl.portal.desktop.qindaqt'}


def test_healthy_residents_never_restart(tmp_path):
    w = Mock()
    w.owner.return_value = ':1.2'
    with patch('gabbee.desktop_recovery.inspect_unit', return_value={
            'LoadState': 'loaded', 'ActiveState': 'active', 'NRestarts': '0'}):
        check_desktop_services(w, RecoveryReports(tmp_path))
    assert w.owner.call_count == len(SERVICES)
    w.run.assert_not_called()


def test_one_timeout_does_not_hide_other_services(tmp_path):
    w = Mock()
    w.owner.return_value = ':1.2'
    with patch('gabbee.desktop_recovery.inspect_unit', side_effect=[
            subprocess.TimeoutExpired('systemctl', 8),
            *[{'LoadState': 'loaded', 'NRestarts': '0'}] * (len(SERVICES) - 1)]):
        check_desktop_services(w, RecoveryReports(tmp_path))
    assert w.owner.call_count == len(SERVICES) - 1


def test_one_display_snapshot_miss_does_not_restart_the_service(tmp_path):
    w = Mock()
    w.owner.return_value = ':1.2'
    w.display_snapshot_responds.return_value = False
    current = {'LoadState': 'loaded', 'ActiveState': 'active', 'NRestarts': '0',
               'InvocationID': 'same-invocation'}
    with patch('gabbee.desktop_recovery.SERVICES', {DISPLAY_UNIT: SERVICES[DISPLAY_UNIT]}), \
         patch('gabbee.desktop_recovery.inspect_unit', return_value=current):
        check_desktop_services(w, RecoveryReports(tmp_path))
    w.run.assert_not_called()
    assert json.loads((tmp_path / 'observations.json').read_text())[DISPLAY_UNIT][
        'snapshot_probe_failures'] == 1


def test_two_display_snapshot_misses_restart_and_verify_its_method(tmp_path):
    w = Mock()
    w.owner.return_value = ':1.2'
    w.display_snapshot_responds.side_effect = [False, False, True]
    current = {'LoadState': 'loaded', 'ActiveState': 'active', 'Result': 'success',
               'NRestarts': '0', 'InvocationID': 'same-invocation'}
    with patch('gabbee.desktop_recovery.SERVICES', {DISPLAY_UNIT: SERVICES[DISPLAY_UNIT]}), \
         patch('gabbee.desktop_recovery.inspect_unit', return_value=current):
        check_desktop_services(w, RecoveryReports(tmp_path))
        check_desktop_services(w, RecoveryReports(tmp_path))
    assert w.run.call_count == 2  # reset-failed, then one bounded restart
    assert w.display_snapshot_responds.call_count == 3
    assert not RecoveryReports(tmp_path).states[DISPLAY_UNIT]['blocked']


def test_missing_settings_activates_once_and_verifies_owner(tmp_path):
    w = Mock()
    w.owner.side_effect = ['', ':1.9']
    r = RecoveryReports(tmp_path)
    check_settings_service(w, r)
    w.call.assert_called_once_with('org.freedesktop.DBus', '/org/freedesktop/DBus',
                                  'org.freedesktop.DBus', 'StartServiceByName',
                                  'su', 'org.qindaqt.Settings1', '0')
    assert not r.states['org.qindaqt.Settings1']['blocked']
    w.run.assert_not_called()


def test_healthy_settings_never_reads_or_restarts_provider(tmp_path):
    w = Mock()
    w.owner.return_value = ':1.9'
    check_settings_service(w, RecoveryReports(tmp_path))
    w.call.assert_not_called()
    w.run.assert_not_called()


def test_failed_settings_activation_blocks_recurring_attempts(tmp_path):
    w = Mock()
    w.owner.return_value = ''
    w.call.side_effect = RuntimeError('activation failed')
    r = RecoveryReports(tmp_path)
    check_settings_service(w, r)
    check_settings_service(w, RecoveryReports(tmp_path))
    w.call.assert_called_once()
    assert r.states['org.qindaqt.Settings1']['blocked']


def test_missing_start_limited_service_interrupts_healthy_minute(tmp_path):
    r = RecoveryReports(tmp_path)
    unit = next(iter(SERVICES))
    r.finish(unit, False, {})
    with patch('gabbee.recovery_reports.time.time', return_value=100):
        r.healthy(unit)
    w = Mock()
    w.owner.return_value = ''
    with patch('gabbee.desktop_recovery.SERVICES', {unit: SERVICES[unit]}), \
         patch('gabbee.desktop_recovery.inspect_unit', return_value={
             'LoadState': 'loaded', 'ActiveState': 'failed',
             'Result': 'start-limit-hit', 'NRestarts': '0'}):
        check_desktop_services(w, r)
    assert r.states[unit]['healthy_since'] == 0
    with patch('gabbee.recovery_reports.time.time', return_value=200):
        r.healthy(unit)
    assert r.states[unit]['blocked']
    w.run.assert_not_called()


def test_restart_between_polls_restarts_continuous_health_window(tmp_path):
    r = RecoveryReports(tmp_path)
    unit = next(iter(SERVICES))
    r.finish(unit, False, {})
    with patch('gabbee.recovery_reports.time.time', return_value=100):
        r.healthy(unit)
    (tmp_path / 'observations.json').write_text(json.dumps({unit: {'NRestarts': '0'}}))
    w = Mock()
    w.owner.return_value = ':1.9'
    with patch('gabbee.desktop_recovery.SERVICES', {unit: SERVICES[unit]}), \
         patch('gabbee.desktop_recovery.inspect_unit', return_value={
             'LoadState': 'loaded', 'ActiveState': 'active', 'NRestarts': '1'}), \
         patch('gabbee.recovery_reports.time.time', return_value=161):
        check_desktop_services(w, r)
    assert r.states[unit]['blocked']
    assert r.states[unit]['healthy_since'] == 161
    with patch('gabbee.recovery_reports.time.time', return_value=220):
        r.healthy(unit)
    assert r.states[unit]['blocked']
    with patch('gabbee.recovery_reports.time.time', return_value=221):
        r.healthy(unit)
    assert unit not in r.states
    w.run.assert_not_called()
