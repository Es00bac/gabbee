"""The assistant facade the controller talks to.

Two entry points, both called from the controller's worker thread:

- ``fast`` tries the offline grammar and, on a match, runs it at once.
- ``interpret`` asks the configured model for a plan and runs that.

Either returns an ``AssistantOutcome``; ``handled=False`` tells the
controller to fall back to its older deterministic command path, which is
what happens when the assistant is off, signed out, offline or too slow.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import os
import re
import threading
import time
from typing import Any, Callable

from .aliases import WindowAliases
from .anthropic_messages import DEFAULT_MODEL as ANTHROPIC_MODEL, AnthropicInterpreter
from .app_menu import AppMenu
from .apps import AppCatalog
from .codex_app_server import DEFAULT_EFFORT, DEFAULT_MODEL as CODEX_MODEL, CodexAppServerInterpreter
from .executor import Backends, InteractionPort, PlanExecutor
from .fast_grammar import fast_plan
from .feedback import Notifier
from .files import FileActions
from .interpreters import Interpreter, InterpreterError
from .guards import missing_evidence, unspoken_close_target
from .plan import Plan, PlanError, StepResult, parse_plan, plan_schema
from .prompt import INSTRUCTIONS, request_text
from .qindatk_agent import QindaTkAgent
from .snapshot import DesktopSnapshot
from .system_controls import SystemControls
from .window_gateway import Capture, WindowGateway

DEFAULT_TIMEOUT = 14.0
_LAUNCH_WORDS = re.compile(r"\b(?:open|launch|start|run|load|fire up|bring up|new)\b", re.IGNORECASE)
StatusCallback = Callable[[str, bool], None]


@dataclass(frozen=True, slots=True)
class AssistantOutcome:
    handled: bool
    ok: bool = True
    message: str = ""


class MacroInteraction:
    """``InteractionPort`` over the controller's existing action runner."""

    def __init__(self, run_action: Callable[[Any], Any]) -> None:
        self._run_action = run_action

    def _run(self, action: Any, done: str) -> StepResult:
        try:
            result = self._run_action(action)
        except Exception as exc:
            return StepResult(False, str(exc)[:200] or "The action could not run.")
        ok = bool(getattr(result, "ok", False))
        return StepResult(ok, done if ok else (getattr(result, "detail", "") or "The action failed.")[:200])

    def press_keys(self, chord: str) -> StepResult:
        from ..models import PressKeysAction

        return self._run(PressKeysAction(chord), f"Pressed {chord}.")

    def type_text(self, text: str) -> StepResult:
        from ..models import TypeTextAction

        return self._run(TypeTextAction(text), "Typed it.")

    def click(self, label: str) -> StepResult:
        from ..models import ClickAction

        return self._run(ClickAction(label), f"Clicked {label}.")


class VoiceAssistant:
    def __init__(
        self,
        *,
        enabled: bool,
        interpreter: Interpreter | None,
        backends: Backends,
        on_status: StatusCallback,
        timeout: float = DEFAULT_TIMEOUT,
        executor: PlanExecutor | None = None,
        notify: Callable[[str, bool], None] | None = None,
    ) -> None:
        self.enabled = enabled
        self.interpreter = interpreter
        self.backends = backends
        self.timeout = timeout
        self._on_status = on_status
        self._notify = notify
        self._executor = executor or PlanExecutor(backends)
        self._recent: deque[str] = deque(maxlen=3)
        self._lock = threading.Lock()

    # -- lifecycle -------------------------------------------------------------

    def prewarm(self) -> None:
        """Called when the command key goes down, while the user is speaking."""

        if self.enabled and self.interpreter is not None:
            try:
                self.interpreter.prewarm()
            except Exception:
                pass

    def close(self) -> None:
        if self.interpreter is not None:
            try:
                self.interpreter.close()
            except Exception:
                pass

    def describe(self) -> str:
        if not self.enabled:
            return "off"
        if self.interpreter is None:
            return "offline phrases only"
        usable, reason = self.interpreter.available()
        return self.interpreter.label if usable else f"{self.interpreter.label}: {reason}"

    # -- entry points ----------------------------------------------------------

    def fast(self, transcript: str, capture: Capture) -> AssistantOutcome | None:
        """Run an offline-grammar match, or return ``None`` when there is none."""

        if not self.enabled:
            return None
        plan = fast_plan(transcript, aliases=self.backends.aliases.names())
        if plan is None:
            return None
        needs_scene = not capture.window_id or any(
            step.family in {"window", "alias"} and step.target not in {"", "current"} for step in plan.steps
        )
        try:
            snapshot = self._snapshot(transcript, capture, full=False, with_scene=needs_scene)
        except Exception as exc:
            self.backends.windows.retire(capture.context_id)
            return self._finish(AssistantOutcome(
                True, False, f"The desktop could not be read ({type(exc).__name__})."), transcript)
        return self._execute(plan, snapshot, transcript, announce=False)

    def interpret(self, transcript: str, capture: Capture) -> AssistantOutcome:
        """Ask the model. ``handled=False`` means "use the legacy path"."""

        if not self.enabled or self.interpreter is None:
            return AssistantOutcome(False)
        usable, reason = self.interpreter.available()
        if not usable:
            return AssistantOutcome(False, False, reason)
        self._on_status("Working out the command…", False)
        try:
            snapshot = self._snapshot(transcript, capture, full=True, with_scene=True)
            raw = self.interpreter.interpret(
                INSTRUCTIONS, request_text(snapshot.to_prompt(), transcript), plan_schema(), self.timeout)
            plan = parse_plan(raw, source=self.interpreter.name)
        except InterpreterError as exc:
            return AssistantOutcome(False, False, str(exc))
        except PlanError as exc:
            self.backends.windows.retire(capture.context_id)
            return self._finish(AssistantOutcome(True, False, f"I did not understand that safely: {exc}"),
                                transcript)
        except Exception as exc:
            # AGENT-GUARD: nothing a reply or a helper can do may escape with
            # the hotkey capture still live or the command half-handled.
            self.backends.windows.retire(capture.context_id)
            return self._finish(AssistantOutcome(
                True, False, f"The command could not be worked out ({type(exc).__name__})."), transcript)
        if plan.empty:
            self.backends.windows.retire(capture.context_id)
            return self._finish(
                AssistantOutcome(True, False, plan.say or "I did not catch a command."), transcript)
        return self._execute(plan, snapshot, transcript)

    # -- internals ---------------------------------------------------------------

    def _execute(self, plan: Plan, snapshot: DesktopSnapshot, transcript: str,
                 *, announce: bool = True) -> AssistantOutcome:
        refused = missing_evidence(plan, transcript)
        stray = "" if refused else unspoken_close_target(plan, snapshot, transcript)
        if refused or stray:
            self.backends.windows.retire(snapshot.capture.context_id)
            message = (f"I will not {refused.replace('_', ' ')} unless you say so in those words." if refused
                       else f"I will not close {stray[:60]!r}: you did not name it.")
            return self._finish(AssistantOutcome(True, False, message), transcript)
        try:
            with self._lock:
                report = self._executor.run(plan, snapshot, lambda text: self._on_status(text, False))
        except Exception as exc:
            self.backends.windows.retire(snapshot.capture.context_id)
            return self._finish(AssistantOutcome(
                True, False, f"The command stopped unexpectedly ({type(exc).__name__})."), transcript)
        return self._finish(AssistantOutcome(True, report.ok, report.summary), transcript, announce=announce)

    def _finish(self, outcome: AssistantOutcome, transcript: str, *, announce: bool = True) -> AssistantOutcome:
        self._recent.append(transcript.strip()[:160])
        if outcome.message:
            self._on_status(outcome.message, not outcome.ok)
            # Offline phrases succeed silently: the effect is its own feedback.
            # A model's reading of the command, and every failure, is shown.
            if self._notify is not None and (announce or not outcome.ok):
                try:
                    self._notify(outcome.message, not outcome.ok)
                except Exception:
                    pass
        return outcome

    def _snapshot(self, transcript: str, capture: Capture, *, full: bool, with_scene: bool) -> DesktopSnapshot:
        backends = self.backends
        scene = backends.windows.scene() if with_scene else None
        aliases = backends.aliases
        if scene is not None and scene.addressable:
            aliases.prune(window.id for window in scene.windows)
        alias_map = {name: aliases.window_for(name) for name in aliases.names()}
        if not full:
            return DesktopSnapshot(scene=scene, capture=capture, aliases=alias_map)
        # A short list keeps the model fast: applications the words could
        # mean, plus the running ones. Only a launch-like request that matched
        # nothing (a misheard name) is shown the whole catalog.
        running = [window.app_id for window in scene.windows] if scene is not None else []
        catalog = self._guarded(lambda: list(backends.apps.candidates(transcript, extra_ids=running)), [])
        named = [entry for entry in catalog if entry.desktop_id.removesuffix(".desktop") not in running]
        if not named and _LAUNCH_WORDS.search(transcript):
            catalog = self._guarded(lambda: list(backends.apps.entries()), [])
        snapshot = DesktopSnapshot(
            scene=scene, capture=capture, aliases=alias_map, apps=tuple(catalog),
            folders=self._guarded(backends.files.known_folders, {}),
            system=self._guarded(backends.system.status, {}),
            documents=tuple(self._guarded(backends.agent.documents, [])),
            recent=tuple(self._recent),
        )
        current = snapshot.current_window()
        if current is not None and current.menu_service:
            snapshot.menu = tuple(self._guarded(
                lambda: backends.menu.items(current.menu_service, current.menu_path), []))
        return snapshot

    @staticmethod
    def _guarded(read: Callable[[], Any], fallback: Any) -> Any:
        """Context is best effort; a broken helper must not fail the command."""

        try:
            return read()
        except Exception:
            return fallback


def _anthropic_key(config: Any) -> Callable[[], str | None]:
    cache: dict[str, Any] = {"at": -1e9, "value": None}

    def lookup() -> str | None:
        explicit = os.environ.get("ANTHROPIC_API_KEY") or config.env("ANTHROPIC_API_KEY")
        if explicit:
            return explicit.strip()
        if time.monotonic() - cache["at"] > 60:
            try:
                from ..secret_store import load_provider_key

                cache["value"] = load_provider_key("anthropic")
            except Exception:
                cache["value"] = None
            cache["at"] = time.monotonic()
        return cache["value"]

    return lookup


def build_interpreter(config: Any) -> Interpreter | None:
    provider = str(getattr(config, "assistant_provider", "codex")).casefold()
    if provider == "codex":
        return CodexAppServerInterpreter(
            model=getattr(config, "assistant_codex_model", CODEX_MODEL),
            effort=getattr(config, "assistant_codex_effort", DEFAULT_EFFORT),
            workdir=config.paths.runtime_dir / "assistant-codex",
        )
    if provider in {"anthropic", "claude"}:
        return AnthropicInterpreter(
            api_key=_anthropic_key(config),
            model=getattr(config, "assistant_anthropic_model", ANTHROPIC_MODEL),
        )
    return None


def build_assistant(
    config: Any,
    *,
    window_client: Callable[[], Any],
    legacy_windows: Callable[[], list[Any]] | None,
    interaction: InteractionPort | None,
    on_status: StatusCallback,
) -> VoiceAssistant:
    """Compose the production assistant from Gabbee's configuration."""

    backends = Backends(
        windows=WindowGateway(window_client, legacy_windows=legacy_windows),
        aliases=WindowAliases(config.paths.state_dir / "window-names.json"),
        apps=AppCatalog(),
        files=FileActions(),
        system=SystemControls(),
        agent=QindaTkAgent(),
        menu=AppMenu(),
        interaction=interaction,
    )
    notifier = Notifier(mode=str(getattr(config, "assistant_notify", "all")).casefold())
    return VoiceAssistant(
        enabled=bool(getattr(config, "assistant_enabled", False)),
        interpreter=build_interpreter(config),
        backends=backends,
        on_status=on_status,
        timeout=float(getattr(config, "assistant_timeout", DEFAULT_TIMEOUT)),
        notify=lambda message, failed: notifier.show(message, failed=failed),
    )
