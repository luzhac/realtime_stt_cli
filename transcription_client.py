from __future__ import annotations

import time

import httpx

from audio_capture import pcm16_to_wav_bytes
from config import AppConfig, OPENAI_BASE_URL


class ChunkedTranscriptionClient:
    def __init__(self, config: AppConfig):
        self.config = config

    async def transcribe_pcm16(self, pcm: bytes, sample_rate: int) -> tuple[str, float]:
        wav_bytes = pcm16_to_wav_bytes(pcm, sample_rate)
        headers = {"Authorization": f"Bearer {self.config.api_key}"}
        data = {
            "model": self.config.cheap_model,
            "language": self.config.language,
            "response_format": "json",
        }
        if self.config.prompt:
            data["prompt"] = self.config.prompt
        files = {
            "file": ("chunk.wav", wav_bytes, "audio/wav"),
        }

        start = time.perf_counter()
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.post(
                f"{OPENAI_BASE_URL}/audio/transcriptions",
                headers=headers,
                data=data,
                files=files,
            )
            api_seconds = time.perf_counter() - start
            response.raise_for_status()
            payload = response.json()
            return payload.get("text", ""), api_seconds
