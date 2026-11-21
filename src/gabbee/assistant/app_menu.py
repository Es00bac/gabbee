"""An application's exported menu bar (com.canonical.dbusmenu).

This is the menu the QindaQt global menu shows: File, Edit, View and their
items. Reading it lets a spoken "file, save as" be matched against the real
labels, and activating an item sends the same ``clicked`` event the menu
applet sends. The service and path come from the broker's scene listing for
the focused window; nothing here guesses or scans for menus.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import time
from typing import Any, Callable

from .plan import StepResult

INTERFACE = "com.canonical.dbusmenu"
MAX_ITEMS = 400
MAX_CALLS = 48
CALL_TIMEOUT = 1.0
# The whole listing, lazy submenus included, must fit in this.
WALK_BUDGET_SECONDS = 2.5
_SERVICE = re.compile(r":?[A-Za-z0-9_.-]{1,255}")
_PATH = re.compile(r"/(?:[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)*)?")
_SEPARATOR = re.compile(r"\s*(?:>|/|→|»|\bthen\b|,)\s*", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class MenuItem:
    item_id: int
    path: tuple[str, ...]
    enabled: bool = True

    @property
    def label(self) -> str:
        return " > ".join(self.path)


def clean_label(label: str) -> str:
    """Display label without mnemonic markers or control characters."""

    text = re.sub(r"_(?!_)", "", str(label)).replace("__", "_").replace("&", "")
    text = "".join(char if char.isprintable() else " " for char in text)
    return re.sub(r"\s+", " ", text).strip()[:80]


def _key(label: str) -> str:
    text = clean_label(label).casefold().replace("…", "").replace("...", "")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _session_bus():
    import dbus

    return dbus.SessionBus(private=True)


class AppMenu:
    def __init__(self, bus_factory: Callable[[], Any] = _session_bus) -> None:
        self._bus_factory = bus_factory

    def _interface(self, bus: Any, service: str, path: str) -> Any:
        import dbus

        return dbus.Interface(bus.get_object(service, path, introspect=False), INTERFACE)

    def items(self, service: str, path: str) -> list[MenuItem]:
        """Flattened leaf items of the menu at ``service``/``path``.

        Returns an empty list for a window without an exported menu, an
        unreachable exporter, or malformed data; it never raises.
        """

        if not _SERVICE.fullmatch(service or "") or not _PATH.fullmatch(path or ""):
            return []
        try:
            bus = self._bus_factory()
        except Exception:
            return []
        try:
            menu = self._interface(bus, service, path)
            return self._walk(menu)
        except Exception:
            return []
        finally:
            try:
                bus.close()
            except Exception:
                pass

    def _walk(self, menu: Any) -> list[MenuItem]:
        calls = 0
        found: list[MenuItem] = []
        deadline = time.monotonic() + WALK_BUDGET_SECONDS

        def layout(parent: int):
            nonlocal calls
            calls += 1
            _revision, node = menu.GetLayout(parent, -1, ["label", "enabled", "visible", "type",
                                                           "children-display"], timeout=CALL_TIMEOUT)
            return node

        def visit(node: Any, trail: tuple[str, ...], depth: int) -> None:
            if len(found) >= MAX_ITEMS or depth > 6:
                return
            item_id, properties, children = int(node[0]), dict(node[1]), list(node[2])
            if properties.get("visible", True) is False or str(properties.get("type", "")) == "separator":
                return
            label = clean_label(properties.get("label", ""))
            here = trail + ((label,) if label else ())
            submenu = str(properties.get("children-display", "")) == "submenu"
            if submenu and not children and calls < MAX_CALLS and time.monotonic() < deadline:
                # Many toolkits fill a submenu only when it is about to open.
                try:
                    menu.AboutToShow(item_id, timeout=CALL_TIMEOUT)
                    children = list(layout(item_id)[2])
                except Exception:
                    children = []
            if children or submenu or item_id == 0:
                for child in children:
                    visit(child, here, depth + 1)
                return
            if label and trail:
                found.append(MenuItem(item_id, here, properties.get("enabled", True) is not False))

        visit(layout(0), (), 0)
        return found

    def resolve(self, items: list[MenuItem], spoken_path: str) -> tuple[MenuItem | None, list[MenuItem]]:
        """(the one matching item, candidates when zero or several matched)."""

        wanted = tuple(part for part in (_key(part) for part in _SEPARATOR.split(spoken_path)) if part)
        if not wanted:
            return None, []
        keyed = [(tuple(_key(part) for part in item.path), item) for item in items]
        exact = [item for path, item in keyed if path == wanted]
        if len(exact) == 1:
            return exact[0], []
        suffix = [item for path, item in keyed if len(path) >= len(wanted) and path[-len(wanted):] == wanted]
        if len(suffix) == 1:
            return suffix[0], []
        if not suffix and len(wanted) >= 2:
            # "file save" for "File > Save": top menu plus leaf.
            loose = [item for path, item in keyed if path[0] == wanted[0] and path[-1] == wanted[-1]]
            if len(loose) == 1:
                return loose[0], []
            suffix = loose
        return None, (exact or suffix)[:6]

    def activate(self, service: str, path: str, spoken_path: str) -> StepResult:
        items = self.items(service, path)
        if not items:
            return StepResult(False, "This application does not share its menu.")
        item, candidates = self.resolve(items, spoken_path)
        if item is None:
            if candidates:
                return StepResult(False, "Which one: " + "; ".join(option.label for option in candidates) + "?")
            return StepResult(False, f"There is no menu item {spoken_path!r} here.")
        if not item.enabled:
            return StepResult(False, f"{item.label} is not available right now.")
        try:
            import dbus

            bus = self._bus_factory()
            try:
                menu = self._interface(bus, service, path)
                menu.Event(item.item_id, "clicked", dbus.Int32(0, variant_level=1), dbus.UInt32(0),
                           timeout=CALL_TIMEOUT)
            finally:
                bus.close()
        except Exception as exc:
            return StepResult(False, f"The application did not accept {item.label}: {type(exc).__name__}.")
        return StepResult(True, f"Chose {item.label}.")
