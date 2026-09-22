"""Realtime, then batch recovery, then Whisper on this computer."""

from __future__ import annotations

import json
from pathlib import Path
import threading
from unittest.mock import patch

import pytest
import requests

from gabbee.app_paths import AppPaths
from gabbee.config import AppConfig
from gabbee.controller import GabbeeController, build_fallback_transcriber
from gabbee.models import ControllerState, DeliveryResult, TranscriptionResult
from gabbee.stt.elevenlabs import ElevenLabsRealtimeError


def make_config(tmp_path: Path, **overrides) -> AppConfig:
    values = dict(
        paths=AppPaths(
            config_dir=tmp_path / "config",
            state_dir=tmp_path / "state",
            cache_dir=tmp_path / "cache",
            runtime_dir=tmp_path / "runtime",
        ),
        env_file=tmp_path / ".env",
        env_values={"ELEVENLABS_API_KEY": "secret"},
        stt_provider="elevenlabs",
        language_code="en",
        elevenlabs_model_id="scribe_v2",
        elevenlabs_base_url="https://api.elevenlabs.io/v1",
        audio_source=None,
        sample_rate=16000,
        fallback_sink="clipboard",
        ui_title="Gabbee",
    )
    values.update(overrides)
    return AppConfig(**values)


class Recorder:
    def __init__(self) -> None:
        self.is_recording = False
        self.path: Path | None = None

    def start(self, path, source_name=None):
        self.is_recording = True
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"wav")

    def stop(self):
        self.is_recording = False
        return self.path

    def cancel(self):
        self.is_recording = False


class StreamingRecorder(Recorder):
    def start_streaming(self, path, source_name, on_audio):
        self.start(path, source_name)
        on_audio(b"pcm")


class Sink:
    def __init__(self) -> None:
        self.values: list[str] = []

    def deliver(self, text):
        self.values.append(text)
        return DeliveryResult(True, "fake")

    def deliver_key(self, key):
        return DeliveryResult(True, "fake")


class OnlineProvider:
    """An online provider whose batch request fails with ``error``."""

    provider_name = "elevenlabs"

    def __init__(self, error: Exception) -> None:
        self.error = error
        self.calls = 0

    def transcribe(self, path, **kwargs):
        self.calls += 1
        raise self.error


class UnreachableStreamingProvider(OnlineProvider):
    def open_session(self, **kwargs):
        raise ElevenLabsRealtimeError("connection", "ElevenLabs realtime connection failed: network unreachable")


class LocalProvider:
    provider_name = "whisper_local"
    model_name = "distil-small.en"

    def __init__(self, text: str = "offline words", error: Exception | None = None) -> None:
        self.text = text
        self.error = error
        self.paths: list[Path] = []

    def transcribe(self, path):
        self.paths.append(path)
        if self.error is not None:
            raise self.error
        return TranscriptionResult(self.text, "whisper_local", "en")


def dictate(controller: GabbeeController) -> None:
    controller.start()
    controller.stop()
    controller.wait_for_background(2)


def diagnostics(tmp_path: Path) -> list[dict]:
    log = tmp_path / "state" / "diagnostics.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


UNREACHABLE = requests.ConnectionError("Failed to resolve 'api.elevenlabs.io'")


@pytest.mark.parametrize(
    "error",
    [
        UNREACHABLE,
        ElevenLabsRealtimeError("quota_exceeded", "ElevenLabs transcription quota is exhausted."),
        ElevenLabsRealtimeError("auth_error", "ElevenLabs rejected the configured API key."),
        RuntimeError("ELEVENLABS_API_KEY is missing from the configured environment file."),
    ],
)
def test_failed_online_recognition_is_transcribed_locally_and_delivered_once(tmp_path, error) -> None:
    online, local, sink = OnlineProvider(error), LocalProvider(), Sink()
    controller = GabbeeController(
        make_config(tmp_path), recorder=Recorder(), transcriber=online, sink=sink, fallback_transcriber=local
    )
    dictate(controller)

    assert online.calls == 1
    assert len(local.paths) == 1
    assert sink.values == ["offline words"]
    assert controller.state is ControllerState.IDLE
    assert controller.last_dictation is not None and controller.last_dictation.delivered
    assert not list((tmp_path / "cache").glob("recording-*.wav"))
    events = [(item["category"], item["success"], item["detail"]) for item in diagnostics(tmp_path)]
    assert ("transcription", False, "batch; offline fallback") in events
    assert ("transcription", True, "offline fallback") in events


@pytest.mark.parametrize(
    "error",
    [
        ElevenLabsRealtimeError("empty_transcript", "ElevenLabs returned an empty transcript."),
        RuntimeError("Vertex Gemini returned an empty transcript."),
    ],
)
def test_silence_reported_online_is_not_given_to_whisper(tmp_path, error) -> None:
    local, sink = LocalProvider(), Sink()
    controller = GabbeeController(
        make_config(tmp_path), recorder=Recorder(), transcriber=OnlineProvider(error), sink=sink,
        fallback_transcriber=local,
    )
    dictate(controller)

    assert local.paths == []
    assert sink.values == []
    assert controller.state is ControllerState.ERROR
    assert "empty transcript" in controller.error_message


def test_a_failed_fallback_reports_both_failures_and_keeps_the_recording(tmp_path) -> None:
    local = LocalProvider(error=RuntimeError("Whisper local returned an empty transcript."))
    sink = Sink()
    controller = GabbeeController(
        make_config(tmp_path), recorder=Recorder(), transcriber=OnlineProvider(UNREACHABLE), sink=sink,
        fallback_transcriber=local,
    )
    dictate(controller)

    assert sink.values == []
    assert controller.state is ControllerState.ERROR
    assert "Failed to resolve" in controller.error_message
    assert "offline fallback" in controller.error_message
    assert controller.snapshot().retained_audio
    assert controller.retry_last()
    controller.wait_for_background(2)
    assert len(local.paths) == 2


def test_an_injected_transcriber_without_a_fallback_keeps_retry_behaviour(tmp_path) -> None:
    sink = Sink()
    controller = GabbeeController(
        make_config(tmp_path), recorder=Recorder(), transcriber=OnlineProvider(UNREACHABLE), sink=sink
    )
    dictate(controller)

    assert sink.values == []
    assert controller.state is ControllerState.ERROR
    assert controller.snapshot().retained_audio


def test_realtime_connection_failure_loads_the_model_while_the_user_talks(tmp_path) -> None:
    loading = threading.Event()
    built: list[LocalProvider] = []

    def build(config):
        loading.set()
        built.append(LocalProvider())
        return built[-1]

    online, sink, recorder = UnreachableStreamingProvider(UNREACHABLE), Sink(), StreamingRecorder()
    with patch("gabbee.controller.build_transcriber", return_value=online), patch(
        "gabbee.controller.build_fallback_transcriber", side_effect=build
    ):
        controller = GabbeeController(make_config(tmp_path), recorder=recorder, sink=sink)
        controller.start()
        assert loading.wait(2), "the fallback was not prepared when the realtime connection failed"
        assert recorder.is_recording
        controller.stop()
        controller.wait_for_background(2)

    assert len(built) == 1
    assert sink.values == ["offline words"]
    categories = [item["category"] for item in diagnostics(tmp_path)]
    assert "offline_fallback_load" in categories


def test_settings_fallback_is_built_once_and_again_after_a_reload(tmp_path) -> None:
    built: list[LocalProvider] = []

    def build(config):
        built.append(LocalProvider())
        return built[-1]

    sink = Sink()
    with patch("gabbee.controller.build_transcriber", return_value=OnlineProvider(UNREACHABLE)), patch(
        "gabbee.controller.build_fallback_transcriber", side_effect=build
    ):
        controller = GabbeeController(make_config(tmp_path), recorder=Recorder(), sink=sink)
        dictate(controller)
        dictate(controller)
        assert len(built) == 1
        controller.reload_transcriber()
        dictate(controller)

    assert len(built) == 2
    assert sink.values == ["offline words"] * 3


def test_an_unavailable_fallback_is_not_retried_until_settings_change(tmp_path) -> None:
    attempts: list[int] = []

    def build(config):
        attempts.append(1)
        raise RuntimeError("No local Whisper model is installed")

    sink = Sink()
    with patch("gabbee.controller.build_transcriber", return_value=OnlineProvider(UNREACHABLE)), patch(
        "gabbee.controller.build_fallback_transcriber", side_effect=build
    ):
        controller = GabbeeController(make_config(tmp_path), recorder=Recorder(), sink=sink)
        dictate(controller)
        dictate(controller)

    assert len(attempts) == 1
    assert sink.values == []
    # The user sees why dictation failed, not why the fallback could not help.
    assert "Failed to resolve" in controller.error_message


def test_fallback_selection_from_settings(tmp_path) -> None:
    class FakeWhisper:
        def __init__(self, config) -> None:
            self.config = config

    with patch("gabbee.controller.WhisperLocalSpeechToText", FakeWhisper):
        assert isinstance(build_fallback_transcriber(make_config(tmp_path)), FakeWhisper)
        assert build_fallback_transcriber(make_config(tmp_path, stt_fallback_provider="none")) is None
        # Local Whisper as the primary provider is not its own fallback.
        assert build_fallback_transcriber(make_config(tmp_path, stt_provider="whisper_local")) is None
    with pytest.raises(RuntimeError, match="Unsupported fallback"):
        build_fallback_transcriber(make_config(tmp_path, stt_fallback_provider="carrier-pigeon"))
