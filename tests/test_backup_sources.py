import json
from pathlib import Path
import subprocess

from gabbee.backup_sources import backup_sources, discover_sources
from gabbee.recovery_backup import Deferred


def test_discovers_future_qinda_hubs_and_legacy_names_without_backing_up_itself(tmp_path):
    names = ["QindaTK", "QindaFuture", "container-wm", "gabbee", "qinda-patrol",
             "screensaver-suite", "circuit-reef", "QindaRecoveryBackup", "unrelated"]
    for name in names:
        (tmp_path / (name + ".git")).mkdir()
    assert {p.stem for p in discover_sources(tmp_path)} == set(names) - {"QindaRecoveryBackup", "unrelated"}


def test_rewritten_branch_and_deleted_tag_remain_restorable(tmp_path):
    def git(*args, network=False, input=None):
        return subprocess.run(["git", *map(str, args)], input=input, text=True,
                              capture_output=True, check=True).stdout.strip()
    source, target = tmp_path / "QindaTest.git", tmp_path / "backup.git"
    for path in (source, target):
        git("init", "--bare", path)
    prefix = "--git-dir=" + str(source)
    git(prefix, "config", "user.name", "Backup Test")
    git(prefix, "config", "user.email", "test@example.invalid")
    tree = git(prefix, "mktree", input="")
    first = git(prefix, "commit-tree", tree, input="original\n")
    git(prefix, "update-ref", "refs/heads/main", first)
    git(prefix, "tag", "-a", "v1", first, "-m", "annotated tag")
    original_tag = git(prefix, "rev-parse", "refs/tags/v1")
    root = tmp_path / "state"
    assert backup_sources(git, [source], root, str(target), lambda **_: "", Deferred) == []
    replacement = git(prefix, "commit-tree", tree, input="rewritten root\n")
    git(prefix, "update-ref", "refs/heads/main", replacement)
    git(prefix, "update-ref", "-d", "refs/tags/v1")
    assert backup_sources(git, [source], root, str(target), lambda **_: "", Deferred) == []
    for oid in (first, original_tag, replacement):
        assert git("--git-dir=" + str(target), "rev-parse", f"refs/tags/qinda-snapshots/QindaTest/{oid}") == oid
    receipt = json.loads((root / "source-receipts/QindaTest.json").read_text())
    assert receipt["refs"] == {"refs/heads/main": replacement}


def test_failure_does_not_block_other_repositories_or_write_false_receipt(tmp_path):
    calls = []
    def git(*args, **kwargs):
        calls.append(args)
        if "for-each-ref" in args:
            return "refs/heads/main " + "a" * 40
        if "QindaBad" in args[0]:
            raise RuntimeError("failure")
        return ""
    sources = [Path("/tmp/QindaBad.git"), Path("/tmp/QindaGood.git")]
    assert backup_sources(git, sources, tmp_path, "private-remote", lambda **_: "", Deferred) == ["QindaBad"]
    assert not (tmp_path / "source-receipts/QindaBad.json").exists()
    assert (tmp_path / "source-receipts/QindaGood.json").exists()
    calls.clear()
    backup_sources(git, sources[1:], tmp_path, "private-remote", lambda **_: "", Deferred)
    assert not any("push" in args for args in calls)
