from __future__ import annotations

import asyncio
import array
import ctypes
import sys
import threading
import wave
from collections.abc import AsyncIterator
from io import BytesIO

import sounddevice as sd

from config import AudioConfig


class MicrophoneStream:
    def __init__(self, config: AudioConfig, device: int | str | None = None):
        self.config = config
        self.device = device
        self._queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=200)
        self._stream: sd.RawInputStream | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    def _callback(self, indata, frames, time, status) -> None:
        if self._loop is None:
            return
        data = self._to_mono_pcm16(bytes(indata))
        data = apply_gain_pcm16(data, self.config.gain)

        def put_nowait() -> None:
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            self._queue.put_nowait(data)

        self._loop.call_soon_threadsafe(put_nowait)

    async def __aenter__(self) -> "MicrophoneStream":
        self._loop = asyncio.get_running_loop()
        extra_settings = None
        if self.config.loopback:
            extra_settings = sd.WasapiSettings(loopback=True)
        self._stream = sd.RawInputStream(
            samplerate=self.config.sample_rate,
            blocksize=self.config.frames_per_chunk,
            channels=self.config.channels,
            dtype=self.config.dtype,
            device=self.device,
            extra_settings=extra_settings,
            callback=self._callback,
        )
        self._stream.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
        self._stream = None

    async def chunks(self) -> AsyncIterator[bytes]:
        while True:
            yield await self._queue.get()

    def _to_mono_pcm16(self, data: bytes) -> bytes:
        if self.config.channels == 1:
            return data

        samples = array.array("h")
        samples.frombytes(data)
        if len(samples) < self.config.channels:
            return b""
        mono = array.array("h")
        channels = self.config.channels
        for offset in range(0, len(samples) - channels + 1, channels):
            value = sum(samples[offset : offset + channels]) // channels
            mono.append(value)
        return mono.tobytes()


class SystemAudioStream:
    def __init__(self, config: AudioConfig, device: int | str | None = None):
        self.config = config
        self.device = device
        self._queue: asyncio.Queue[bytes | Exception] = asyncio.Queue(maxsize=200)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    async def __aenter__(self) -> "SystemAudioStream":
        self._loop = asyncio.get_running_loop()
        self._stop.clear()
        self._thread = threading.Thread(target=self._record_loop, daemon=True)
        self._thread.start()
        return self

    async def __aexit__(self, exc_type, exc, tb) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
        self._thread = None

    async def chunks(self) -> AsyncIterator[bytes]:
        while True:
            item = await self._queue.get()
            if isinstance(item, Exception):
                raise item
            yield item

    def _record_loop(self) -> None:
        com_initialized = False
        try:
            if "soundcard" in sys.modules:
                com_initialized = self._initialize_com()
            import numpy as np
            import soundcard as sc

            speaker = self._resolve_speaker(sc)
            loopback = sc.get_microphone(speaker.name, include_loopback=True)
            frames = self.config.frames_per_chunk

            with loopback.recorder(
                samplerate=self.config.sample_rate,
                channels=self.config.channels,
                blocksize=frames,
            ) as recorder:
                while not self._stop.is_set():
                    data = recorder.record(numframes=frames)
                    if data.ndim > 1:
                        data = data.mean(axis=1)
                    if self.config.gain != 1.0:
                        data = data * self.config.gain
                    pcm = np.clip(data, -1.0, 1.0)
                    pcm = (pcm * 32767).astype("<i2", copy=False).tobytes()
                    self._put_threadsafe(pcm)
        except Exception as exc:
            self._put_threadsafe(exc)
        finally:
            if com_initialized:
                ctypes.windll.ole32.CoUninitialize()

    def _initialize_com(self) -> bool:
        if sys.platform != "win32":
            return False
        coinit_multithreaded = 0x0
        rpc_e_changed_mode = 0x80010106
        hr = ctypes.windll.ole32.CoInitializeEx(None, coinit_multithreaded)
        if hr in (0, 1):
            return True
        if hr == rpc_e_changed_mode:
            return False
        raise OSError(f"CoInitializeEx failed: {hex(hr & 0xFFFFFFFF)}")

    def _resolve_speaker(self, sc):
        speakers = sc.all_speakers()
        if self.device is None:
            return sc.default_speaker()
        if isinstance(self.device, int):
            if self.device < 0 or self.device >= len(speakers):
                raise ValueError(
                    f"System output device index {self.device} is out of range."
                )
            return speakers[self.device]
        needle = str(self.device).lower()
        for speaker in speakers:
            if needle in speaker.name.lower():
                return speaker
        raise ValueError(f"No system output device matching {self.device!r}")

    def _put_threadsafe(self, data: bytes) -> None:
        if self._loop is None:
            return

        def put_nowait() -> None:
            if self._queue.full():
                try:
                    self._queue.get_nowait()
                except asyncio.QueueEmpty:
                    pass
            self._queue.put_nowait(data)

        self._loop.call_soon_threadsafe(put_nowait)


async def collect_audio_chunk(
    stream: MicrophoneStream,
    seconds: float,
    sample_rate: int,
) -> tuple[bytes, float]:
    target_bytes = int(sample_rate * seconds * 2)
    parts: list[bytes] = []
    total = 0
    async for chunk in stream.chunks():
        parts.append(chunk)
        total += len(chunk)
        if total >= target_bytes:
            break
    audio = b"".join(parts)
    duration = len(audio) / (sample_rate * 2)
    return audio, duration


def pcm16_to_wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    with BytesIO() as buffer:
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(sample_rate)
            wav.writeframes(pcm)
        return buffer.getvalue()


def pcm16_peak(pcm: bytes) -> int:
    samples = array.array("h")
    samples.frombytes(pcm)
    return max((abs(sample) for sample in samples), default=0)


def is_probably_silent(pcm: bytes, threshold: int) -> bool:
    return pcm16_peak(pcm) < threshold


def apply_gain_pcm16(pcm: bytes, gain: float) -> bytes:
    if gain == 1.0:
        return pcm
    samples = array.array("h")
    samples.frombytes(pcm)
    for index, sample in enumerate(samples):
        value = int(sample * gain)
        if value > 32767:
            value = 32767
        elif value < -32768:
            value = -32768
        samples[index] = value
    return samples.tobytes()
