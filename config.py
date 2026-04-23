from __future__ import annotations

import os
from dataclasses import dataclass


OPENAI_API_KEY_ENV = "OPENAI_API_KEY"
OPENAI_BASE_URL = "https://api.openai.com/v1"
OPENAI_REALTIME_WS_URL = "wss://api.openai.com/v1/realtime?intent=transcription"


@dataclass(frozen=True)
class AudioConfig:
    sample_rate: int
    channels: int = 1
    dtype: str = "int16"
    chunk_ms: int = 100
    loopback: bool = False
    gain: float = 1.0

    @property
    def frames_per_chunk(self) -> int:
        return int(self.sample_rate * self.chunk_ms / 1000)


@dataclass(frozen=True)
class AppConfig:
    mode: str
    api_key: str
    realtime_model: str = "gpt-4o-transcribe"
    cheap_model: str = "gpt-4o-transcribe"
    realtime_sample_rate: int = 24000
    cheap_sample_rate: int = 16000
    chunk_seconds: float = 3.0
    gain: float = 1.0
    source: str = "mic"
    device: int | str | None = None
    manual_commit: bool = False
    language: str = "en"
    prompt: str = "English speech. Return accurate subtitles."
    skip_silence: bool = False
    silence_threshold: int = 300
    vad_mode: str = "server"
    semantic_eagerness: str = "auto"
    vad_threshold: float = 0.5
    vad_silence_ms: int = 500
    verbose: bool = False


def load_api_key(value: str | None = None) -> str:
    api_key = value or os.getenv(OPENAI_API_KEY_ENV)
    if not api_key:
        raise RuntimeError(
            f"Missing OpenAI API key. Set {OPENAI_API_KEY_ENV} or pass --api-key."
        )
    return api_key
