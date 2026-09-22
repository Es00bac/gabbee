# Push-to-talk shortcut handling, with no window attached to it.
#
# AGENT-NOTE: this used to live inside FloatingBar, which meant a desktop that
# supplies its own voice UI still had to construct a QWidget it would never
# show in order to get a working hotkey. QindaQt's panel applet is that UI, so
# the binding lives here and the bar is gone.

from __future__ import annotations

from typing import Callable

from .ui.global_shortcuts import PortalShortcutSpec


class PushToTalkBindings:
    """Holds a push-to-talk key down to dictate, releases it to deliver."""

    def __init__(
        self,
        controller,
        toggle_shortcut: str,
        command_shortcut: str = "",
        binding_factory: Callable[..., object] | None = None,
        on_status: Callable[[str, bool, str], None] | None = None,
    ) -> None:
        self._controller = controller
        self._toggle_shortcut = toggle_shortcut
        self._command_shortcut = command_shortcut
        self._binding_factory = binding_factory
        self._on_status = on_status
        self._binding: object | None = None
        # AGENT-GUARD: the portal can repeat Activated while a key is held, so
        # each trigger is latched. Without this a held key restarts capture on
        # every repeat and the recording is lost each time.
        self._dictation_held = False
        self._command_held = False

    # -- triggers ---------------------------------------------------------

    def _press_dictation(self) -> None:
        if not self._dictation_held:
            self._dictation_held = True
            self._controller.start()

    def _release_dictation(self) -> None:
        if self._dictation_held:
            self._dictation_held = False
            self._controller.stop()

    def _press_command(self) -> None:
        if not self._command_held:
            self._command_held = True
            self._controller.start_command()

    def _release_command(self) -> None:
        if self._command_held:
            self._command_held = False
            self._controller.stop()

    def _status(self, shortcut_id: str) -> Callable[[bool, str], None]:
        def report(ok: bool, message: str) -> None:
            if self._on_status is not None:
                self._on_status(shortcut_id, ok, message)

        return report

    # -- lifecycle --------------------------------------------------------

    def specs(self) -> list[PortalShortcutSpec]:
        specs = [
            PortalShortcutSpec(
                shortcut_id="dictation_push_to_talk",
                shortcut_text=self._toggle_shortcut,
                description="Gabbee dictation push to talk",
                on_pressed=self._press_dictation,
                on_released=self._release_dictation,
                on_status_change=self._status("dictation_push_to_talk"),
            )
        ]
        if self._command_shortcut:
            specs.append(
                PortalShortcutSpec(
                    shortcut_id="command_push_to_talk",
                    shortcut_text=self._command_shortcut,
                    description="Gabbee command push to talk",
                    on_pressed=self._press_command,
                    on_released=self._release_command,
                    on_status_change=self._status("command_push_to_talk"),
                )
            )
        return specs

    def start(self) -> bool:
        if self._binding_factory is None:
            return False
        try:
            self._binding = self._binding_factory(
                shortcut_specs=self.specs(), configure_on_start=False
            )
        except Exception:
            self._binding = None
            return False
        starter = getattr(self._binding, "start", None)
        if callable(starter):
            starter()
        return True

    def close(self) -> None:
        closer = getattr(self._binding, "close", None)
        if callable(closer):
            closer()
        self._binding = None

    def apply(self, toggle_shortcut: str, command_shortcut: str) -> None:
        """Rebind after the shortcuts changed in Settings."""
        self.close()
        self._toggle_shortcut = toggle_shortcut
        self._command_shortcut = command_shortcut
        self._dictation_held = False
        self._command_held = False
        self.start()
