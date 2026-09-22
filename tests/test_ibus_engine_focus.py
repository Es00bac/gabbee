from __future__ import annotations

from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gabbee.ibus_engine import ActiveEngineRegistry, GabbeeEngine


class _DummyEngine:
    def __init__(self, registry: ActiveEngineRegistry) -> None:
        self.registry = registry


class IBusEngineFocusTests(unittest.TestCase):
    def test_enable_does_not_mark_engine_active(self) -> None:
        registry = ActiveEngineRegistry()
        engine = _DummyEngine(registry)
        GabbeeEngine.__dict__["do_enable"](engine)
        self.assertFalse(registry.has_active_engine())

    def test_focus_in_marks_engine_active(self) -> None:
        registry = ActiveEngineRegistry()
        engine = _DummyEngine(registry)
        GabbeeEngine.__dict__["do_focus_in"](engine)
        self.assertTrue(registry.has_active_engine())

    def test_focus_out_and_disable_clear_active_engine(self) -> None:
        registry = ActiveEngineRegistry()
        engine = _DummyEngine(registry)
        GabbeeEngine.__dict__["do_focus_in"](engine)
        self.assertTrue(registry.has_active_engine())
        GabbeeEngine.__dict__["do_focus_out"](engine)
        self.assertFalse(registry.has_active_engine())
        GabbeeEngine.__dict__["do_focus_in"](engine)
        self.assertTrue(registry.has_active_engine())
        GabbeeEngine.__dict__["do_disable"](engine)
        self.assertFalse(registry.has_active_engine())


if __name__ == "__main__":
    unittest.main()


class EngineVtableSignatureTests(unittest.TestCase):
    """Pin gabbee's focus overrides against IBus's own vtable.

    A mismatch does not fail loudly: GObject raises inside the callback, the
    override never runs, and the engine silently keeps stale focus state.
    """

    def test_focus_overrides_match_ibus(self) -> None:
        import inspect

        import gi

        gi.require_version("IBus", "1.0")
        from gi.repository import IBus

        from gabbee.ibus_engine import GabbeeEngine

        for name in ("do_focus_in", "do_focus_out", "do_focus_in_id", "do_focus_out_id"):
            base = getattr(IBus.Engine, name, None)
            if base is None:
                continue
            ours = getattr(GabbeeEngine, name)
            self.assertEqual(
                list(inspect.signature(ours).parameters),
                list(inspect.signature(base).parameters),
                f"{name} does not match IBus.Engine.{name}",
            )
