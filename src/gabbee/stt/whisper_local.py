from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
import importlib.util
import os
from pathlib import Path

from ..config import DEFAULT_WHISPER_LOCAL_MODEL, AppConfig
from ..models import TranscriptionResult


_ROCM_DEVICE_ALIASES = {
    "amd",
    "hip",
    "rocm",
    "rx5700xt",
    "rx-5700-xt",
    "rx_5700_xt",
}

# CTranslate2 Whisper models live below every XDG data directory as
# faster-whisper/<size name>/, e.g. /usr/share/faster-whisper/distil-small.en,
# which is where app-accessibility/faster-whisper-models installs them. A
# copy under $XDG_DATA_HOME shadows the system's.
MODEL_SUBDIR = "faster-whisper"

# "auto" is Gabbee's; "default" is CTranslate2's, and on a CPU it widens the
# float16 models everyone publishes to float32 -- a third slower than int8
# for no difference a dictation can hear. Older settings files persisted
# "default" without anyone choosing it, so both mean "pick for the device".
_AUTO_COMPUTE_TYPES = frozenset({"", "auto", "default"})
_GPU_COMPUTE_TYPES = frozenset({"float16", "bfloat16", "int8_float16", "int8_bfloat16"})


def _resolve_faster_whisper_device(device: str) -> str:
    normalized = (device or "cpu").strip().lower()
    if normalized in _ROCM_DEVICE_ALIASES:
        return "cuda"
    return normalized


def _resolve_compute_type(compute_type: str, device: str) -> str:
    normalized = (compute_type or "").strip().lower()
    if normalized in _AUTO_COMPUTE_TYPES:
        return "int8" if device == "cpu" else "default"
    return normalized


def _fallback_compute_type(compute_type: str, device: str) -> str:
    # A type chosen for the GPU that just failed is the wrong one for the CPU
    # that replaces it.
    if device == "cpu" and compute_type.strip().lower() in _AUTO_COMPUTE_TYPES | _GPU_COMPUTE_TYPES:
        return "int8"
    return compute_type


def physical_core_count() -> int:
    """Cores, not hardware threads: what Whisper's encoder scales with."""

    cores: set[tuple[str, str]] = set()
    for topology in Path("/sys/devices/system/cpu").glob("cpu[0-9]*/topology"):
        try:
            cores.add(
                (
                    (topology / "physical_package_id").read_text().strip(),
                    (topology / "core_id").read_text().strip(),
                )
            )
        except OSError:
            continue
    if cores:
        return len(cores)
    return max(1, (os.cpu_count() or 2) // 2)


def model_search_dirs() -> list[Path]:
    data_home = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    data_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    return [Path(entry) / MODEL_SUBDIR for entry in (data_home, *data_dirs.split(":")) if entry]


def _is_model_dir(path: Path) -> bool:
    return (path / "model.bin").is_file() and (path / "config.json").is_file()


def installed_models() -> dict[str, Path]:
    """Every model on disk, by name; the first data directory wins."""

    found: dict[str, Path] = {}
    for base in model_search_dirs():
        try:
            entries = sorted(base.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.name not in found and _is_model_dir(entry):
                found[entry.name] = entry
    return found


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    # A model directory, or -- only when downloads are allowed -- a name
    # faster-whisper resolves through the Hugging Face hub.
    source: str
    name: str
    local_files_only: bool
    note: str = ""


def resolve_model(
    requested: str,
    *,
    allow_download: bool = False,
    cache_lookup: Callable[[str], str | None] | None = None,
) -> ResolvedModel:
    """Map the configured model to something that loads without a network.

    Order: an explicit model directory; a model installed under an XDG data
    directory; the Hugging Face cache (read without network access); a
    download, only if allowed; otherwise the distribution's installed model
    stands in, so a stale setting cannot switch offline dictation off.
    """

    requested = (requested or "").strip() or DEFAULT_WHISPER_LOCAL_MODEL
    explicit = Path(requested).expanduser()
    if _is_model_dir(explicit):
        return ResolvedModel(str(explicit), explicit.name, True)
    installed = installed_models()
    if requested in installed:
        return ResolvedModel(str(installed[requested]), requested, True)
    if allow_download:
        return ResolvedModel(requested, requested, False)
    cached = cache_lookup(requested) if cache_lookup is not None else None
    if cached:
        return ResolvedModel(cached, requested, True)
    if DEFAULT_WHISPER_LOCAL_MODEL in installed:
        substitute = DEFAULT_WHISPER_LOCAL_MODEL
    else:
        substitute = next(iter(installed), "")
    if not substitute:
        searched = ", ".join(str(path) for path in model_search_dirs())
        raise RuntimeError(
            f"No local Whisper model is installed (looked for {requested!r} in {searched}). "
            "Install app-accessibility/faster-whisper-models, point "
            "GABBEE_WHISPER_LOCAL_MODEL at a model directory, or set "
            "GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD=true."
        )
    return ResolvedModel(
        str(installed[substitute]),
        substitute,
        True,
        note=f"{requested} is not installed; using {substitute}",
    )


def whisper_local_available(config) -> bool:
    """Whether whisper_local would load now, answered without importing it."""

    try:
        if importlib.util.find_spec("faster_whisper") is None:
            return False
    except (ImportError, ValueError):
        return False
    if getattr(config, "whisper_local_allow_download", False):
        return True
    requested = str(getattr(config, "whisper_local_model", "") or "")
    return bool(requested and _is_model_dir(Path(requested).expanduser())) or bool(installed_models())


def _hugging_face_cache_lookup(name: str) -> str | None:
    try:
        from faster_whisper.utils import download_model

        return download_model(name, local_files_only=True)
    except Exception:
        return None


class WhisperLocalSpeechToText:
    provider_name = "whisper_local"

    def __init__(self, config: AppConfig) -> None:
        allow_download = bool(getattr(config, "whisper_local_allow_download", False))
        self.requested_model = config.whisper_local_model
        self.requested_device = (config.whisper_local_device or "cpu").strip().lower()
        self.device = _resolve_faster_whisper_device(self.requested_device)
        self.compute_type = _resolve_compute_type(config.whisper_local_compute_type, self.device)
        self.cpu_threads = max(0, int(getattr(config, "whisper_local_cpu_threads", 0) or 0)) or physical_core_count()
        self.beam_size = max(1, int(getattr(config, "whisper_local_beam_size", 5) or 5))
        self.language_code = config.language_code
        self.fallback_reason = ""

        if self.requested_device in _ROCM_DEVICE_ALIASES:
            rocm_gfx_version = config.whisper_local_rocm_gfx_version or "10.3.0"
            os.environ.setdefault("HSA_OVERRIDE_GFX_VERSION", rocm_gfx_version)

        if not allow_download:
            # AGENT-GUARD: huggingface_hub reads this once, when it is first
            # imported -- which is the import below. It makes "offline" a
            # guarantee rather than a consequence of local_files_only.
            os.environ.setdefault("HF_HUB_OFFLINE", "1")

        try:
            from faster_whisper import WhisperModel
        except Exception as exc:  # pragma: no cover - optional dependency path
            raise RuntimeError(
                "whisper_local provider requires faster-whisper. Install with `pip install -e .[whisper_local]` or `pip install faster-whisper`."
            ) from exc

        resolved = resolve_model(
            self.requested_model,
            allow_download=allow_download,
            cache_lookup=_hugging_face_cache_lookup,
        )
        self.model_name = resolved.name
        self.model_source = resolved.source
        self.model_note = resolved.note

        def load(device: str, compute_type: str):
            return WhisperModel(
                resolved.source,
                device=device,
                compute_type=compute_type,
                cpu_threads=self.cpu_threads,
                local_files_only=resolved.local_files_only,
            )

        try:
            self._model = load(self.device, self.compute_type)
        except Exception as exc:
            fallback_device = _resolve_faster_whisper_device(config.whisper_local_fallback_device)
            if not fallback_device or fallback_device == self.device:
                raise
            fallback_compute_type = _fallback_compute_type(self.compute_type, fallback_device)
            self._model = load(fallback_device, fallback_compute_type)
            self.fallback_reason = f"{self.requested_device} initialization failed: {exc}"
            self.device = fallback_device
            self.compute_type = fallback_compute_type

    def transcribe(self, audio_path: Path) -> TranscriptionResult:
        segments, _ = self._model.transcribe(
            str(audio_path),
            language=self.language_code or None,
            beam_size=self.beam_size,
            # One push-to-talk utterance is one short segment: conditioning on
            # earlier text only carries a mistake forward, and timestamp
            # tokens are decode steps nobody reads. The VAD filter needs
            # onnxruntime, which the distribution does not install.
            condition_on_previous_text=False,
            without_timestamps=True,
            vad_filter=False,
        )
        text_parts: list[str] = []
        for segment in segments:
            text = (segment.text or "").strip()
            if text:
                text_parts.append(text)
        text = " ".join(text_parts).strip()
        if not text:
            raise RuntimeError("Whisper local returned an empty transcript.")
        return TranscriptionResult(
            text=text,
            provider=self.provider_name,
            language_code=self.language_code,
        )
