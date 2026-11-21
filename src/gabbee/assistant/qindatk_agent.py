"""Bridge to QindaTK applications' live agent interface.

QindaTK applications that opted in expose their documents and semantic
actions through ``AgentHost``; the installed ``qinda-agent`` client is the
supported way to reach them. This module only shells out to that client, so
the socket protocol stays owned by QindaTK. Grants come from each
application: a document that is not granted simply does not appear, and an
action on a Read-only document is refused by the application, not by us.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
import secrets
import shutil
import subprocess
import time
from typing import Any, Callable, Sequence

from .plan import StepResult

Runner = Callable[[Sequence[str]], subprocess.CompletedProcess]
MAX_DOCUMENTS = 6
MAX_ACTIONS = 24
MAX_SCHEMA_CHARS = 700
# Reading context must never hold a spoken command up for long.
LISTING_BUDGET_SECONDS = 3.0
_IDENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:{}-]{0,127}")


@dataclass(frozen=True, slots=True)
class AgentAction:
    action_id: str
    description: str
    schema: str  # compact JSON of the action's inputSchema, possibly elided
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class AgentDocument:
    document_id: str
    title: str
    kind: str
    access: str
    revision: str = ""
    actions: tuple[AgentAction, ...] = field(default_factory=tuple)


def _run(argv: Sequence[str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), check=False, capture_output=True, text=True, timeout=3)


class QindaTkAgent:
    def __init__(self, *, runner: Runner = _run, which: Callable[[str], str | None] = shutil.which) -> None:
        self._run = runner
        self._which = which

    def _client(self, *arguments: str) -> Any:
        binary = self._which("qinda-agent")
        if not binary:
            return None
        try:
            done = self._run([binary, *arguments])
        except (OSError, subprocess.SubprocessError):
            return None
        try:
            return json.loads(done.stdout) if done.stdout.strip() else None
        except ValueError:
            return None

    def documents(self, *, with_actions: bool = True) -> list[AgentDocument]:
        """Granted open documents, with the actions of editable ones."""

        started = time.monotonic()
        listing = self._client("documents")
        rows = listing.get("documents", []) if isinstance(listing, dict) else []
        documents = []
        for row in rows[:MAX_DOCUMENTS]:
            if not isinstance(row, dict) or not isinstance(row.get("document_id"), str):
                continue
            # Ids come from the application; they become argv, so they must
            # look like ids and can never start with "-".
            if not _IDENT.fullmatch(row["document_id"]):
                continue
            access = str(row.get("access", "")).casefold()
            actions: tuple[AgentAction, ...] = ()
            revision = ""
            if with_actions and access == "edit" and time.monotonic() - started < LISTING_BUDGET_SECONDS:
                actions, revision = self._actions(row["document_id"])
            documents.append(AgentDocument(
                document_id=row["document_id"],
                title=str(row.get("title", ""))[:96],
                kind=str(row.get("type", ""))[:48],
                access=access,
                revision=revision,
                actions=actions,
            ))
        return documents

    def _actions(self, document_id: str) -> tuple[tuple[AgentAction, ...], str]:
        listing = self._client("actions", document_id)
        if not isinstance(listing, dict):
            return (), ""
        actions = []
        for row in listing.get("actions", [])[:MAX_ACTIONS]:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not _IDENT.fullmatch(row["id"]):
                continue
            schema = json.dumps(row.get("inputSchema", {}), separators=(",", ":"), ensure_ascii=False)
            if len(schema) > MAX_SCHEMA_CHARS:
                schema = "{}"  # too large to show; the application still validates
            actions.append(AgentAction(
                action_id=row["id"][:96],
                description=str(row.get("description", ""))[:160],
                schema=schema,
                enabled=bool(row.get("enabled", True)),
            ))
        return tuple(actions), str(listing.get("revision", ""))

    def invoke(self, document_id: str, action_id: str, arguments_json: str, *,
               seen_revision: str = "") -> StepResult:
        """Invoke one action against the revision the interpreter was shown.

        ``seen_revision`` is the revision listed when the plan was made. If
        the document changed since (a different selection, an edit), the
        application refuses the stale revision instead of applying a plan
        that was written for other content.
        """

        binary = self._which("qinda-agent")
        if not binary:
            return StepResult(False, "The QindaTK agent client is not installed.")
        if not _IDENT.fullmatch(document_id) or not _IDENT.fullmatch(action_id):
            return StepResult(False, "That is not an action this application offers.")
        listing = self._client("actions", document_id)
        if not isinstance(listing, dict) or not listing.get("revision"):
            return StepResult(False, "That application is not sharing this document with agents.")
        known = {row.get("id"): row for row in listing.get("actions", []) if isinstance(row, dict)}
        action = known.get(action_id)
        if action is None:
            return StepResult(False, f"The application has no action named {action_id!r}.")
        if not action.get("enabled", True):
            return StepResult(False, str(action.get("disabled_reason") or "That action is unavailable right now.")[:200])
        try:
            # AGENT-GUARD: a fresh request id per spoken command. Reusing one
            # would make the application replay an old receipt instead of
            # acting; never retry an uncertain invoke automatically.
            done = self._run([
                binary, "invoke", document_id, action_id,
                "--args", arguments_json or "{}",
                "--if-revision", seen_revision or str(listing["revision"]),
                "--request-id", "gabbee-" + secrets.token_hex(8),
            ])
        except (OSError, subprocess.SubprocessError) as exc:
            return StepResult(False, f"The application did not answer: {exc}")
        try:
            receipt = json.loads(done.stdout or done.stderr or "{}")
        except ValueError:
            receipt = {}
        message = str(receipt.get("message") or "").strip()[:200]
        if done.returncode == 0:
            return StepResult(True, message or f"Ran {action_id}.")
        return StepResult(False, message or f"The application refused {action_id}.")
