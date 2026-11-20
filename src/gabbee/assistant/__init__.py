"""Spoken-command assistant: transcript -> typed plan -> bounded desktop actions.

Module map (each file has one job; see docs/voice-assistant.md):

- ``plan``        closed step catalog, wire schema and strict validation
- ``spatial``     compass / cardinal regions on the normalized work area
- ``fast_grammar`` offline deterministic phrases that need no model
- ``snapshot``    what the interpreter is told about the desktop
- ``prompt``      the interpreter instructions
- ``codex_app_server`` / ``anthropic_messages``  the two interpreters
- ``apps`` / ``files`` / ``system_controls`` / ``qindatk_agent``  action backends
- ``window_gateway`` scene reads and semantic window requests
- ``executor``    runs one validated plan through those backends
- ``service``     the facade the controller talks to

AGENT-CONTRACT: a model only ever *chooses* among the step types in ``plan``.
It never supplies a shell command, a D-Bus call, a window id or a file path
that is executed without the validation in ``plan`` and the owning backend.
"""

from .plan import Plan, PlanError, Step
from .service import AssistantOutcome, VoiceAssistant, build_assistant

__all__ = [
    "AssistantOutcome",
    "Plan",
    "PlanError",
    "Step",
    "VoiceAssistant",
    "build_assistant",
]
