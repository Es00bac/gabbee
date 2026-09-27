import json
from pathlib import Path
from unittest.mock import patch
from gabbee.backup_activity import quiet_window, foreground_activity
from gabbee.recovery_backup import main
from gabbee.backup_sources import scope_key


def test_network_or_cpu_load_defers_upload():
    for values, reason in [((5, 100, 90, 1024 * 1024, 0), "network busy"),
                           ((5, 100, 20, 0, 0), "CPU busy")]:
        with patch("gabbee.backup_activity.counters", side_effect=[(0, 0, 0, 0, 0), values]), \
             patch("gabbee.backup_activity.foreground_activity", return_value=""), \
             patch("gabbee.backup_activity.time.sleep"):
            assert quiet_window(5) == reason


def test_playback_defers_before_any_backup_work(tmp_path):
    with patch("gabbee.recovery_backup.ROOT", tmp_path), \
         patch("gabbee.recovery_backup.quiet_window", return_value="media playback active"), \
         patch("gabbee.recovery_backup.prepare") as prepare:
        assert main() == 0
        prepare.assert_not_called()
        assert not (tmp_path / "github-last-success").exists()


def test_recent_backup_avoids_all_network_calls(tmp_path):
    (tmp_path / "github-last-success").touch()
    sources = [Path("/tmp/QindaTK.git")]
    (tmp_path / "github-last-scope.json").write_text(json.dumps(scope_key(sources)))
    with patch("gabbee.recovery_backup.ROOT", tmp_path), \
         patch("gabbee.recovery_backup.discover_sources", return_value=sources), \
         patch("gabbee.recovery_backup.quiet_window") as quiet:
        assert main() == 0
        quiet.assert_not_called()


def test_failed_upload_never_advances_success_stamp(tmp_path):
    with patch("gabbee.recovery_backup.ROOT", tmp_path), \
         patch("gabbee.recovery_backup.discover_sources", return_value=[Path("/tmp/QindaTK.git")]), \
         patch("gabbee.recovery_backup.quiet_window", return_value=""), \
         patch("gabbee.recovery_backup.prepare"), \
         patch("gabbee.recovery_backup.verify_private"), \
         patch("gabbee.recovery_backup.git", side_effect=RuntimeError("offline")):
        assert main() == 1
        assert not (tmp_path / "github-last-success").exists()


def test_new_repository_bypasses_recent_success_interval(tmp_path):
    (tmp_path / "github-last-success").touch()
    (tmp_path / "github-last-scope.json").write_text(json.dumps(scope_key([Path("/tmp/QindaTK.git")])))
    with patch("gabbee.recovery_backup.ROOT", tmp_path), \
         patch("gabbee.recovery_backup.discover_sources", return_value=[Path("/tmp/QindaTK.git"), Path("/tmp/QindaNew.git")]), \
         patch("gabbee.recovery_backup.quiet_window", return_value="network busy") as quiet:
        assert main() == 0
        quiet.assert_called_once()


def test_mpris_playback_is_detected(tmp_path):
    def output(*args):
        return 's "Playing"' if "get-property" in args else "org.mpris.MediaPlayer2.firefox 123"
    with patch("gabbee.backup_activity.Path", return_value=tmp_path), \
         patch("gabbee.backup_activity.output", side_effect=output):
        assert foreground_activity() == "media playback active"
