"""Runs one validated plan, step by step, through the action backends.

The executor owns ordering, reference resolution and reporting. It owns no
transport: windows go through ``WindowGateway``, everything else through the
backend that owns that kind of action. It stops at the first failed step and
says which one, so a half-done compound command is never reported as done.
"""

from __future__ import annotations

from dataclasses import dataclass
import time
from typing import Any, Callable, Mapping, Protocol

from .aliases import WindowAliases
from .app_menu import AppMenu
from .apps import AppCatalog
from .files import FileActions
from .plan import Plan, PlanReport, Step, StepResult
from .qindatk_agent import QindaTkAgent
from .snapshot import DesktopSnapshot, Resolved
from .system_controls import SystemControls
from .window_gateway import WindowGateway

LAUNCH_WAIT_SECONDS = 10.0
LAUNCH_POLL_SECONDS = 0.4

_PLAIN_OPERATIONS = {
    "focus": "focus", "raise": "raise", "minimize": "minimize", "restore": "restore",
    "close": "close", "shade": "shade", "unshade": "unshade", "detach": "detach",
    "next_tab": "next-tab", "previous_tab": "previous-tab",
}

_STATUS_TEXT = {
    "stale": "The window changed before the command arrived; press the command key and say it again.",
    "denied": "Voice window control is switched off or the session is locked.",
    "resource-limit": "The desktop is busy; try again.",
}


class InteractionPort(Protocol):
    """Keys, text and control clicks in the focused application."""

    def press_keys(self, chord: str) -> StepResult: ...

    def type_text(self, text: str) -> StepResult: ...

    def click(self, label: str) -> StepResult: ...


@dataclass(slots=True)
class Backends:
    windows: WindowGateway
    aliases: WindowAliases
    apps: AppCatalog
    files: FileActions
    system: SystemControls
    agent: QindaTkAgent
    menu: AppMenu
    interaction: InteractionPort | None = None


class PlanExecutor:
    def __init__(self, backends: Backends, *, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.backends = backends
        self._sleep = sleep
        self._clock = clock

    def run(self, plan: Plan, snapshot: DesktopSnapshot,
            progress: Callable[[str], None] | None = None) -> PlanReport:
        results: list[StepResult] = []
        # The hotkey's own capture can only be the plan's FIRST broker
        # request; see _window_request.
        self._hotkey_context = snapshot.capture.context_id
        self._snapshot = snapshot
        # The window that keys, text and menu steps act on: the captured one
        # until a step moves focus. ``None`` means "unknown", and interaction
        # steps are refused rather than aimed at whatever happens to be focused.
        self._focus_window: str | None = snapshot.current_window_id
        self._steps = plan.steps
        try:
            for position, step in enumerate(plan.steps, start=1):
                self._position = position
                if progress is not None and len(plan.steps) > 1:
                    progress(f"Step {position} of {len(plan.steps)}…")
                result = self._run_step(step)
                results.append(result)
                if not result.ok:
                    prefix = f"Step {position} of {len(plan.steps)} failed: " if len(plan.steps) > 1 else ""
                    return PlanReport(False, prefix + (result.detail or f"{step.tool} failed."), results)
        finally:
            if self._hotkey_context:
                self.backends.windows.retire(self._hotkey_context)
                self._hotkey_context = ""
        details = [result.detail for result in results if result.detail]
        summary = plan.say or " ".join(details[-2:]) or "Done."
        return PlanReport(True, summary[:480], results)

    # -- dispatch ------------------------------------------------------------

    def _run_step(self, step: Step) -> StepResult:
        family = step.family
        try:
            if family == "window":
                return self._window_step(step)
            if family == "alias":
                return self._alias_step(step)
            if family == "app":
                return self._launch(step)
            if family == "file":
                return self._file_step(step)
            if family == "system":
                return self._system_step(step)
            return self._interact_step(step)
        except Exception as exc:  # a backend bug must not kill the worker thread
            return StepResult(False, f"{step.tool} failed unexpectedly ({type(exc).__name__}).")

    # -- windows -------------------------------------------------------------

    def _target(self, reference: str) -> tuple[Resolved | None, str]:
        resolved = self._snapshot.resolve(reference or "current")
        if resolved is None:
            return None, f"I could not find {reference!r} on the desktop."
        if resolved.kind == "window" and resolved.addressable and not resolved.window_id:
            return None, "There is no current window to act on."
        return resolved, ""

    @staticmethod
    def _wire_target(resolved: Resolved, *, as_container: bool = False) -> dict[str, str]:
        if not resolved.addressable:
            return {"kind": "window", "name": resolved.title}
        if as_container or (resolved.kind == "container" and resolved.container_id):
            return {"kind": "container", "id": resolved.container_id}
        return {"kind": "window", "id": resolved.window_id}

    def _window_request(self, operation: str, resolved: Resolved, arguments: Mapping[str, Any],
                        *, as_container: bool = False) -> StepResult:
        capture = self._snapshot.capture
        context_id = ""
        target = self._wire_target(resolved, as_container=as_container)
        # AGENT-CONTRACT (QindaQt ADR-0301): the hotkey captured the foreground
        # window and the broker rejects that capture if the foreground changed.
        # The broker keeps ONE context per provider: capturing a fresh one
        # replaces the hotkey's. So the hotkey capture is spent, with a
        # ``current`` target, only when the plan's first broker request is
        # aimed at the captured window; that request keeps the foreground
        # guarantee. In every other case it is retired first, and each
        # request takes a fresh context and names its subject by id.
        if self._hotkey_context:
            hotkey, self._hotkey_context = self._hotkey_context, ""
            if (not as_container and resolved.kind == "window" and resolved.window_id
                    and resolved.window_id == capture.window_id and operation in capture.capabilities):
                context_id = hotkey
                target = {"kind": "current"}
            else:
                self.backends.windows.retire(hotkey)
        result = self.backends.windows.request(operation, target, arguments, context_id=context_id)
        status = result.get("status", "unavailable")
        if status in {"accepted", "dispatched"}:
            return StepResult(True, "", str(result.get("windowId") or resolved.window_id))
        if status == "ambiguous" and result.get("candidates"):
            return StepResult(False, "Several match: " + ", ".join(result["candidates"][:6]) + ".")
        message = _STATUS_TEXT.get(status) or str(result.get("message") or status)
        return StepResult(False, message[:240])

    def _window_step(self, step: Step) -> StepResult:
        resolved, error = self._target(step.target)
        if resolved is None:
            return StepResult(False, error)
        tool = step.tool
        if tool == "focus" and resolved.kind == "tab":
            tool = "activate_tab"
        if tool in _PLAIN_OPERATIONS:
            done = self._window_request(_PLAIN_OPERATIONS[tool], resolved, {})
            if done.ok and tool == "focus" and resolved.window_id:
                self._focus_window = resolved.window_id
            elif done.ok and tool in {"close", "minimize"} and resolved.window_id == self._focus_window:
                self._focus_window = None  # focus went wherever the desktop sent it
            return self._described(done, step, resolved)
        if tool == "maximize":
            return self._described(self._window_request("maximize", resolved, {"fraction": step.number}),
                                   step, resolved)
        if tool == "fullscreen":
            return self._window_request("fullscreen", resolved, {"enabled": bool(step.enabled)})
        if tool == "place":
            return self._window_request("place", resolved, {"region": list(step.region or ())})
        if tool == "rename_container":
            if not resolved.container_id and resolved.addressable:
                return StepResult(False, "That window is not in a container. Say \"call this window …\" to name it.")
            done = self._window_request("rename", resolved, {"name": step.name})
            return StepResult(True, f"Container named {step.name}.") if done.ok else done
        if tool == "rename_tab":
            arguments: dict[str, Any] = {"name": step.name}
            if resolved.kind == "tab":
                arguments["index"] = resolved.tab_index
            elif not resolved.container_id and resolved.addressable:
                return StepResult(False, "That window is not in a tab. Say \"call this window …\" to name it.")
            done = self._window_request("rename-tab", resolved, arguments, as_container=resolved.kind == "tab")
            return StepResult(True, f"Tab named {step.name}.") if done.ok else done
        if tool == "set_color":
            return self._window_request("color", resolved, {"value": step.text})
        if tool == "activate_tab":
            index = resolved.tab_index if resolved.kind == "tab" else int(step.number or 0)
            if index < 1 or not resolved.container_id:
                return StepResult(False, "That is not a tab I can switch to.")
            shown = self._show_tab(resolved.container_id, index)
            if shown.ok:
                self._focus_window = None
            return shown
        if tool == "resize_split":
            return self._window_request("resize-split", resolved, {"ratio": step.number})
        if tool in {"group_tab", "group_tile"}:
            return self._group(step, resolved)
        return StepResult(False, f"{tool} is not a window command.")

    def _described(self, done: StepResult, step: Step, resolved: Resolved) -> StepResult:
        if done.ok and not done.detail and resolved.title and not resolved.current:
            done.detail = f"{step.tool.replace('_', ' ').capitalize()}: {resolved.title[:60]}."
        return done

    def _group(self, step: Step, source: Resolved) -> StepResult:
        destination, error = self._target(step.destination)
        if destination is None:
            return StepResult(False, error)
        if source.kind != "window":
            return StepResult(False, "Only a single window can be moved into a container.")
        if destination.kind == "tab" and step.tool == "group_tile":
            # A tile joins the page that is showing, so show that tab first.
            shown = self._show_tab(destination.container_id, destination.tab_index)
            if not shown.ok:
                return shown
        if not destination.addressable:
            wire_destination = {"kind": "window", "name": destination.title}
        elif destination.kind == "container" or (destination.kind == "tab" and not destination.window_id):
            wire_destination = {"kind": "container", "id": destination.container_id}
        else:
            wire_destination = {"kind": "window", "id": destination.window_id}
        if step.tool == "group_tab":
            return self._window_request("group-tab", source, {"destination": wire_destination})
        arguments: dict[str, Any] = {"destination": wire_destination, "direction": step.direction}
        if step.number is not None:
            # The broker's ratio is the first pane's share; a window placed to
            # the right of or below its destination is the second pane.
            share = step.number
            arguments["ratio"] = round(1 - share, 4) if step.direction in {"right", "down"} else share
        return self._window_request("group-tile", source, arguments)

    def _show_tab(self, container_id: str, index: int) -> StepResult:
        """Make ``index`` the container's visible tab; a no-op if it already is.

        The broker refuses to activate the tab that is already active, so the
        scene decides whether a request is needed at all.
        """

        scene = self._snapshot.scene
        container = scene.container(container_id) if scene is not None else None
        if container is not None and container.active_tab == index:
            return StepResult(True)
        target = Resolved("container", "", container_id, index, "")
        return self._window_request("activate-tab", target, {"index": index}, as_container=True)

    # -- window nicknames ----------------------------------------------------

    def _alias_step(self, step: Step) -> StepResult:
        aliases = self.backends.aliases
        if step.tool == "forget_window_name":
            return StepResult(True, f"Forgot {step.name}.") if aliases.forget(step.name) else StepResult(
                False, f"No window is named {step.name}.")
        resolved, error = self._target(step.target)
        if resolved is None:
            return StepResult(False, error)
        if not resolved.addressable or not resolved.window_id:
            return StepResult(False, "Naming a window needs the desktop's window list, which is unavailable.")
        if not aliases.assign(step.name, resolved.window_id):
            return StepResult(False, "That name could not be saved.")
        return StepResult(True, f"This window is now {step.name}.", resolved.window_id)

    # -- applications --------------------------------------------------------

    def _launch(self, step: Step) -> StepResult:
        wants_placement = bool(step.region or step.number is not None or step.destination)
        # Later key, text or menu steps are meant for the new window, so they
        # also need it to exist first.
        followed = any(later.family == "interact" for later in self._steps[self._position:])
        before = self.backends.windows.scene() if wants_placement or followed else None
        launched = self.backends.apps.launch(step.name)
        if not launched.ok:
            return launched
        self._focus_window = None
        if not (wants_placement or followed):
            return launched
        if before is None or not before.addressable:
            return StepResult(True, launched.detail + " It could not be placed: the window list is unavailable.")
        known = {window.id for window in before.windows}
        deadline = self._clock() + LAUNCH_WAIT_SECONDS
        arrived = None
        while self._clock() < deadline and arrived is None:
            self._sleep(LAUNCH_POLL_SECONDS)
            scene = self.backends.windows.scene()
            if scene is None or not scene.addressable:
                continue
            fresh = [window for window in scene.windows if window.id not in known]
            if fresh:
                wanted = step.name.removesuffix(".desktop").casefold()
                # The application's own window; failing that, only an
                # unambiguous newcomer (never "some dialog that just opened").
                arrived = next((w for w in fresh if w.app_id.casefold() == wanted),
                               fresh[0] if len(fresh) == 1 else None)
        if arrived is None:
            return StepResult(True, launched.detail + " Its window has not appeared yet, so it was not placed.")
        new_window = Resolved("window", arrived.id, arrived.container_id, 0, arrived.title)
        if followed:
            focused = self._window_request("focus", new_window, {})
            self._focus_window = arrived.id if focused.ok else None
        if not wants_placement:
            return StepResult(True, launched.detail, arrived.id)
        if step.destination:
            follow = Step("group_tile" if step.direction else "group_tab", destination=step.destination,
                          direction=step.direction, number=step.number if step.direction else None)
            placed = self._group(follow, new_window)
        elif step.region is not None:
            placed = self._window_request("place", new_window, {"region": list(step.region)})
        else:
            placed = self._window_request("maximize", new_window, {"fraction": step.number})
        if not placed.ok:
            return StepResult(True, f"{launched.detail} It could not be placed: {placed.detail}")
        return StepResult(True, launched.detail, arrived.id)

    # -- files, system, interaction ------------------------------------------

    def _file_step(self, step: Step) -> StepResult:
        files = self.backends.files
        if step.tool == "open_folder":
            return files.open_folder(step.name, step.text)
        if step.tool == "open_path":
            return files.open_path(step.text)
        return files.empty_trash()

    def _system_step(self, step: Step) -> StepResult:
        system = self.backends.system
        number = step.number or 0.0
        if step.tool == "volume_set":
            return system.set_volume(number)
        if step.tool == "volume_change":
            return system.change_volume(number)
        if step.tool == "mute":
            return system.set_mute(step.enabled)
        if step.tool == "mic_mute":
            return system.set_mute(step.enabled, microphone=True)
        if step.tool == "brightness_set":
            return system.set_brightness(number)
        if step.tool == "brightness_change":
            return system.change_brightness(number)
        if step.tool == "media":
            return system.media(step.name)
        return system.lock_screen()

    def _interact_step(self, step: Step) -> StepResult:
        if step.tool == "app_action":
            document = self._snapshot.document(step.target)
            if document is None:
                return StepResult(False, "No application is sharing a document for that action.")
            if document.access != "edit":
                return StepResult(False, f"{document.title or 'That application'} only allows reading. "
                                         "Allow editing in its agent access setting.")
            return self.backends.agent.invoke(document.document_id, step.name, step.text or "{}",
                                              seen_revision=document.revision)
        if self._focus_window is None:
            # An earlier step moved focus somewhere this plan cannot name.
            return StepResult(False, "The window for that is not ready, so nothing was pressed or typed.")
        if step.tool == "menu":
            scene = self._snapshot.scene
            window = scene.window(self._focus_window) if scene is not None else None
            if window is None or not window.menu_service:
                return StepResult(False, "That application does not share its menu.")
            return self.backends.menu.activate(window.menu_service, window.menu_path, step.text)
        interaction = self.backends.interaction
        if interaction is None:
            return StepResult(False, "Keyboard and pointer control are unavailable.")
        if step.tool == "press_keys":
            return interaction.press_keys(step.text)
        if step.tool == "type_text":
            return interaction.type_text(step.text)
        return interaction.click(step.name)
