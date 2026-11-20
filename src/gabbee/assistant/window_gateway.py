"""Scene reads and semantic window requests against the native broker.

The gateway is the assistant's only route to window management. It wraps the
authenticated ``WindowManagementClient`` (which shares the Voice1 bus
connection) and adds what a multi-step plan needs: a typed scene, one fresh
single-use context per request, and pacing under the broker's rate limit.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import time
from typing import Any, Callable, Mapping

Region = tuple[float, float, float, float]

# The broker admits eight requests per owner per second and every step costs
# a Begin and an Execute. Spacing calls keeps a full plan under the limit.
MIN_CALL_INTERVAL = 0.14


@dataclass(frozen=True, slots=True)
class SceneWindow:
    id: str
    title: str
    app_id: str = ""
    container_id: str = ""
    output: str = ""
    active: bool = False
    minimized: bool = False
    fullscreen: bool = False
    region: Region | None = None
    # Exported com.canonical.dbusmenu address, empty when the window has none.
    menu_service: str = ""
    menu_path: str = ""


@dataclass(frozen=True, slots=True)
class SceneTab:
    index: int
    name: str
    window_ids: tuple[str, ...] = ()
    # An unrenamed tab's name is the desktop's own "Tab N" identity label,
    # which is NOT its position; always address a tab by ``index``.
    renamed: bool = False


@dataclass(frozen=True, slots=True)
class SceneContainer:
    id: str
    name: str
    renamed: bool = False
    shaded: bool = False
    active_tab: int = 0
    tabs: tuple[SceneTab, ...] = ()


@dataclass(frozen=True, slots=True)
class Scene:
    windows: tuple[SceneWindow, ...] = ()
    containers: tuple[SceneContainer, ...] = ()
    active_window_id: str = ""
    active_container_id: str = ""
    # False when the listing came from the legacy window list: ids are then
    # not broker identities and windows must be addressed by title.
    addressable: bool = True
    truncated: bool = False

    def window(self, window_id: str) -> SceneWindow | None:
        return next((item for item in self.windows if item.id == window_id), None)

    def container(self, container_id: str) -> SceneContainer | None:
        return next((item for item in self.containers if item.id == container_id), None)


def _text(value: Any, limit: int = 128) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _region(value: Any) -> Region | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    try:
        numbers = tuple(float(item) for item in value)
    except (TypeError, ValueError):
        return None
    return numbers if all(0.0 <= item <= 1.0 for item in numbers) else None  # type: ignore[return-value]


def parse_scene(payload: Mapping[str, Any]) -> Scene | None:
    """Typed scene from a DescribeScene reply; ``None`` unless it was accepted.

    Everything in the reply is treated as untrusted display data: wrong types
    drop the row, strings are bounded, and nothing here is ever executed.
    """

    if payload.get("status") != "accepted":
        return None
    windows = []
    for row in payload.get("windows", [])[:64] if isinstance(payload.get("windows"), list) else []:
        if not isinstance(row, dict) or not _text(row.get("id")):
            continue
        windows.append(SceneWindow(
            id=_text(row.get("id")),
            title=_text(row.get("title")),
            app_id=_text(row.get("appId")),
            container_id=_text(row.get("containerId")),
            output=_text(row.get("output"), 64),
            active=row.get("active") is True,
            minimized=row.get("minimized") is True,
            fullscreen=row.get("fullscreen") is True,
            region=_region(row.get("region")),
            menu_service=_text(row.get("menuService"), 255),
            menu_path=_text(row.get("menuPath"), 255),
        ))
    containers = []
    for row in payload.get("containers", [])[:32] if isinstance(payload.get("containers"), list) else []:
        if not isinstance(row, dict) or not _text(row.get("id")):
            continue
        tabs = []
        for tab in row.get("tabs", [])[:32] if isinstance(row.get("tabs"), list) else []:
            if not isinstance(tab, dict) or not isinstance(tab.get("index"), int):
                continue
            ids = tab.get("windowIds", [])
            tabs.append(SceneTab(
                index=tab["index"],
                name=_text(tab.get("name")),
                window_ids=tuple(_text(item) for item in ids[:32] if _text(item)) if isinstance(ids, list) else (),
                renamed=tab.get("renamed") is True,
            ))
        active_tab = row.get("activeTab")
        containers.append(SceneContainer(
            id=_text(row.get("id")),
            name=_text(row.get("name")),
            renamed=row.get("renamed") is True,
            shaded=row.get("shaded") is True,
            active_tab=active_tab if isinstance(active_tab, int) else 0,
            tabs=tuple(tabs),
        ))
    return Scene(
        windows=tuple(windows),
        containers=tuple(containers),
        active_window_id=_text(payload.get("activeWindowId")),
        active_container_id=_text(payload.get("activeContainerId")),
        addressable=True,
        truncated=payload.get("truncated") is True,
    )


@dataclass(slots=True)
class Capture:
    """What the command hotkey bound before the microphone opened."""

    context_id: str = ""
    window_id: str = ""
    container_id: str = ""
    capabilities: frozenset[str] = field(default_factory=frozenset)


class WindowGateway:
    def __init__(
        self,
        client: Callable[[], Any],
        *,
        legacy_windows: Callable[[], list[Any]] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._legacy_windows = legacy_windows
        self._sleep = sleep
        self._clock = clock
        self._last_call = -1e9

    @property
    def available(self) -> bool:
        return self._client() is not None

    def _pace(self) -> None:
        wait = MIN_CALL_INTERVAL - (self._clock() - self._last_call)
        if wait > 0:
            self._sleep(wait)
        self._last_call = self._clock()

    def scene(self) -> Scene | None:
        """Broker scene, else a title-only listing, else ``None``."""

        client = self._client()
        if client is not None:
            self._pace()
            scene = parse_scene(client.describe_blocking())
            if scene is not None:
                return scene
        if self._legacy_windows is None:
            return None
        try:
            rows = self._legacy_windows()
        except Exception:
            return None
        windows = tuple(
            SceneWindow(
                id=f"legacy-{index}",
                title=_text(getattr(row, "title", "")),
                app_id=_text(getattr(row, "desktop_file_id", "")).removesuffix(".desktop"),
            )
            for index, row in enumerate(rows[:64])
            if _text(getattr(row, "title", ""))
        )
        return Scene(windows=windows, addressable=False) if windows else None

    def request(self, operation: str, target: Mapping[str, str], arguments: Mapping[str, Any],
                *, context_id: str = "") -> dict[str, Any]:
        """Send one semantic request; returns the broker's result object.

        ``context_id`` spends the hotkey's own capture. Without it a fresh
        context is captured for this one request, as the broker's single-use
        rule requires.
        """

        client = self._client()
        if client is None:
            return {"status": "unavailable", "message": "The native window-management service is unavailable."}
        if not context_id:
            self._pace()
            begun = client.begin_blocking()
            if begun.get("status") != "accepted" or not begun.get("contextId"):
                return {"status": begun.get("status", "unavailable"),
                        "message": begun.get("message") or "Window management is unavailable."}
            context_id = str(begun["contextId"])
            if operation not in begun.get("capabilities", ()):
                client.cancel_blocking(context_id)
                return {"status": "unavailable", "message": f"{operation} is not supported by this desktop yet."}
        self._pace()
        return client.execute_blocking(context_id, {
            "version": 1,
            "operation": operation,
            "target": dict(target),
            "arguments": dict(arguments),
        })

    def retire(self, context_id: str) -> None:
        client = self._client()
        if client is not None and context_id:
            client.cancel_blocking(context_id)
