from __future__ import annotations

import os
from itertools import islice


SERVICE_NAME = "Gabbee"
ACCOUNT = "elevenlabs-api-key"
ATTRIBUTES = {"application": "gabbee", "provider": "elevenlabs", "kind": "api-key"}


def _collection(*, allow_prompt: bool = False, deadline=None):
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return None
    connection = None
    try:
        import secretstorage
        from .qindaqt_voice_configuration_storage import open_bounded_connection

        connection = open_bounded_connection(deadline=deadline)
        # Passive startup must not call get_default_collection: that helper
        # creates a missing default collection and can display a prompt.
        collection = (secretstorage.get_default_collection(connection) if allow_prompt
                      else secretstorage.Collection(connection))
        if collection.is_locked():
            # AGENT-GUARD: startup discovery must never force an unlock prompt.
            # Explicit Save/Reload may delegate to Secret Service's native UI.
            # SecretStorage3.5 returns DISMISSED bool, not an (unlocked, prompted)
            # tuple: False is success and lock readback remains authoritative.
            if not allow_prompt:
                connection.close()
                return None
            dismissed = collection.unlock(timeout=connection.remaining())
            if dismissed or collection.is_locked():
                connection.close()
                return None
        return collection
    except Exception:
        if connection is not None:
            connection.close()
        return None


def _close_collection(collection) -> None:
    if collection is not None:
        collection.connection.close()


def load_api_key(*, allow_prompt: bool = False, deadline=None) -> str | None:
    """Read a new-style key from Secret Service without touching legacy .env."""

    collection = _collection(allow_prompt=allow_prompt, deadline=deadline)
    if collection is None:
        return None
    try:
        items = list(islice(collection.search_items(ATTRIBUTES), 2))
        # Duplicate matching items cannot establish one authoritative key.
        if len(items) != 1:
            return None
        for item in items:
            if item.is_locked():
                continue
            secret = item.get_secret().decode("utf-8").strip()
            if secret:
                return secret
    except Exception:
        return None
    finally:
        _close_collection(collection)
    return None


def save_api_key(api_key: str, *, deadline=None) -> bool:
    """Save a key to KDE Wallet/Secret Service, replacing Gabbee's prior item."""

    api_key = api_key.strip()
    if not api_key:
        raise ValueError("API key cannot be empty.")
    collection = _collection(allow_prompt=True, deadline=deadline)
    if collection is None:
        return False
    try:
        collection.create_item(
            f"{SERVICE_NAME}: {ACCOUNT}",
            ATTRIBUTES,
            api_key.encode("utf-8"),
            replace=True,
        )
    except Exception:
        return False
    finally:
        _close_collection(collection)
    return True


def load_provider_key(provider: str) -> str | None:
    """Passive read of another provider's key (never prompts, never creates).

    Items carry ``application=gabbee``, ``kind=api-key`` and the provider
    name, e.g. ``secret-tool store --label='Gabbee: anthropic'
    application gabbee provider anthropic kind api-key``.
    """

    collection = _collection(allow_prompt=False)
    if collection is None:
        return None
    try:
        attributes = {"application": "gabbee", "provider": provider, "kind": "api-key"}
        items = list(islice(collection.search_items(attributes), 2))
        if len(items) != 1 or items[0].is_locked():
            return None
        return items[0].get_secret().decode("utf-8").strip() or None
    except Exception:
        return None
    finally:
        _close_collection(collection)
