"""Discover canonical Qinda hubs and retain immutable Git object snapshots."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

# These Qinda components predate the Qinda* repository naming convention.
ALIASES = frozenset({"container-wm", "gabbee", "qinda-patrol", "screensaver-suite", "circuit-reef"})
SCOPE_VERSION = 2


def discover_sources(root: Path | None = None) -> list[Path]:
    root = root or Path.home() / "git"
    return sorted(p for p in root.glob("*.git")
                  if p.is_dir() and p.stem != "QindaRecoveryBackup"
                  and (p.stem.casefold().startswith("qinda") or p.stem in ALIASES))


def scope_key(sources: list[Path]) -> dict:
    return {"version": SCOPE_VERSION, "repositories": [p.stem for p in sources]}


def read_refs(git, source: Path) -> dict[str, str]:
    output = git("--git-dir=" + str(source), "for-each-ref",
                 "--format=%(refname) %(objectname)", "refs/heads", "refs/tags")
    return dict(line.split(" ", 1) for line in output.splitlines())


def fingerprint(refs: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(refs, sort_keys=True).encode()).hexdigest()


def save_receipt(path: Path, value: dict):
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2) + "\n")
    temp.chmod(0o600)
    temp.replace(path)


def backup_sources(git, sources: list[Path], root: Path, url: str,
                   activity_check, deferred_exception) -> list[str]:
    """Return failed repository names; activity deferral stops immediately.

    Object-ID tags never rewrite/delete a previous backup. Manifest mappings
    preserve original branch names and annotated tag objects, even after a
    source branch is rebased, renamed or deleted. Receipts are written only
    after the remote accepts an atomic push, so interrupted uploads retry safely.
    """
    failures = []
    for source in sources:
        path = root / "source-receipts" / (source.stem + ".json")
        try:
            refs = read_refs(git, source)
            digest = fingerprint(refs)
            try:
                previous = json.loads(path.read_text())
            except (OSError, ValueError):
                previous = {}
            if previous.get("fingerprint") == digest:
                continue
            if refs:
                reason = activity_check(seconds=5)
                if reason:
                    raise deferred_exception(reason)
                destinations = [f"{oid}:refs/tags/qinda-snapshots/{source.stem}/{oid}"
                                for oid in sorted(set(refs.values()))]
                git("--git-dir=" + str(source), "push", "--atomic", url,
                    *destinations, network=True)
            save_receipt(path, {"repository": source.stem, "fingerprint": digest,
                                "refs": refs, "destination": url})
            print(f"Source backup verified: {source.stem} ({len(refs)} refs).", flush=True)
        except deferred_exception:
            raise
        except (RuntimeError, OSError, ValueError):
            failures.append(source.stem)
            print(f"Source backup incomplete: {source.stem}; other repositories continue.", flush=True)
    return failures
