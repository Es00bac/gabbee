"""Copied worker operation; storage/engine dependencies are explicit and injectable."""
from __future__ import annotations
from dataclasses import dataclass, field
from .qindaqt_voice_configuration_wire import Operation, valid_key

@dataclass
class Prepared:
    key: str | None = field(default=None, repr=False)
    engine: object | None = field(default=None, repr=False)
    saved: bool = False
    reason: str = "ok"

def prepare(config, operation, key, *, load, save, build):
    saved = False
    try:
        if operation == Operation.SAVE_ELEVENLABS_KEY:
            if not valid_key(key):
                return Prepared(reason="invalid_key")
            if not save(key):
                return Prepared(reason="keyring_unavailable")
            saved = True
        loaded = load(allow_prompt=True)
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
