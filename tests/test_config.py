from __future__ import annotations

from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from gabbee.app_paths import AppPaths
from gabbee.config import load_config


class ConfigTests(unittest.TestCase):
    def test_loads_env_file_without_hardcoding_secrets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "ELEVENLABS_API_KEY=test-key",
                        "GABBEE_LANGUAGE_CODE=en",
                        "GABBEE_STT_PROVIDER=elevenlabs",
                    ]
                ),
                encoding="utf-8",
            )
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                config = load_config(paths)

            self.assertEqual(config.env_file, env_file)
            self.assertEqual(config.stt_provider, "elevenlabs")
            self.assertEqual(config.language_code, "en")
            self.assertEqual(config.elevenlabs_api_key(), "test-key")

    def test_defaults_to_mock_without_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(root / "missing.env")}, clear=True):
                config = load_config(paths)

            self.assertEqual(config.stt_provider, "mock")

    def test_qindaqt_login_uses_local_speech_until_keyring_is_ready(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config", state_dir=root / "state",
                cache_dir=root / "cache", runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(root / "missing.env"),
                                      "XDG_CURRENT_DESKTOP": "QindaQt"}, clear=True):
                config = load_config(paths)
            self.assertEqual(config.stt_provider, "whisper_local")

    def test_wallet_key_is_used_when_no_explicit_key_is_configured(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(root / "missing.env")}, clear=True), patch(
                "gabbee.secret_store.load_api_key", return_value="wallet-key"
            ):
                config = load_config(paths)

            self.assertEqual(config.elevenlabs_api_key(), "wallet-key")
            self.assertEqual(config.stt_provider, "elevenlabs")

    def test_process_environment_overrides_env_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "ELEVENLABS_API_KEY=file-key",
                        "GABBEE_STT_PROVIDER=mock",
                    ]
                ),
                encoding="utf-8",
            )
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(
                os.environ,
                {
                    "GABBEE_ENV_FILE": str(env_file),
                    "ELEVENLABS_API_KEY": "process-key",
                    "GABBEE_STT_PROVIDER": "elevenlabs",
                },
                clear=False,
            ):
                config = load_config(paths)

            self.assertEqual(config.stt_provider, "elevenlabs")
            self.assertEqual(config.elevenlabs_api_key(), "process-key")

    def test_reads_local_whisper_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "GABBEE_STT_PROVIDER=whisper_local",
                        "GABBEE_WHISPER_LOCAL_MODEL=tiny",
                        "GABBEE_WHISPER_LOCAL_DEVICE=cpu",
                        "GABBEE_WHISPER_LOCAL_COMPUTE_TYPE=default",
                    ]
                ),
                encoding="utf-8",
            )
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                config = load_config(paths)

            self.assertEqual(config.stt_provider, "whisper_local")
            self.assertEqual(config.whisper_local_model, "tiny")
            self.assertEqual(config.whisper_local_device, "cpu")
            self.assertEqual(config.whisper_local_compute_type, "default")
            self.assertEqual(config.provider_label(), "Whisper (local)")

    def test_reads_local_whisper_rocm_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "GABBEE_STT_PROVIDER=whisper_local",
                        "GABBEE_WHISPER_LOCAL_MODEL=small",
                        "GABBEE_WHISPER_LOCAL_DEVICE=rocm",
                        "GABBEE_WHISPER_LOCAL_COMPUTE_TYPE=float16",
                        "GABBEE_WHISPER_LOCAL_ROCM_GFX_VERSION=10.3.0",
                        "GABBEE_WHISPER_LOCAL_FALLBACK_DEVICE=cpu",
                    ]
                ),
                encoding="utf-8",
            )
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                config = load_config(paths)

            self.assertEqual(config.stt_provider, "whisper_local")
            self.assertEqual(config.whisper_local_model, "small")
            self.assertEqual(config.whisper_local_device, "rocm")
            self.assertEqual(config.whisper_local_compute_type, "float16")
            self.assertEqual(config.whisper_local_rocm_gfx_version, "10.3.0")
            self.assertEqual(config.whisper_local_fallback_device, "cpu")

    def test_offline_dictation_defaults_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            env_file = root / ".env"
            env_file.write_text("GABBEE_STT_PROVIDER=elevenlabs\n", encoding="utf-8")
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                defaults = load_config(paths)

            self.assertEqual(defaults.stt_fallback_provider, "whisper_local")
            self.assertEqual(defaults.whisper_local_model, "distil-small.en")
            self.assertEqual(defaults.whisper_local_compute_type, "auto")
            self.assertEqual(defaults.whisper_local_cpu_threads, 0)
            self.assertEqual(defaults.whisper_local_beam_size, 5)
            self.assertFalse(defaults.whisper_local_allow_download)

            env_file.write_text(
                "\n".join(
                    [
                        "GABBEE_STT_FALLBACK_PROVIDER=None",
                        "GABBEE_WHISPER_LOCAL_CPU_THREADS=8",
                        "GABBEE_WHISPER_LOCAL_BEAM_SIZE=1",
                        "GABBEE_WHISPER_LOCAL_ALLOW_DOWNLOAD=yes",
                    ]
                ),
                encoding="utf-8",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                config = load_config(paths)
            self.assertEqual(config.stt_fallback_provider, "none")
            self.assertEqual(config.whisper_local_cpu_threads, 8)
            self.assertEqual(config.whisper_local_beam_size, 1)
            self.assertTrue(config.whisper_local_allow_download)

            config.save({"GABBEE_STT_FALLBACK_PROVIDER": "whisper_local", "GABBEE_WHISPER_LOCAL_CPU_THREADS": "12"})
            self.assertEqual(config.stt_fallback_provider, "whisper_local")
            self.assertEqual(config.whisper_local_cpu_threads, 12)
            saved = env_file.read_text(encoding="utf-8")
            self.assertIn("GABBEE_STT_FALLBACK_PROVIDER=whisper_local", saved)
            self.assertIn("GABBEE_WHISPER_LOCAL_CPU_THREADS=12", saved)

    def test_media_shortcut_defaults_reach_the_portal_spelling(self) -> None:
        # A media key sent to the portal in Qt's human spelling is rejected at
        # bind time and never fires, with nothing reported at press time, so
        # the default and its accelerator are pinned together.
        from gabbee.ui.global_shortcuts import normalize_portal_trigger

        self.assertEqual(normalize_portal_trigger("Media Previous"), "XF86AudioPrev")
        self.assertEqual(normalize_portal_trigger("Media Stop"), "XF86AudioStop")
        self.assertEqual(normalize_portal_trigger("F5"), "F5")

    def test_defaults_shortcuts_to_unused_media_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(root / "missing.env")}, clear=True):
                config = load_config(paths)

            # Media Back and Stop are the transport keys a music player
            # leaves alone; Play/Pause/Forward stay free for it.
            self.assertEqual(config.toggle_shortcut, "Media Previous")
            self.assertEqual(config.command_shortcut, "Media Stop")

    def test_reads_toggle_shortcut_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text("GABBEE_TOGGLE_SHORTCUT=F6\n", encoding="utf-8")
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                config = load_config(paths)

            self.assertEqual(config.toggle_shortcut, "F6")

    def test_reads_command_shortcut_override(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text("GABBEE_COMMAND_SHORTCUT=Ctrl+F6\n", encoding="utf-8")
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                config = load_config(paths)

            self.assertEqual(config.command_shortcut, "Ctrl+F6")

    def test_gemini_default_model_is_consistent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(root / "missing.env")}, clear=True):
                config = load_config(paths)

            self.assertEqual(config.gemini_model, "gemini-2.5-flash")

    def test_reads_vertex_gemini_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env_file = root / ".env"
            env_file.write_text(
                "\n".join(
                    [
                        "GABBEE_STT_PROVIDER=gemini",
                        "GABBEE_VERTEX_PROJECT=project-38890c01-de5b-44c9-be4",
                        "GABBEE_VERTEX_LOCATION=us-west1",
                        "GABBEE_GEMINI_MODEL=gemini-3.1-flash",
                    ]
                ),
                encoding="utf-8",
            )
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(env_file)}, clear=False):
                config = load_config(paths)

            self.assertEqual(config.stt_provider, "gemini")
            self.assertEqual(config.vertex_project, "project-38890c01-de5b-44c9-be4")
            self.assertEqual(config.vertex_location, "us-west1")
            self.assertEqual(config.gemini_model, "gemini-3.1-flash")
            self.assertEqual(config.provider_label(), "Gemini (Vertex)")


if __name__ == "__main__":
    unittest.main()


class ClipboardMirrorDefaultTests(unittest.TestCase):
    def test_no_clipboard_mirror_by_default(self) -> None:
        # The mirror copies every dictation to the clipboard on top of the
        # route that actually delivered it: it clobbers whatever the user had
        # copied, and makes a successful input-method delivery look identical
        # to a failed one.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(os.environ, {"GABBEE_ENV_FILE": str(root / "missing.env")}, clear=True):
                config = load_config(paths)

            self.assertNotEqual(config.fallback_sink, "clipboard")

    def test_clipboard_mirror_can_be_asked_for(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = AppPaths(
                config_dir=root / "config",
                state_dir=root / "state",
                cache_dir=root / "cache",
                runtime_dir=root / "runtime",
            )
            with patch.dict(
                os.environ,
                {"GABBEE_ENV_FILE": str(root / "missing.env"),
                 "GABBEE_FALLBACK_SINK": "clipboard"},
                clear=True,
            ):
                config = load_config(paths)

            self.assertEqual(config.fallback_sink, "clipboard")
