"""The interpreter boundary: one transcript and one snapshot in, JSON out.

An interpreter is a model reached through its vendor's supported client. It
returns raw JSON text; ``plan.parse_plan`` decides whether that text is a plan.
Implementations must be safe to call from a worker thread, must bound their
own time, and must never raise anything but ``InterpreterError``.
"""

from __future__ import annotations

from typing import Any, Protocol


class InterpreterError(RuntimeError):
    """The interpreter could not produce a reply (offline, signed out, slow)."""


class Interpreter(Protocol):
    name: str
    label: str

    def available(self) -> tuple[bool, str]:
        """(usable now, reason when not). Must be cheap and offline."""

    def prewarm(self) -> None:
        """Start any slow setup in the background; returns immediately."""

    def interpret(self, instructions: str, request: str, schema: dict[str, Any], timeout: float) -> str:
        """Blocking. JSON text constrained by ``schema``."""

    def close(self) -> None:
        ...
