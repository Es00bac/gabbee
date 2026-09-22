from __future__ import annotations

from pathlib import Path
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gabbee.app_paths import AppPaths
from gabbee.config import load_config
from gabbee.qindaqt_voice_wire import build_provider_inventory
from gabbee.stt import whisper_local
from gabbee.stt.whisper_local import (
    WhisperLocalSpeechToText,
    installed_models,
    resolve_model,
    whisper_local_available,
)


def make_model(root: Path, name: str) -> Path:
    model = root / "share" / "faster-whisper" / name
    model.mkdir(parents=True)
    (model / "model.bin").write_bytes(b"weights")
    (model / "config.json").write_text("{}")
    return model


def data_env(root: Path) -> dict[str, str]:
    return {
        "XDG_DATA_HOME": str(root / "home-share"),
        "XDG_DATA_DIRS": str(root / "share"),
    }


def load_env_config(root: Path, lines: list[str]):
    env_file = root / ".env"
    env_file.write_text("\n".join(lines), encoding="utf-8")
    paths = AppPaths(
        config_dir=root / "config",
        state_dir=root / "state",
        cache_dir=root / "cache",
        runtime_dir=root / "runtime",
    )
    with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
        return load_config(paths)


class FakeSegment:
    def __init__(self, text: str) -> None:
        self.text = text


def fake_faster_whisper(calls: list[dict], *, fail_devices=(), text=" hello offline world "):
    class FakeWhisperModel:
        def __init__(self, model_name: str, **kwargs) -> None:
            calls.append({"model_name": model_name, **kwargs})
            if kwargs.get("device") in fail_devices:
                raise RuntimeError("GPU unavailable")
            self.transcribe_calls: list[dict] = []

        def transcribe(self, audio, **kwargs):
            self.transcribe_calls.append({"audio": audio, **kwargs})
            return iter([FakeSegment(text)] if text else []), None

    return types.SimpleNamespace(WhisperModel=FakeWhisperModel)


class WhisperLocalTests(unittest.TestCase):
    def test_rocm_device_sets_hsa_override_and_falls_back_to_cpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = make_model(root, "tiny")
            config = load_env_config(
                root,
                [
                    "GABBEE_STT_PROVIDER=whisper_local",
                    "GABBEE_WHISPER_LOCAL_MODEL=tiny",
                    "GABBEE_WHISPER_LOCAL_DEVICE=rocm",
                    "GABBEE_WHISPER_LOCAL_COMPUTE_TYPE=float16",
                    "GABBEE_WHISPER_LOCAL_ROCM_GFX_VERSION=10.3.0",
                    "GABBEE_WHISPER_LOCAL_FALLBACK_DEVICE=cpu",
                ],
            )
            calls: list[dict] = []
            fake_module = fake_faster_whisper(calls, fail_devices={"cuda"})
            with patch.dict(sys.modules, {"faster_whisper": fake_module}), patch.dict(
                os.environ, data_env(root), clear=True
            ):
                provider = WhisperLocalSpeechToText(config)
                hsa_override = os.environ.get("HSA_OVERRIDE_GFX_VERSION")

        self.assertEqual(hsa_override, "10.3.0")
        self.assertEqual(calls[0]["device"], "cuda")
        self.assertEqual(calls[0]["compute_type"], "float16")
        self.assertEqual(calls[1]["device"], "cpu")
        # float16 was chosen for the GPU; the CPU that replaces it runs int8,
        # not CTranslate2's "default", which would widen it to float32.
        self.assertEqual(calls[1]["compute_type"], "int8")
        self.assertEqual(calls[1]["model_name"], str(model))
        self.assertEqual(provider.device, "cpu")
        self.assertIn("GPU unavailable", provider.fallback_reason)

    def test_installed_model_loads_offline_with_one_thread_per_core(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = make_model(root, "distil-small.en")
            config = load_env_config(root, ["GABBEE_STT_PROVIDER=whisper_local"])
            calls: list[dict] = []
            with patch.dict(sys.modules, {"faster_whisper": fake_faster_whisper(calls)}), patch.dict(
                os.environ, data_env(root), clear=True
            ), patch.object(whisper_local, "physical_core_count", return_value=12):
                provider = WhisperLocalSpeechToText(config)
                offline = os.environ.get("HF_HUB_OFFLINE")

        self.assertEqual(config.whisper_local_model, "distil-small.en")
        self.assertEqual(offline, "1")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["model_name"], str(model))
        self.assertEqual(calls[0]["device"], "cpu")
        self.assertEqual(calls[0]["compute_type"], "int8")
        self.assertEqual(calls[0]["cpu_threads"], 12)
        self.assertTrue(calls[0]["local_files_only"])
        self.assertEqual(provider.model_name, "distil-small.en")
        self.assertEqual(provider.model_note, "")

    def test_historical_default_compute_type_means_int8_on_cpu(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_model(root, "distil-small.en")
            config = load_env_config(
                root,
                [
                    "GABBEE_WHISPER_LOCAL_COMPUTE_TYPE=default",
                    "GABBEE_WHISPER_LOCAL_CPU_THREADS=6",
                ],
            )
            calls: list[dict] = []
            with patch.dict(sys.modules, {"faster_whisper": fake_faster_whisper(calls)}), patch.dict(
                os.environ, data_env(root), clear=True
            ):
                WhisperLocalSpeechToText(config)

        self.assertEqual(calls[0]["compute_type"], "int8")
        self.assertEqual(calls[0]["cpu_threads"], 6)

    def test_missing_configured_model_is_replaced_by_the_installed_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = make_model(root, "distil-small.en")
            config = load_env_config(root, ["GABBEE_WHISPER_LOCAL_MODEL=large-v3"])
            calls: list[dict] = []
            with patch.dict(sys.modules, {"faster_whisper": fake_faster_whisper(calls)}), patch.dict(
                os.environ, data_env(root), clear=True
            ):
                provider = WhisperLocalSpeechToText(config)

        self.assertEqual(calls[0]["model_name"], str(model))
        self.assertTrue(calls[0]["local_files_only"])
        self.assertEqual(provider.model_name, "distil-small.en")
        self.assertEqual(provider.model_note, "large-v3 is not installed; using distil-small.en")

    def test_no_model_and_no_download_fails_without_loading_anything(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = load_env_config(root, [])
            calls: list[dict] = []
            with patch.dict(sys.modules, {"faster_whisper": fake_faster_whisper(calls)}), patch.dict(
                os.environ, data_env(root), clear=True
            ):
                with self.assertRaisesRegex(RuntimeError, "faster-whisper-models"):
                    WhisperLocalSpeechToText(config)

        self.assertEqual(calls, [])

    def test_download_is_opt_in(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = load_env_config(
                root,
                ["GABBEE_WHISPER_LOCAL_MODEL=large-v3-turbo", "GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD=true"],
            )
            calls: list[dict] = []
            with patch.dict(sys.modules, {"faster_whisper": fake_faster_whisper(calls)}), patch.dict(
                os.environ, data_env(root), clear=True
            ):
                WhisperLocalSpeechToText(config)
                offline = os.environ.get("HF_HUB_OFFLINE")

        self.assertIsNone(offline)
        self.assertEqual(calls[0]["model_name"], "large-v3-turbo")
        self.assertFalse(calls[0]["local_files_only"])

    def test_transcribe_decodes_one_utterance_without_context_or_timestamps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_model(root, "distil-small.en")
            config = load_env_config(root, ["GABBEE_WHISPER_LOCAL_BEAM_SIZE=3"])
            calls: list[dict] = []
            with patch.dict(sys.modules, {"faster_whisper": fake_faster_whisper(calls)}), patch.dict(
                os.environ, data_env(root), clear=True
            ):
                provider = WhisperLocalSpeechToText(config)
            result = provider.transcribe(root / "utterance.wav")

        self.assertEqual(result.text, "hello offline world")
        self.assertEqual(result.provider, "whisper_local")
        options = provider._model.transcribe_calls[0]
        self.assertEqual(options["audio"], str(root / "utterance.wav"))
        self.assertEqual(options["language"], "en")
        self.assertEqual(options["beam_size"], 3)
        self.assertFalse(options["condition_on_previous_text"])
        self.assertTrue(options["without_timestamps"])
        self.assertFalse(options["vad_filter"])

    def test_silence_is_an_empty_transcript_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_model(root, "distil-small.en")
            config = load_env_config(root, [])
            calls: list[dict] = []
            with patch.dict(sys.modules, {"faster_whisper": fake_faster_whisper(calls, text="")}), patch.dict(
                os.environ, data_env(root), clear=True
            ):
                provider = WhisperLocalSpeechToText(config)
            with self.assertRaisesRegex(RuntimeError, "empty transcript"):
                provider.transcribe(root / "silence.wav")


class ModelDiscoveryTests(unittest.TestCase):
    def test_user_models_shadow_system_models_and_incomplete_dirs_are_ignored(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_model(root, "base.en")
            system_copy = make_model(root, "distil-small.en")
            user_copy = root / "home-share" / "faster-whisper" / "distil-small.en"
            user_copy.mkdir(parents=True)
            (user_copy / "model.bin").write_bytes(b"w")
            (user_copy / "config.json").write_text("{}")
            (root / "share" / "faster-whisper" / "half-downloaded").mkdir()
            with patch.dict(os.environ, data_env(root), clear=True):
                found = installed_models()

        self.assertEqual(sorted(found), ["base.en", "distil-small.en"])
        self.assertEqual(found["distil-small.en"], user_copy)
        self.assertNotEqual(found["distil-small.en"], system_copy)

    def test_explicit_directory_and_cache_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            model = make_model(root, "my-model")
            with patch.dict(os.environ, data_env(root), clear=True):
                explicit = resolve_model(str(model))
                cached = resolve_model("small.en", cache_lookup=lambda name: f"/cache/{name}")

        self.assertEqual(explicit.source, str(model))
        self.assertTrue(explicit.local_files_only)
        self.assertEqual(cached.source, "/cache/small.en")
        self.assertTrue(cached.local_files_only)

    def test_availability_needs_the_library_and_a_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = types.SimpleNamespace(whisper_local_model="distil-small.en", whisper_local_allow_download=False)
            spec = types.SimpleNamespace(name="faster_whisper")
            with patch.dict(os.environ, data_env(root), clear=True):
                with patch.object(whisper_local.importlib.util, "find_spec", return_value=spec):
                    without_model = whisper_local_available(config)
                    make_model(root, "distil-small.en")
                    with_model = whisper_local_available(config)
                with patch.object(whisper_local.importlib.util, "find_spec", return_value=None):
                    without_library = whisper_local_available(config)

        self.assertFalse(without_model)
        self.assertTrue(with_model)
        self.assertFalse(without_library)

    def test_voice_inventory_reports_local_whisper_availability(self) -> None:
        config = types.SimpleNamespace(
            stt_provider="elevenlabs",
            secret_api_key="k",
            env_values={},
            gemini_api_key=None,
            whisper_local_model="distil-small.en",
            whisper_local_allow_download=False,
        )
        with patch("gabbee.qindaqt_voice_wire.whisper_local_available", return_value=True):
            inventory = dict((pid, ok) for pid, _label, ok in build_provider_inventory(config))
        self.assertTrue(inventory["whisper_local"])
        with patch("gabbee.qindaqt_voice_wire.whisper_local_available", return_value=False):
            inventory = dict((pid, ok) for pid, _label, ok in build_provider_inventory(config))
        self.assertFalse(inventory["whisper_local"])


if __name__ == "__main__":
    unittest.main()
