from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import os

from dotenv import dotenv_values, load_dotenv

from .app_paths import AppPaths, default_paths


# AGENT-NOTE: chosen by measurement, CPU only, on a Ryzen 9 3900X and a
# Ryzen 7 5825U: the most accurate model that still finalizes a 5-8 s
# utterance in under two seconds (about 1.0 s and 1.7 s). large-v3-turbo
# was the most accurate but took 5.5-7 s, because Whisper always encodes a
# padded 30 s window. It is also what the distribution installs; the README
# has the measurements.
DEFAULT_WHISPER_LOCAL_MODEL = "distil-small.en"


@dataclass(slots=True)
class AppConfig:
    paths: AppPaths
    env_file: Path
    env_values: dict[str, str] = field(repr=False)
    stt_provider: str
    language_code: str
    elevenlabs_model_id: str
    elevenlabs_base_url: str
    audio_source: str | None
    sample_rate: int
    fallback_sink: str
    ui_title: str
    # AGENT-NOTE: media Back and Stop are the two transport keys that are
    # almost never bound to anything -- Play/Pause/Forward stay free for the
    # music player they belong to. They are Qt key-sequence spellings, which
    # is what QKeySequenceEdit round-trips; normalize_portal_trigger() maps
    # them to the XKB keysym names the portal wants.
    toggle_shortcut: str = "Media Previous"
    command_shortcut: str = "Media Stop"
    whisper_local_model: str = DEFAULT_WHISPER_LOCAL_MODEL
    whisper_local_device: str = "cpu"
    # "auto" -- and "default", which is what older settings files persisted
    # -- is int8 on a CPU and the model's own precision on a GPU.
    whisper_local_compute_type: str = "auto"
    whisper_local_rocm_gfx_version: str = ""
    whisper_local_fallback_device: str = "cpu"
    # 0 is one thread per physical core. SMT siblings made the encoder slower
    # on both machines this was measured on, and so did faster-whisper's own
    # default of four.
    whisper_local_cpu_threads: int = 0
    whisper_local_beam_size: int = 5
    # AGENT-GUARD: offline-first. A model that is not on disk is never fetched
    # unless this is switched on; see stt.whisper_local.resolve_model.
    whisper_local_allow_download: bool = False
    # Tried when the configured provider fails outright -- no network, no
    # credit, no key. "none" restores the old behaviour, where the recording
    # is only retained for Retry.
    stt_fallback_provider: str = "whisper_local"
    gemini_api_key: str | None = None
    gemini_model: str = "gemini-2.5-flash"
    vertex_project: str | None = None
    vertex_location: str = "us-central1"
    keyword_map: dict[str, str] = field(default_factory=dict)
    elevenlabs_realtime_model_id: str = "scribe_v2_realtime"
    elevenlabs_realtime_enabled: bool = True
    elevenlabs_keyterms_enabled: bool = False
    elevenlabs_entity_detection: list[str] = field(default_factory=list)
    secret_api_key: str | None = field(default=None, repr=False)
    # AGENT-GUARD: off unless the user opts in. When on, a spoken command the
    # offline grammar does not know is sent, with the titles of the open
    # windows, to the provider below. See docs/voice-assistant.md.
    assistant_enabled: bool = False
    assistant_provider: str = "codex"  # "codex", "anthropic" or "none"
    assistant_codex_model: str = "gpt-5.6-luna"
    assistant_codex_effort: str = "low"
    assistant_anthropic_model: str = "claude-haiku-5-5"
    assistant_timeout: float = 14.0
    assistant_notify: str = "all"  # "all", "failures" or "none"

    def env(self, name: str, default: str | None = None) -> str | None:
        return self.env_values.get(name, default)

    def save(self, updates: dict[str, str] | None = None) -> None:
        if updates:
            self.env_values.update(updates)
            # Update attributes as well
            if "GABBEE_STT_PROVIDER" in updates:
                self.stt_provider = updates["GABBEE_STT_PROVIDER"]
            if "GABBEE_TOGGLE_SHORTCUT" in updates:
                self.toggle_shortcut = updates["GABBEE_TOGGLE_SHORTCUT"]
            if "GABBEE_COMMAND_SHORTCUT" in updates:
                self.command_shortcut = updates["GABBEE_COMMAND_SHORTCUT"]
            if "GABBEE_WHISPER_LOCAL_MODEL" in updates:
                self.whisper_local_model = updates["GABBEE_WHISPER_LOCAL_MODEL"]
            if "GABBEE_WHISPER_LOCAL_DEVICE" in updates:
                self.whisper_local_device = updates["GABBEE_WHISPER_LOCAL_DEVICE"]
            if "GABBEE_WHISPER_LOCAL_COMPUTE_TYPE" in updates:
                self.whisper_local_compute_type = updates["GABBEE_WHISPER_LOCAL_COMPUTE_TYPE"]
            if "GABBEE_WHISPER_LOCAL_ROCM_GFX_VERSION" in updates:
                self.whisper_local_rocm_gfx_version = updates["GABBEE_WHISPER_LOCAL_ROCM_GFX_VERSION"]
            if "GABBEE_WHISPER_LOCAL_FALLBACK_DEVICE" in updates:
                self.whisper_local_fallback_device = updates["GABBEE_WHISPER_LOCAL_FALLBACK_DEVICE"]
            if "GABBEE_WHISPER_LOCAL_CPU_THREADS" in updates:
                self.whisper_local_cpu_threads = _get_int(updates, "GABBEE_WHISPER_LOCAL_CPU_THREADS", 0)
            if "GABBEE_WHISPER_LOCAL_BEAM_SIZE" in updates:
                self.whisper_local_beam_size = _get_int(updates, "GABBEE_WHISPER_LOCAL_BEAM_SIZE", 5)
            if "GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD" in updates:
                self.whisper_local_allow_download = _get_bool(updates, "GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD", False)
            if "GABBEE_STT_FALLBACK_PROVIDER" in updates:
                self.stt_fallback_provider = updates["GABBEE_STT_FALLBACK_PROVIDER"].strip().lower()
            if "GABBEE_SAMPLE_RATE" in updates:
                self.sample_rate = int(updates["GABBEE_SAMPLE_RATE"])
            if "GABBEE_ELEVENLABS_REALTIME_MODEL_ID" in updates:
                self.elevenlabs_realtime_model_id = updates["GABBEE_ELEVENLABS_REALTIME_MODEL_ID"]
            if "GABBEE_ELEVENLABS_REALTIME_ENABLED" in updates:
                self.elevenlabs_realtime_enabled = updates["GABBEE_ELEVENLABS_REALTIME_ENABLED"].lower() in {"1", "true", "yes", "on"}
            if "GABBEE_ELEVENLABS_KEYTERMS_ENABLED" in updates:
                self.elevenlabs_keyterms_enabled = updates["GABBEE_ELEVENLABS_KEYTERMS_ENABLED"].lower() in {"1", "true", "yes", "on"}
            if "GABBEE_ELEVENLABS_ENTITY_DETECTION" in updates:
                self.elevenlabs_entity_detection = [
                    item.strip() for item in updates["GABBEE_ELEVENLABS_ENTITY_DETECTION"].split(",") if item.strip()
                ]
            if "GABBEE_ASSISTANT" in updates:
                self.assistant_enabled = _get_bool(updates, "GABBEE_ASSISTANT", False)
            if "GABBEE_ASSISTANT_PROVIDER" in updates:
                self.assistant_provider = updates["GABBEE_ASSISTANT_PROVIDER"].strip().lower() or "codex"
            if "GABBEE_ASSISTANT_CODEX_MODEL" in updates:
                self.assistant_codex_model = updates["GABBEE_ASSISTANT_CODEX_MODEL"].strip()
            if "GABBEE_ASSISTANT_ANTHROPIC_MODEL" in updates:
                self.assistant_anthropic_model = updates["GABBEE_ASSISTANT_ANTHROPIC_MODEL"].strip()
            if "GEMINI_API_KEY" in updates:
                self.gemini_api_key = updates["GEMINI_API_KEY"]
            if "GABBEE_GEMINI_MODEL" in updates:
                self.gemini_model = updates["GABBEE_GEMINI_MODEL"]
            if "GABBEE_VERTEX_PROJECT" in updates:
                self.vertex_project = updates["GABBEE_VERTEX_PROJECT"] or None
            if "GABBEE_VERTEX_LOCATION" in updates:
                self.vertex_location = updates["GABBEE_VERTEX_LOCATION"] or "us-central1"

        content = []
        # Filter out system env vars, only save what we manage
        keys_to_save = [
            "ELEVENLABS_API_KEY",
            "GABBEE_STT_PROVIDER",
            "GABBEE_LANGUAGE_CODE",
            "GABBEE_ELEVENLABS_MODEL_ID",
            "GABBEE_ELEVENLABS_REALTIME_MODEL_ID",
            "GABBEE_ELEVENLABS_REALTIME_ENABLED",
            "GABBEE_ELEVENLABS_KEYTERMS_ENABLED",
            "GABBEE_ELEVENLABS_ENTITY_DETECTION",
            "GABBEE_ELEVENLABS_BASE_URL",
            "GABBEE_GEMINI_MODEL",
            "GABBEE_VERTEX_PROJECT",
            "GABBEE_VERTEX_LOCATION",
            "GABBEE_AUDIO_SOURCE",
            "GABBEE_SAMPLE_RATE",
            "GABBEE_FALLBACK_SINK",
            "GABBEE_UI_TITLE",
            "GABBEE_TOGGLE_SHORTCUT",
            "GABBEE_COMMAND_SHORTCUT",
            "GABBEE_WHISPER_LOCAL_MODEL",
            "GABBEE_WHISPER_LOCAL_DEVICE",
            "GABBEE_WHISPER_LOCAL_COMPUTE_TYPE",
            "GABBEE_WHISPER_LOCAL_ROCM_GFX_VERSION",
            "GABBEE_WHISPER_LOCAL_FALLBACK_DEVICE",
            "GABBEE_WHISPER_LOCAL_CPU_THREADS",
            "GABBEE_WHISPER_LOCAL_BEAM_SIZE",
            "GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD",
            "GABBEE_STT_FALLBACK_PROVIDER",
            "GABBEE_KEYWORDS",
        ]
        for key in keys_to_save:
            value = self.env_values.get(key)
            if value is not None:
                if "\n" in value or "\r" in value:
                    raise ValueError(f"Configuration value {key} cannot contain a newline.")
                content.append(f"{key}={value}")
        
        # Add keywords if they exist and aren't in env_values as string already
        if self.keyword_map and (updates is None or "GABBEE_KEYWORDS" not in updates):
            kw_str = ",".join([f"{k}:{v}" for k, v in self.keyword_map.items()])
            # Check if GABBEE_KEYWORDS is already in content, if so replace it
            found = False
            for i, line in enumerate(content):
                if line.startswith("GABBEE_KEYWORDS="):
                    content[i] = f"GABBEE_KEYWORDS={kw_str}"
                    found = True
                    break
            if not found:
                content.append(f"GABBEE_KEYWORDS={kw_str}")

        self.env_file.write_text("\n".join(content) + "\n")

    def elevenlabs_api_key(self) -> str | None:
        # An explicit process or legacy env-file value is an intentional
        # override (and keeps headless deployments/tests deterministic).  The
        # wallet remains the preferred *storage* for keys entered in Gabbee's
        # UI, and supplies the value only when no explicit configuration is
        # present.
        return self.env("ELEVENLABS_API_KEY") or self.secret_api_key

    def provider_label(self) -> str:
        return {
            "elevenlabs": "ElevenLabs",
            "gemini": "Gemini (Vertex)",
            "mock": "Mock",
            "whisper_local": "Whisper (local)",
        }.get(self.stt_provider, self.stt_provider)


def _env_lookup(env_values: dict[str, str], name: str) -> str | None:
    return env_values.get(name)


def _get_str(env_values: dict[str, str], name: str, default: str) -> str:
    value = (_env_lookup(env_values, name) or "").strip()
    return value or default


def _get_optional_str(env_values: dict[str, str], name: str) -> str | None:
    value = (_env_lookup(env_values, name) or "").strip()
    return value or None


def _get_int(env_values: dict[str, str], name: str, default: int) -> int:
    raw = (_env_lookup(env_values, name) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _get_bool(env_values: dict[str, str], name: str, default: bool) -> bool:
    raw = (_env_lookup(env_values, name) or "").strip().lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    return default


def _get_csv(env_values: dict[str, str], name: str) -> list[str]:
    return [item.strip() for item in (_env_lookup(env_values, name) or "").split(",") if item.strip()]


def load_config(paths: AppPaths | None = None) -> AppConfig:
    paths = paths or default_paths()
    paths.ensure()

    env_file = paths.env_file
    env_values: dict[str, str] = {}
    if env_file.exists():
        load_dotenv(env_file, override=False)
        env_values = {
            key: value
            for key, value in dotenv_values(env_file).items()
            if value is not None
        }

    merged_env = dict(env_values)
    merged_env.update(os.environ)

    kw_raw = _get_str(merged_env, "GABBEE_KEYWORDS", "")
    keyword_map = {}
    if kw_raw:
        for pair in kw_raw.split(","):
            if ":" in pair:
                k, v = pair.split(":", 1)
                keyword_map[k.strip()] = v.strip()

    secret_api_key = None
    try:
        from .secret_store import load_api_key

        secret_api_key = load_api_key()
    except Exception:
        # Locked/unavailable wallets must not prevent startup; legacy .env
        # remains fully supported.
        secret_api_key = None

    # AGENT-GUARD: a QindaQt login can start Voice1 before PAM finishes
    # unlocking Secret Service. Never turn a real dictation hotkey into the
    # mock provider merely because the ElevenLabs key is briefly unavailable.
    default_provider = ("whisper_local" if
                        os.environ.get("XDG_CURRENT_DESKTOP", "").casefold() == "qindaqt"
                        else "mock")
    if secret_api_key or _env_lookup(merged_env, "ELEVENLABS_API_KEY"):
        default_provider = "elevenlabs"
    if _env_lookup(merged_env, "GABBEE_VERTEX_PROJECT"):
        default_provider = "gemini"

    return AppConfig(
        paths=paths,
        env_file=env_file,
        env_values=merged_env,
        stt_provider=_get_str(merged_env, "GABBEE_STT_PROVIDER", default_provider).lower(),
        language_code=_get_str(merged_env, "GABBEE_LANGUAGE_CODE", "en"),
        elevenlabs_model_id=_get_str(merged_env, "GABBEE_ELEVENLABS_MODEL_ID", "scribe_v2"),
        elevenlabs_realtime_model_id=_get_str(
            merged_env, "GABBEE_ELEVENLABS_REALTIME_MODEL_ID", "scribe_v2_realtime"
        ),
        elevenlabs_realtime_enabled=_get_bool(merged_env, "GABBEE_ELEVENLABS_REALTIME_ENABLED", True),
        elevenlabs_keyterms_enabled=_get_bool(merged_env, "GABBEE_ELEVENLABS_KEYTERMS_ENABLED", False),
        elevenlabs_entity_detection=_get_csv(merged_env, "GABBEE_ELEVENLABS_ENTITY_DETECTION"),
        secret_api_key=secret_api_key,
        elevenlabs_base_url=_get_str(merged_env, "GABBEE_ELEVENLABS_BASE_URL", "https://api.elevenlabs.io/v1"),
        gemini_api_key=_get_optional_str(merged_env, "GEMINI_API_KEY"),
        gemini_model=_get_str(merged_env, "GABBEE_GEMINI_MODEL", "gemini-2.5-flash"),
        vertex_project=(
            _get_optional_str(merged_env, "GABBEE_VERTEX_PROJECT")
            or _get_optional_str(merged_env, "GOOGLE_CLOUD_PROJECT")
            or _get_optional_str(merged_env, "GCLOUD_PROJECT")
            or _get_optional_str(merged_env, "CLOUDSDK_CORE_PROJECT")
        ),
        vertex_location=_get_str(merged_env, "GABBEE_VERTEX_LOCATION", "us-central1"),
        audio_source=_get_optional_str(merged_env, "GABBEE_AUDIO_SOURCE"),
        sample_rate=_get_int(merged_env, "GABBEE_SAMPLE_RATE", 16000),
        # AGENT-NOTE: no clipboard mirror by default. "clipboard" copies every
        # dictation to the clipboard on top of whatever route actually
        # delivered it, so it silently clobbers whatever the user had copied,
        # and a successful input-method delivery is indistinguishable from a
        # failed one. Set GABBEE_FALLBACK_SINK=clipboard to get it back.
        fallback_sink=_get_str(merged_env, "GABBEE_FALLBACK_SINK", "none"),
        ui_title=_get_str(merged_env, "GABBEE_UI_TITLE", "Gabbee"),
        toggle_shortcut=_get_str(merged_env, "GABBEE_TOGGLE_SHORTCUT",
                                 "Media Previous"),
        command_shortcut=_get_str(merged_env, "GABBEE_COMMAND_SHORTCUT",
                                  "Media Stop"),
        whisper_local_model=_get_str(merged_env, "GABBEE_WHISPER_LOCAL_MODEL", DEFAULT_WHISPER_LOCAL_MODEL),
        whisper_local_device=_get_str(merged_env, "GABBEE_WHISPER_LOCAL_DEVICE", "cpu").lower(),
        whisper_local_compute_type=_get_str(merged_env, "GABBEE_WHISPER_LOCAL_COMPUTE_TYPE", "auto"),
        whisper_local_rocm_gfx_version=_get_str(merged_env, "GABBEE_WHISPER_LOCAL_ROCM_GFX_VERSION", ""),
        whisper_local_fallback_device=_get_str(merged_env, "GABBEE_WHISPER_LOCAL_FALLBACK_DEVICE", "cpu").lower(),
        whisper_local_cpu_threads=_get_int(merged_env, "GABBEE_WHISPER_LOCAL_CPU_THREADS", 0),
        whisper_local_beam_size=_get_int(merged_env, "GABBEE_WHISPER_LOCAL_BEAM_SIZE", 5),
        whisper_local_allow_download=_get_bool(merged_env, "GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD", False),
        stt_fallback_provider=_get_str(merged_env, "GABBEE_STT_FALLBACK_PROVIDER", "whisper_local").lower(),
        keyword_map=keyword_map,
        assistant_enabled=_get_bool(merged_env, "GABBEE_ASSISTANT", False),
        assistant_provider=_get_str(merged_env, "GABBEE_ASSISTANT_PROVIDER", "codex").lower(),
        assistant_codex_model=_get_str(merged_env, "GABBEE_ASSISTANT_CODEX_MODEL", "gpt-5.6-luna"),
        assistant_codex_effort=_get_str(merged_env, "GABBEE_ASSISTANT_CODEX_EFFORT", "low").lower(),
        assistant_anthropic_model=_get_str(merged_env, "GABBEE_ASSISTANT_ANTHROPIC_MODEL", "claude-haiku-5-5"),
        assistant_timeout=float(_get_int(merged_env, "GABBEE_ASSISTANT_TIMEOUT", 14)),
        assistant_notify=_get_str(merged_env, "GABBEE_ASSISTANT_NOTIFY", "all").lower(),
    )
