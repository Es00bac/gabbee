"""Optional VoiceConfiguration1 values; no secrets in exported results.

AGENT-CONTRACT: ADR0364 in QindaQt specifies this optional extension. Voice1
stays unchanged. In particular, credentialCached means an in-memory credential
was loaded, not that current Secret Service storage has been inspected.
"""
from __future__ import annotations
from dataclasses import dataclass
from enum import IntEnum

INTERFACE_NAME = "org.qindaqt.VoiceConfiguration1"
OBJECT_PATH = "/org/qindaqt/VoiceConfiguration1"
SCHEMA_VERSION = 1
MAX_KEY_BYTES = 512
MAX_IDENTIFIER_BYTES = 64
UINT64_MAX = (1 << 64) - 1
CODES = frozenset({"ready", "reload_required", "busy", "ok", "uncertain", "timeout",
    "invalid_key", "malformed_request", "revision_stale", "keyring_unavailable",
    "credential_unavailable", "saved_reload_unconfirmed", "reload_failed"})

class Operation(IntEnum):
    SAVE_ELEVENLABS_KEY = 0
    RELOAD_CREDENTIALS = 1

class Status(IntEnum):
    SUCCEEDED = 0
    REJECTED = 1
    FAILED = 2
    UNCERTAIN = 3
    BUSY = 4
    CONFLICT = 5

def valid_key(value: object) -> bool:
    # Never include value in a diagnostic, exception, repr or snapshot.
    return (isinstance(value, str) and 0 < len(value) <= MAX_KEY_BYTES
            and all(33 <= ord(char) <= 126 for char in value))

def valid_identity(value: object) -> bool:
    return type(value) is int and 0 < value <= UINT64_MAX

def identifier(value: object) -> str:
    if (not isinstance(value, str) or not value
            or len(value.encode("utf-8")) > MAX_IDENTIFIER_BYTES
            or any(not (char.isascii() and (char.isalnum() or char in "_-")) for char in value)):
        raise ValueError("Invalid configuration identifier")
    return value

@dataclass(frozen=True)
class ConfigurationSnapshot:
    configured_provider: str
    effective_provider: str
    credential_source: str
    status_code: str
    fallback_active: bool
    credential_cached: bool
    environment_override: bool
    can_configure: bool

    def payload(self, revision: int) -> dict[str, object]:
        if not valid_identity(revision):
            raise ValueError("Invalid configuration revision")
        if self.credential_source not in {"none", "secret-service", "environment", "unresolved"}:
            raise ValueError("Invalid credential source")
        if self.status_code not in CODES:
            raise ValueError("Invalid configuration status")
        fields = (self.fallback_active, self.credential_cached,
                  self.environment_override, self.can_configure)
        if any(type(value) is not bool for value in fields):
            raise ValueError("Invalid configuration flags")
        return {
            "schemaVersion": SCHEMA_VERSION, "revision": revision,
            "configuredProvider": identifier(self.configured_provider),
            "effectiveProvider": identifier(self.effective_provider),
            "credentialSource": self.credential_source,
            "statusCode": identifier(self.status_code),
            "fallbackActive": self.fallback_active,
            "credentialCached": self.credential_cached,
            "environmentOverride": self.environment_override,
            "canConfigure": self.can_configure,
        }

def result(request_id: int, revision: int, operation: Operation,
           status: Status, reason: str) -> dict[str, object]:
    if reason not in CODES:
        raise ValueError("Invalid configuration reason")
    if not valid_identity(request_id) or not valid_identity(revision):
        raise ValueError("Invalid configuration result identity")
    return {"schemaVersion": SCHEMA_VERSION, "requestId": request_id,
            "revision": revision, "operation": int(operation), "status": int(status),
            "reasonCode": identifier(reason)}
