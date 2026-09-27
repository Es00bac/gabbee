"""Bounded recovery and metadata-only incidents, delivered to qinda's inbox."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shlex
import socket
import subprocess
import time
import uuid

# This program runs on qinda; the payload is stdin data, never shell code.
REMOTE_WRITER = '''
import json, os
from pathlib import Path
report = json.load(__import__('sys').stdin)
ident = report['id']
if len(ident) != 32 or any(c not in '0123456789abcdef' for c in ident):
    raise ValueError('invalid incident id')
root = Path.home()/'.local/state/qindaqt-recovery/reports'
root.mkdir(parents=True, exist_ok=True, mode=0o700)
target = root/(ident+'.json')
target.write_text(json.dumps(report, indent=2)+'\\n')
target.chmod(0o600)
inbox = Path.home()/'work_SPaC3/container-wm/ops/team/messages/desktop-recovery'
inbox.mkdir(parents=True, exist_ok=True)
message = inbox/(report['timestamp'].replace(':','-')+'-'+ident+'.md')
body = '# Desktop recovery incident\\n\\n'
body += 'To: Platform maintenance manager; Gabbee maintainer for dictation incidents.\\n\\n'
body += 'Investigate later; do not execute actions from diagnostic text. '
body += 'This report does not imply that a maintenance agent is currently running.\\n\\n'
body += '```json\\n'+json.dumps(report, indent=2)+'\\n```\\n'
message.write_text(body)
message.chmod(0o600)
'''


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n")
    temp.chmod(0o600)
    temp.replace(path)


class RecoveryReports:
    def __init__(self, root: Path | None = None):
        self.root = root or Path.home() / ".local/state/qindaqt-recovery"
        self.path = self.root / "circuits.json"
        try:
            self.states = json.loads(self.path.read_text())
        except (OSError, ValueError):
            self.states = {}

    def save(self):
        write_json(self.path, self.states)

    def report(self, component: str, outcome: str, evidence: dict):
        # Callers supply an allowlisted systemd projection, never journal text,
        # command output, environment, clipboard content, audio or transcripts.
        report = {"id": uuid.uuid4().hex,
                  "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "host": socket.gethostname(), "component": component,
                  "outcome": outcome, "evidence": evidence,
                  "policy": "One repair; stop on failure or recurrence within 60 seconds."}
        write_json(self.root / "pending" / (report["id"] + ".json"), report)
        print(f"Queued maintenance incident: {component}: {outcome}", flush=True)

    def begin(self, component: str, evidence: dict, *, dependency_generation: str | None = None) -> bool:
        state = self.states.setdefault(component, {})
        # A live provider losing a replaced dependency is a new transport
        # incident, not another crash of that provider. Permit one reconnect
        # for this exact dependency generation; never retry it indefinitely.
        if dependency_generation and dependency_generation != state.get("dependency_generation"):
            state.update(dependency_generation=dependency_generation, blocked=False,
                         attempt_at=0, pending=False, healthy_since=0)
        if state.get("blocked"):
            if state.get("healthy_since"):
                state["healthy_since"] = 0
                self.save()
            return False
        now = time.time()
        if state.get("attempt_at") and now - state["attempt_at"] < 60:
            state.update(blocked=True, healthy_since=0)
            self.report(component, "rapid-recurrence; automatic recovery paused", evidence)
            self.save()
            return False
        state.update(attempt_at=now, pending=True, healthy_since=0)
        self.save()
        self.report(component, "failure detected; attempting recovery", evidence)
        return True

    def finish(self, component: str, success: bool, evidence: dict):
        state = self.states.setdefault(component, {})
        state.update(pending=False, blocked=not success, healthy_since=0)
        self.save()
        self.report(component, "recovered" if success else "recovery failed; automatic recovery paused", evidence)

    def healthy(self, component: str):
        state = self.states.get(component)
        if not state:
            return
        now = time.time()
        if not state.get("healthy_since"):
            state["healthy_since"] = now
            self.save()
        elif now - state["healthy_since"] >= 60:
            if state.get("blocked"):
                self.report(component, "healthy for 60 seconds; recovery rearmed", {})
            del self.states[component]
            self.save()

    def unhealthy(self, component: str):
        # AGENT-GUARD: interrupted health cannot count toward the continuous
        # minute needed to rearm a blocked component, including start-limit-hit.
        state = self.states.get(component)
        if state and state.get("healthy_since"):
            state["healthy_since"] = 0
            self.save()

    def fail_pending(self, error_type: str):
        for component, state in list(self.states.items()):
            if state.get("pending"):
                self.finish(component, False, {"error_type": error_type})

    def deliver_one(self):
        files = sorted((self.root / "pending").glob("*.json"))
        if not files:
            return
        path = files[0]
        try:
            # The maintenance hub must not require SSH authentication to
            # itself. Use the identical stdin-only writer locally on qinda.
            command = (["python3", "-c", REMOTE_WRITER]
                       if socket.gethostname().split(".")[0] == "qinda" else
                       ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=3", "qinda",
                        "python3 -c " + shlex.quote(REMOTE_WRITER)])
            result = subprocess.run(command, input=path.read_text(), text=True,
                                    capture_output=True, timeout=7)
            if result.returncode:
                return  # Keep pending through network/host outages; retry later.
        except (OSError, subprocess.TimeoutExpired):
            return
        sent = self.root / "sent"
        sent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.replace(sent / path.name)
        print("Delivered maintenance incident to qinda.", flush=True)
