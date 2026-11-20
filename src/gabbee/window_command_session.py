"""Coordinates one-shot native captures and semantic command dispatch."""

from __future__ import annotations

from typing import Any, Callable, Mapping

from .window_commands import ParseOutcome, parse_window_command


class WindowCommandSession:
    """Owns the voice hotkey's native capture lifecycle and refusal policy."""

    def __init__(self, on_status: Callable[[str, bool], None]) -> None:
        self.client = None
        self.applications: Mapping[str, str] = {}
        self._on_status = on_status
        self._generation = 0
        self._pending = False
        # context id -> (window id, container id) the broker bound at the
        # hotkey, so "this window" stays that window for a multi-step command.
        self._captures: dict[str, tuple[str, str]] = {}

    def set_client(self, client) -> None:
        self.client = client

    def set_application_catalog(self, applications: Mapping[str, str]) -> None:
        self.applications = {
            str(name).casefold().strip(): str(entry_id)
            for name, entry_id in applications.items()
            if str(name).strip() and str(entry_id).endswith(".desktop")
        }

    def begin(self, ready: Callable[[str, tuple[str, ...], str], None]) -> None:
        client = self.client
        if client is None:
            ready("", (), "")
            return
        self._generation += 1
        generation = self._generation
        self._pending = True
        if client.context_id:
            client.cancel(client.context_id)

        def captured(result: dict[str, Any]) -> None:
            context_id = result.get("contextId", "") if result.get("status") == "accepted" else ""
            if generation != self._generation or not self._pending:
                if context_id:
                    client.cancel(context_id)
                return
            self._pending = False
            if context_id:
                if len(self._captures) >= 8:
                    self._captures.pop(next(iter(self._captures)))
                self._captures[context_id] = (
                    str(result.get("windowId") or "")[:128],
                    str(result.get("containerId") or "")[:128],
                )
            capabilities = tuple(result.get("capabilities", ())) if context_id else ()
            message = "" if context_id else str(result.get("message") or "Window management is unavailable.")[:512]
            ready(context_id, capabilities, message)

        try:
            client.begin(captured)
        except Exception as exc:
            captured({"status": "unavailable", "message": str(exc)[:512]})

    def captured_subject(self, context_id: str) -> tuple[str, str]:
        """(window id, container id) bound by that hotkey capture, or blanks."""
        return self._captures.get(context_id, ("", ""))

    def abort_pending(self) -> bool:
        if not self._pending:
            return False
        self._pending = False
        self._generation += 1
        if self.client is not None and self.client.context_id:
            self.client.cancel()
        return True

    def cancel_current(self) -> None:
        if self.client is not None and self.client.context_id:
            self.client.cancel()

    def retire(self, context_id: str) -> None:
        if self.client is not None and context_id:
            self.client.cancel_blocking(context_id)

    def dispatch(self, text: str, job) -> ParseOutcome | None:
        outcome = parse_window_command(text, applications=self.applications)
        if not outcome.recognized:
            return None
        if outcome.request is None:
            self.retire(job.window_command_context_id)
            self._on_status(outcome.message or "That window command is not supported.", True)
            return outcome
        client = self.client
        if client is None or not job.window_command_context_id:
            self.retire(job.window_command_context_id)
            self._on_status(
                job.window_command_status or "The native window-management service is unavailable.", True
            )
            return outcome
        operation = outcome.request.operation
        if operation not in job.window_command_capabilities:
            self.retire(job.window_command_context_id)
            self._on_status(f"Window command unavailable: {operation} is not supported here.", True)
            return outcome
        result = client.execute_blocking(job.window_command_context_id, outcome.request.to_payload())
        status = result.get("status", "unavailable")
        detail = str(result.get("message") or status)
        candidates = result.get("candidates", [])
        if status == "ambiguous" and candidates:
            detail = "Choose a window or container: " + ", ".join(candidates[:8])
        self._on_status(
            f"Window command {status}: {detail}",
            status not in {"accepted", "dispatched"},
        )
        return outcome
