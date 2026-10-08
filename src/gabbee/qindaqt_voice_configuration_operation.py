"""Copied worker operation; storage/engine dependencies are explicit and injectable."""
from __future__ import annotations
from dataclasses import dataclass, field
import time
from .qindaqt_voice_configuration_storage import OPERATION_SECONDS
from .qindaqt_voice_configuration_wire import Operation, valid_key

@dataclass
class Prepared:
    key: str | None = field(default=None, repr=False)
    engine: object | None = field(default=None, repr=False)
    saved: bool = False
    reason: str = "ok"

def prepare(config, operation, key, *, load, save, build):
    saved = False
    deadline = time.monotonic() + OPERATION_SECONDS
    try:
        if operation == Operation.SAVE_ELEVENLABS_KEY:
            if not valid_key(key):
                return Prepared(reason="invalid_key")
            if not save(key, deadline=deadline):
                return Prepared(reason="keyring_unavailable")
            saved = True
        loaded = load(allow_prompt=True, deadline=deadline)
        if not valid_key(loaded):
            return Prepared(saved=saved, reason="saved_reload_unconfirmed" if saved else "credential_unavailable")
        config.secret_api_key = loaded
        # Reloading a key must not load an unrelated local model or change the
        # user's provider selection. ElevenLabs construction does no API I/O.
        engine = build(config) if config.stt_provider == "elevenlabs" else None
        return Prepared(loaded, engine, saved)
    except Exception:
        return Prepared(saved=saved, reason="saved_reload_unconfirmed" if saved else "reload_failed")
    finally:
        key = None
