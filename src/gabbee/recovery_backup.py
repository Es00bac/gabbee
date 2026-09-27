"""Private, activity-aware GitHub backup; installed only on qinda."""
from __future__ import annotations

import fcntl
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
import urllib.request

try:
    from .backup_activity import counters, foreground_activity, quiet_window, rates
    from .backup_sources import backup_sources, discover_sources, scope_key, save_receipt
except ImportError:
    from backup_activity import counters, foreground_activity, quiet_window, rates
    from backup_sources import backup_sources, discover_sources, scope_key, save_receipt

REPOSITORY = "Es00bac/QindaRecoveryBackup"
URL = "https://github.com/" + REPOSITORY + ".git"
ROOT = Path.home() / ".local/state/qindaqt-recovery"
CHECKOUT = Path.home() / "work_SPaC3/QindaRecoveryBackup"
HUB = Path.home() / "git/QindaRecoveryBackup.git"
HELPER = Path.home() / ".local/lib/gabbee/git-credential-qinda-backup"


class Deferred(Exception):
    pass


def git(*args, cwd=None, network=False):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    for key in list(env):
        if key.startswith("GIT_TRACE"):
            env.pop(key)
    command = ["git", "-c", "credential.helper=", "-c", "credential.helper=" + str(HELPER),
               "-c", "credential.useHttpPath=true", "-c", "pack.threads=1", *map(str, args)]
    process = subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, start_new_session=True)
    before = counters()
    started = time.monotonic()
    while True:
        try:
            stdout, stderr = process.communicate(timeout=2)
            break
        except subprocess.TimeoutExpired:
            reason = foreground_activity()
            current = counters()
            busy, rx, _ = rates(before, current)
            # Upload is ours; incoming streaming traffic is not. Don't count
            # the backup's own outbound traffic as user network activity.
            if reason or busy > .5 or (network and rx > 512 * 1024) or time.monotonic() - started > 300:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.communicate()
                raise Deferred(reason or "activity increased or transfer timeout")
            before = current
    if process.returncode:
        raise RuntimeError("Git operation failed; remote error output withheld")
    return stdout.decode().strip()


def verify_private():
    token = subprocess.check_output(["secret-tool", "lookup", "service", "gh:github.com",
                                     "username", "Es00bac"], text=True, timeout=5).strip()
    req = urllib.request.Request("https://api.github.com/repos/" + REPOSITORY,
          headers={"Authorization": "Bearer " + token, "User-Agent": "qinda-recovery-backup"})
    with urllib.request.urlopen(req, timeout=10) as reply:
        if not json.load(reply).get("private"):
            raise RuntimeError("Backup repository must remain private")


def prepare(sources=None):
    if not HUB.exists():
        git("init", "--bare", "--initial-branch=main", HUB)
    if not CHECKOUT.exists():
        git("clone", HUB, CHECKOUT)
    # This dedicated checkout contains generated backup data only.
    (CHECKOUT / "reports").mkdir(exist_ok=True)
    (CHECKOUT / "README.md").write_text(
        "# Private Qinda recovery backup\n\nMaster: qinda. Reports are metadata-only.\n"
        "All canonical Qinda project hubs are backed up, including legacy-named components.\n"
        "Immutable tags qinda-snapshots/<repository>/<object-id> retain committed branch/tag history.\n"
        "source-manifests/ maps original refs to their backed-up object IDs.\n"
        "Earlier Gabbee backup branches sources/gabbee/* are retained.\n"
        "Timer targets 12 hours, defers while busy, and retries every 15 minutes.\n"
        "Uncommitted source working trees, credentials, recordings, and clipboard contents are excluded.\n")
    for path in (ROOT / "reports").glob("*.json"):
        data = json.loads(path.read_text())
        if set(data) != {"id", "timestamp", "host", "component", "outcome", "evidence", "policy"}:
            raise RuntimeError("Unknown incident schema; refusing upload")
        shutil.copyfile(path, CHECKOUT / "reports" / path.name)
    manifests = CHECKOUT / "source-manifests"
    manifests.mkdir(exist_ok=True)
    for receipt in (ROOT / "source-receipts").glob("*.json"):
        shutil.copyfile(receipt, manifests / receipt.name)
    (CHECKOUT / "scope.json").write_text(json.dumps(scope_key(sources or discover_sources()), indent=2) + "\n")
    git("add", "README.md", "reports", "source-manifests", "scope.json", cwd=CHECKOUT)
    if git("diff", "--cached", "--name-only", cwd=CHECKOUT):
        git("-c", "user.name=Qinda Recovery", "-c", "user.email=recovery@qinda.local",
            "commit", "-m", "Archive desktop recovery incidents", cwd=CHECKOUT)
    git("push", "origin", "main", cwd=CHECKOUT)


def main():
    ROOT.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (ROOT / "backup.lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
        stamp = ROOT / "github-last-success"
        sources = discover_sources()
        if not sources:
            print("Backup incomplete: no canonical Qinda repositories found.", flush=True)
            return 1
        scope_path = ROOT / "github-last-scope.json"
        try:
            previous_scope = json.loads(scope_path.read_text())
        except (OSError, ValueError):
            previous_scope = {}
        if previous_scope == scope_key(sources) and stamp.exists() and time.time() - stamp.stat().st_mtime < 12 * 3600:
            return 0
        try:
            reason = quiet_window()
            if reason:
                raise Deferred(reason)
            verify_private()
            failures = backup_sources(git, sources, ROOT, URL, quiet_window, Deferred)
            prepare(sources)
            git("push", URL, "main", cwd=CHECKOUT, network=True)
            if failures:
                raise RuntimeError("Some source repositories remain incomplete")
            save_receipt(scope_path, scope_key(sources))
            stamp.touch(mode=0o600)
            print("Private GitHub backup completed.", flush=True)
        except Deferred as exc:
            print("Backup deferred: " + str(exc) + ". Retry in 15 minutes.", flush=True)
        except Exception as exc:
            print("Backup incomplete: " + type(exc).__name__ + ". Local data retained; retry in 15 minutes.", flush=True)
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
