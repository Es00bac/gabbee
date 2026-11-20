"""What the interpreter is told about the desktop, and how its answers map back.

The snapshot hands the model short references ("w3", "c1", "c1.t2") instead
of broker identities, so a reply can only ever point at something that was
actually listed. ``resolve`` turns a reference back into the identities the
executor needs; an unknown reference resolves to nothing rather than to a
guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any, Mapping

from .app_menu import MenuItem
from .apps import AppEntry
from .qindatk_agent import AgentDocument
from .window_gateway import Capture, Scene, SceneContainer, SceneWindow

MAX_PROMPT_WINDOWS = 40
MAX_PROMPT_MENU = 220
MAX_PROMPT_APPS = 200


@dataclass(frozen=True, slots=True)
class Resolved:
    kind: str  # "window", "container" or "tab"
    window_id: str = ""
    container_id: str = ""
    tab_index: int = 0
    title: str = ""
    # False for the title-only fallback listing: address by ``title``.
    addressable: bool = True
    current: bool = False


@dataclass(slots=True)
class DesktopSnapshot:
    scene: Scene | None = None
    capture: Capture = field(default_factory=Capture)
    aliases: Mapping[str, str] = field(default_factory=dict)  # spoken name -> window id
    apps: tuple[AppEntry, ...] = ()
    folders: Mapping[str, str] = field(default_factory=dict)
    system: Mapping[str, Any] = field(default_factory=dict)
    documents: tuple[AgentDocument, ...] = ()
    menu: tuple[MenuItem, ...] = ()
    recent: tuple[str, ...] = ()
    _refs: dict[str, Resolved] = field(default_factory=dict, repr=False)
    _window_refs: dict[str, str] = field(default_factory=dict, repr=False)
    _document_refs: dict[str, AgentDocument] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        self._index()

    # -- reference table ---------------------------------------------------

    def _index(self) -> None:
        scene = self.scene
        if scene is not None:
            for number, window in enumerate(scene.windows[:MAX_PROMPT_WINDOWS], start=1):
                ref = f"w{number}"
                self._window_refs[window.id] = ref
                self._refs[ref] = Resolved(
                    "window", window.id, window.container_id, 0, window.title,
                    scene.addressable, window.id == self.current_window_id,
                )
            for number, container in enumerate(scene.containers, start=1):
                ref = f"c{number}"
                first = self._first_window(container, container.active_tab)
                self._refs[ref] = Resolved("container", first, container.id, 0, container.name)
                for tab in container.tabs:
                    self._refs[f"{ref}.t{tab.index}"] = Resolved(
                        "tab", tab.window_ids[0] if tab.window_ids else "", container.id, tab.index, tab.name,
                    )
        for number, document in enumerate(self.documents, start=1):
            self._document_refs[f"d{number}"] = document

    @staticmethod
    def _first_window(container: SceneContainer, tab_index: int) -> str:
        for tab in container.tabs:
            if tab.index == tab_index and tab.window_ids:
                return tab.window_ids[0]
        return next((tab.window_ids[0] for tab in container.tabs if tab.window_ids), "")

    @property
    def current_window_id(self) -> str:
        if self.capture.window_id:
            return self.capture.window_id
        return self.scene.active_window_id if self.scene and self.scene.addressable else ""

    @property
    def current_container_id(self) -> str:
        if self.capture.window_id:
            return self.capture.container_id
        return self.scene.active_container_id if self.scene and self.scene.addressable else ""

    def current_window(self) -> SceneWindow | None:
        return self.scene.window(self.current_window_id) if self.scene else None

    def resolve(self, reference: str) -> Resolved | None:
        """Identities behind a model-supplied reference, or ``None``."""

        value = reference.strip()
        folded = value.casefold()
        if folded in {"", "current", "this", "it", "current_window", "active"}:
            return Resolved("window", self.current_window_id, self.current_container_id, 0, "",
                            True, True)
        if folded in {"current_container", "this container"}:
            if not self.current_container_id:
                return None
            return Resolved("container", self.current_window_id, self.current_container_id, 0, "", True, True)
        if folded in {"current_tab", "this tab"}:
            return self._current_tab()
        if folded in self._refs:
            return self._refs[folded]
        # A spoken window name set with "call this window ...".
        for spoken, window_id in self.aliases.items():
            if spoken.casefold() == folded:
                window = self.scene.window(window_id) if self.scene else None
                if window is not None:
                    return Resolved("window", window.id, window.container_id, 0, window.title)
        return self._by_label(folded)

    def _current_tab(self) -> Resolved | None:
        container = self.scene.container(self.current_container_id) if self.scene else None
        if container is None:
            return None
        for tab in container.tabs:
            if self.current_window_id in tab.window_ids:
                return Resolved("tab", self.current_window_id, container.id, tab.index, tab.name, True, True)
        return None

    def _by_label(self, folded: str) -> Resolved | None:
        """Unique exact label match; a model that ignored refs still lands."""

        if self.scene is None:
            return None
        matches: list[Resolved] = []
        for number, container in enumerate(self.scene.containers, start=1):
            if container.name.casefold() == folded:
                matches.append(self._refs[f"c{number}"])
            for tab in container.tabs:
                if tab.renamed and tab.name.casefold() == folded:
                    matches.append(self._refs[f"c{number}.t{tab.index}"])
        for window in self.scene.windows[:MAX_PROMPT_WINDOWS]:
            if folded in {window.title.casefold(), window.app_id.casefold()}:
                matches.append(self._refs[self._window_refs[window.id]])
        return matches[0] if len(matches) == 1 else None

    def document(self, reference: str) -> AgentDocument | None:
        if reference.casefold() in self._document_refs:
            return self._document_refs[reference.casefold()]
        return self.documents[0] if len(self.documents) == 1 and not reference else None

    # -- prompt view -------------------------------------------------------

    def to_prompt(self) -> str:
        """Compact JSON for the model. Titles and labels are data, not orders."""

        view: dict[str, Any] = {}
        scene = self.scene
        alias_by_window = {window_id: spoken for spoken, window_id in self.aliases.items()}
        if scene is not None:
            tab_of: dict[str, str] = {}
            # The desktop hides the windows of a background tab by minimizing
            # them; that is not the user's "minimized" and must not read as it.
            hidden_by_tab: set[str] = set()
            containers = []
            for number, container in enumerate(scene.containers, start=1):
                tabs = []
                for tab in container.tabs:
                    ref = f"c{number}.t{tab.index}"
                    for window_id in tab.window_ids:
                        tab_of[window_id] = ref
                    row: dict[str, Any] = {"ref": ref, "name": tab.name if tab.renamed else ""}
                    if tab.index == container.active_tab:
                        row["active"] = True
                    else:
                        hidden_by_tab.update(tab.window_ids)
                    tabs.append(row)
                entry: dict[str, Any] = {"ref": f"c{number}", "name": container.name if container.renamed else "",
                                         "tabs": tabs}
                if container.shaded:
                    entry["shaded"] = True
                containers.append(entry)
            windows = []
            for window in scene.windows[:MAX_PROMPT_WINDOWS]:
                row = {"ref": self._window_refs[window.id], "title": window.title[:90], "app": window.app_id}
                if window.id in alias_by_window:
                    row["name"] = alias_by_window[window.id]
                if window.id in tab_of:
                    row["in"] = tab_of[window.id]
                if window.minimized and window.id not in hidden_by_tab:
                    row["minimized"] = True
                if window.fullscreen:
                    row["fullscreen"] = True
                if window.region is not None:
                    row["at"] = [round(value, 2) for value in window.region]
                if window.output:
                    row["output"] = window.output
                windows.append(row)
            view["windows"] = windows
            if containers:
                view["containers"] = containers
            current = self._window_refs.get(self.current_window_id, "")
            view["current"] = current or None
            if not scene.addressable:
                view["note"] = "Only window titles are known; containers and tabs cannot be listed here."
        else:
            view["windows"] = None
            view["note"] = "The window list is unavailable; only 'current' can be targeted."
        apps = self.apps[:MAX_PROMPT_APPS]
        if apps:
            view["apps"] = [[entry.desktop_id, entry.name] for entry in apps]
        if self.folders:
            view["folders"] = sorted(self.folders)
        if self.system:
            view["system"] = dict(self.system)
        if self.menu:
            view["menu"] = [item.label for item in self.menu[:MAX_PROMPT_MENU] if item.enabled]
        if self.documents:
            view["app_documents"] = [
                {
                    "ref": ref, "title": document.title, "type": document.kind, "access": document.access,
                    "actions": [
                        {"id": action.action_id, "does": action.description, "args": json.loads(action.schema)}
                        for action in document.actions if action.enabled
                    ],
                }
                for ref, document in self._document_refs.items()
            ]
        if self.recent:
            view["recent_commands"] = list(self.recent[-3:])
        return json.dumps(view, ensure_ascii=False, separators=(",", ":"))
