from __future__ import annotations

import asyncio
import array
import base64
import json
import sys
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable

import websockets

from audio_capture import MicrophoneStream, SystemAudioStream
from config import AppConfig, OPENAI_REALTIME_WS_URL


PartialCallback = Callable[[str], Awaitable[None]]
FinalCallback = Callable[[str], Awaitable[None]]
StatusCallback = Callable[[str], Awaitable[None]]


class RealtimeTranscriptionClient:
    def __init__(self, config: AppConfig):
        self.config = config
        self._send_lock = asyncio.Lock()
        self._buffer_lock = asyncio.Lock()
        self._uncommitted_bytes = 0

    async def run(
        self,
        audio_chunks: AsyncIterator[bytes],
        on_partial: PartialCallback,
        on_final: FinalCallback,
        on_status: StatusCallback,
    ) -> None:
        stop_event = asyncio.Event()
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "OpenAI-Beta": "realtime=v1",
        }
        async with websockets.connect(
            OPENAI_REALTIME_WS_URL,
            additional_headers=headers,
            ping_interval=20,
            ping_timeout=20,
            max_size=16 * 1024 * 1024,
        ) as ws:
            payload = self._session_update_payload()
            self._debug(f"> {json.dumps(payload)}")
            await ws.send(json.dumps(payload))
            await on_status("Listening... connected to OpenAI realtime")

            tasks = {
                asyncio.create_task(self._send_audio(ws, audio_chunks, stop_event)),
                asyncio.create_task(
                    self._receive_events(ws, on_partial, on_final, on_status, stop_event)
                ),
            }
            if self.config.manual_commit:
                await on_status("Listening... press any key to commit audio")
                tasks.add(asyncio.create_task(self._manual_commit_loop(ws, on_status, stop_event)))
            done, pending = await asyncio.wait(
                tasks, return_when=asyncio.FIRST_COMPLETED
            )
            stop_event.set()
            for task in pending:
                task.cancel()
            for task in done:
                if task.cancelled():
                    continue
                task.result()

    def _session_update_payload(self) -> dict:
        return {
            "type": "transcription_session.update",
            "session": {
                "input_audio_format": "pcm16",
                #"input_audio_noise_reduction": {"type": "near_field"},
               # "input_audio_noise_reduction": {"type": "far_field"},
                "input_audio_transcription": {
                    "model": self.config.realtime_model,
                    "language": self.config.language,
                    "prompt": self.config.prompt,
                },
                "turn_detection": self._turn_detection_config(),
            },
        }

    def _turn_detection_config(self) -> dict | None:
        if self.config.manual_commit or self.config.vad_mode == "off":
            return None
        if self.config.vad_mode == "semantic":
            return {
                "type": "semantic_vad",
                "eagerness": self.config.semantic_eagerness,
            }
        return {
            "type": "server_vad",
            "threshold": self.config.vad_threshold,
            "prefix_padding_ms": 300,
            "silence_duration_ms": self.config.vad_silence_ms,
        }

    async def _send_audio(
        self,
        ws,
        audio_chunks: AsyncIterator[bytes],
        stop_event: asyncio.Event,
    ) -> None:
        sent_bytes = 0
        last_debug = time.perf_counter()
        async for chunk in audio_chunks:
            if stop_event.is_set():
                return
            sent_bytes += len(chunk)
            async with self._buffer_lock:
                self._uncommitted_bytes += len(chunk)
            now = time.perf_counter()
            if self.config.verbose and now - last_debug >= 1.0:
                self._debug_audio(sent_bytes, chunk)
                sent_bytes = 0
                last_debug = now
            payload = {
                "type": "input_audio_buffer.append",
                "audio": base64.b64encode(chunk).decode("ascii"),
            }
            await self._send_json(ws, payload)

    async def _manual_commit_loop(
        self,
        ws,
        on_status: StatusCallback,
        stop_event: asyncio.Event,
    ) -> None:
        key_queue: asyncio.Queue[str] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def read_keys() -> None:
            while True:
                key = _read_one_key()
                loop.call_soon_threadsafe(key_queue.put_nowait, key)

        threading.Thread(target=read_keys, daemon=True).start()
        while True:
            key = await key_queue.get()
            if key in {"\x03", "\x1b"}:
                stop_event.set()
                await on_status("Stopping...")
                return
            committed = await self._commit_audio_buffer(ws)
            if committed:
                await on_status("Listening... manually committed audio")
            else:
                await on_status("Listening... no buffered audio to commit")

    async def _commit_audio_buffer(self, ws) -> bool:
        async with self._buffer_lock:
            if self._uncommitted_bytes <= 0:
                return False
            self._uncommitted_bytes = 0
        await self._send_json(ws, {"type": "input_audio_buffer.commit"})
        self._debug("> input_audio_buffer.commit")
        return True

    async def _send_json(self, ws, payload: dict) -> None:
        async with self._send_lock:
            await ws.send(json.dumps(payload))

    async def _receive_events(
        self,
        ws,
        on_partial: PartialCallback,
        on_final: FinalCallback,
        on_status: StatusCallback,
        stop_event: asyncio.Event,
    ) -> None:
        partials: dict[str, str] = {}
        async for raw in ws:
            if stop_event.is_set():
                return
            event = json.loads(raw)
            event_type = event.get("type")
            self._debug_event(event)

            if event_type == "conversation.item.input_audio_transcription.delta":
                item_id = event.get("item_id", "unknown")
                partials[item_id] = partials.get(item_id, "") + event.get("delta", "")
                await on_partial(partials[item_id])
            elif event_type == "conversation.item.input_audio_transcription.completed":
                item_id = event.get("item_id", "unknown")
                partials.pop(item_id, None)
                await on_final(event.get("transcript", ""))
            elif event_type == "input_audio_buffer.speech_started":
                await on_status("Listening... speech detected")
            elif event_type == "input_audio_buffer.speech_stopped":
                await on_status("Listening... speech stopped, transcribing")
            elif event_type == "input_audio_buffer.committed":
                async with self._buffer_lock:
                    self._uncommitted_bytes = 0
                await on_status("Listening... audio committed")
            elif event_type in {"session.updated", "transcription_session.updated"}:
                await on_status("Listening... realtime transcription ready")
            elif event_type == "error":
                message = event.get("error", {}).get("message", json.dumps(event))
                raise RuntimeError(f"OpenAI realtime error: {message}")

    def _debug_event(self, event: dict) -> None:
        if not self.config.verbose:
            return
        event_type = event.get("type", "unknown")
        if event_type == "conversation.item.input_audio_transcription.delta":
            print(f"< {event_type}: {event.get('delta', '')!r}", file=sys.stderr)
        elif event_type == "conversation.item.input_audio_transcription.completed":
            print(f"< {event_type}: {event.get('transcript', '')!r}", file=sys.stderr)
        elif event_type == "error":
            print(f"< error: {json.dumps(event)}", file=sys.stderr)
        else:
            print(f"< {event_type}", file=sys.stderr)

    def _debug(self, message: str) -> None:
        if self.config.verbose:
            print(message, file=sys.stderr)

    def _debug_audio(self, sent_bytes: int, chunk: bytes) -> None:
        samples = array.array("h")
        samples.frombytes(chunk)
        if sys.byteorder != "little":
            samples.byteswap()
        peak = max((abs(sample) for sample in samples), default=0)
        print(f"> audio {sent_bytes} bytes/sec, peak={peak}", file=sys.stderr)


async def stream_microphone_to_realtime(
    config: AppConfig,
    ui,
) -> None:
    from config import AudioConfig

    capture_device = config.device
    channels = 2 if config.source == "system" else 1

    audio_config = AudioConfig(
        sample_rate=config.realtime_sample_rate,
        chunk_ms=100,
        channels=channels,
        loopback=config.source == "system",
        gain=config.gain,
    )
    stream_type = SystemAudioStream if config.source == "system" else MicrophoneStream
    async with stream_type(audio_config, device=capture_device) as mic:
        client = RealtimeTranscriptionClient(config)
        await client.run(
            mic.chunks(),
            on_partial=lambda text: _call_sync(ui.update_partial, text),
            on_final=lambda text: _call_sync(ui.add_final, text),
            on_status=lambda text: _call_sync(ui.set_status, text),
        )


async def _call_sync(func, *args) -> None:
    func(*args)


def _read_one_key() -> str:
    if sys.platform == "win32":
        import msvcrt

        return msvcrt.getwch()
    return sys.stdin.read(1)
