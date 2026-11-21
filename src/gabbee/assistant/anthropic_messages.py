"""Interpreter backed by the Claude API (Anthropic Messages).

Uses the official ``anthropic`` SDK, imported lazily so Gabbee runs without it
installed. The key comes from ``ANTHROPIC_API_KEY`` or from Gabbee's Secret
Service item; it is never written to a file by this module. The reply is
constrained to the plan schema with structured outputs, and the instructions
are marked cacheable because they are identical for every command.
"""

from __future__ import annotations

from typing import Any, Callable

from .interpreters import InterpreterError

DEFAULT_MODEL = "claude-haiku-5-5"
DEFAULT_EFFORT = "low"
# Thinking counts toward max_tokens; leave room for it ahead of a short plan.
MAX_TOKENS = 4096


class AnthropicInterpreter:
    name = "anthropic"
    label = "Claude API"

    def __init__(
        self,
        *,
        api_key: Callable[[], str | None],
        model: str = DEFAULT_MODEL,
        effort: str = DEFAULT_EFFORT,
        client_factory: Callable[..., Any] | None = None,
    ) -> None:
        self._api_key = api_key
        self.model = model.strip() or DEFAULT_MODEL
        self.effort = effort.strip() or DEFAULT_EFFORT
        self._client_factory = client_factory
        self._client: Any = None

    def _sdk(self) -> Any:
        try:
            import anthropic
        except ImportError as exc:
            raise InterpreterError("The Anthropic SDK (dev-python/anthropic) is not installed.") from exc
        return anthropic

    def available(self) -> tuple[bool, str]:
        if self._client_factory is None:
            try:
                self._sdk()
            except InterpreterError as exc:
                return False, str(exc)
        if not self._api_key():
            return False, "No Anthropic API key is configured."
        return True, ""

    def prewarm(self) -> None:
        return

    def close(self) -> None:
        self._client = None

    def _connect(self, timeout: float) -> Any:
        key = self._api_key()
        if not key:
            raise InterpreterError("No Anthropic API key is configured.")
        if self._client is None:
            factory = self._client_factory or self._sdk().Anthropic
            # No SDK retries: they would silently double the deadline, and a
            # spoken command is worthless after ~10 s.
            self._client = factory(api_key=key, max_retries=0)
        return self._client.with_options(timeout=timeout)

    def interpret(self, instructions: str, request: str, schema: dict[str, Any], timeout: float) -> str:
        client = self._connect(timeout)
        arguments: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": [{"type": "text", "text": instructions, "cache_control": {"type": "ephemeral"}}],
            "messages": [{"role": "user", "content": request}],
        }
        output_config = {"effort": self.effort, "format": {"type": "json_schema", "schema": schema}}
        try:
            try:
                response = client.messages.create(**arguments, output_config=output_config)
            except TypeError:
                # AGENT-NOTE: an SDK release that predates the output_config
                # keyword (the distribution may package one) still sends it
                # through the SDK's documented extra_body passthrough.
                response = client.messages.create(**arguments, extra_body={"output_config": output_config})
        except Exception as exc:
            raise InterpreterError(self._describe(exc)) from exc
        stop_reason = getattr(response, "stop_reason", None)
        if stop_reason == "refusal":
            raise InterpreterError("Claude declined to interpret that command.")
        if stop_reason == "max_tokens":
            raise InterpreterError("Claude ran out of room before finishing the plan.")
        for block in getattr(response, "content", None) or []:
            if getattr(block, "type", "") == "text" and getattr(block, "text", ""):
                return block.text
        raise InterpreterError("Claude returned no answer.")

    def _describe(self, exc: Exception) -> str:
        if self._client_factory is not None:
            return f"Claude could not answer: {type(exc).__name__}."
        anthropic = self._sdk()
        if isinstance(exc, anthropic.AuthenticationError):
            self._client = None
            return "The Anthropic API key was rejected."
        if isinstance(exc, anthropic.PermissionDeniedError):
            return "The Anthropic API key may not use this model."
        if isinstance(exc, anthropic.NotFoundError):
            return f"The Claude model {self.model!r} was not found."
        if isinstance(exc, anthropic.RateLimitError):
            return "The Claude API is rate limiting this key."
        if isinstance(exc, anthropic.APITimeoutError):
            return "Claude took too long to answer."
        if isinstance(exc, anthropic.APIConnectionError):
            return "The Claude API is unreachable."
        if isinstance(exc, anthropic.BadRequestError):
            return f"The Claude API rejected the request: {str(getattr(exc, 'message', exc))[:160]}"
        if isinstance(exc, anthropic.APIStatusError):
            return f"The Claude API failed ({getattr(exc, 'status_code', '?')})."
        return f"Claude could not answer: {type(exc).__name__}."
