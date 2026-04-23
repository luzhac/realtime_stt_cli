from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from config import AppConfig, AudioConfig, load_api_key


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Local microphone subtitles using OpenAI speech recognition."
    )
    parser.add_argument("--mode", choices=["realtime", "cheap"], default="cheap")
    parser.add_argument("--api-key", help="OpenAI API key. Defaults to OPENAI_API_KEY.")
    parser.add_argument(
        "--source",
        choices=["mic", "system"],
        default="mic",
        help="Capture microphone input or Windows system audio output.",
    )
    parser.add_argument("--device", help="Device id or name substring for the selected source.")
    parser.add_argument("--list-devices", action="store_true", help="List audio devices.")
    parser.add_argument("--chunk-seconds", type=float, default=3.0)
    parser.add_argument(
        "--gain",
        type=float,
        default=1.0,
        help="Multiply captured audio before sending. Try 2 or 3 for quiet system audio.",
    )
    parser.add_argument(
        "--manual-commit",
        action="store_true",
        help="Realtime only: press any key to commit the current audio buffer.",
    )
    parser.add_argument(
        "--vad-mode",
        choices=["server", "semantic", "off"],
        default="server",
        help="Realtime turn detection mode.",
    )
    parser.add_argument(
        "--semantic-eagerness",
        choices=["low", "medium", "high", "auto"],
        default="auto",
        help="Realtime semantic VAD eagerness. high is faster, low waits longer.",
    )
    parser.add_argument("--language", default="en")
    parser.add_argument(
        "--prompt",
        default=None,
        help="Optional transcription prompt/context for OpenAI.",
    )
    parser.add_argument(
        "--prompt-file",
        default=None,
        help="Read transcription prompt/context from a UTF-8 text file.",
    )
    parser.add_argument("--realtime-model", default="gpt-4o-transcribe")
    parser.add_argument("--cheap-model", default="gpt-4o-transcribe")
    parser.add_argument(
        "--skip-silence",
        action="store_true",
        help="Cheap mode only: skip uploading chunks whose peak level is too low.",
    )
    parser.add_argument(
        "--silence-threshold",
        type=int,
        default=300,
        help="Cheap mode peak threshold used with --skip-silence.",
    )
    parser.add_argument("--vad-threshold", type=float, default=0.2)
    parser.add_argument("--vad-silence-ms", type=int, default=300)
    parser.add_argument("--verbose", action="store_true")
    return parser


def list_devices() -> None:
    import sounddevice as sd

    default_input = get_default_input_device_index()
    devices = sd.query_devices()
    print(f"Default microphone input: {format_device(default_input)}")
    print("Microphone input devices:")
    for index, device in enumerate(devices):
        if device.get("max_input_channels", 0) <= 0:
            continue
        marker = " <= default mic" if index == default_input else ""
        print(
            f"{index}: {device['name']} "
            f"({device['max_input_channels']} input channels){marker}"
        )
    print("\nSystem audio output devices for --source system:")
    try:
        import soundcard as sc

        default_speaker = sc.default_speaker()
        print(f"Default system output: {default_speaker.name}")
        for index, speaker in enumerate(sc.all_speakers()):
            marker = " <= default output" if speaker.name == default_speaker.name else ""
            print(f"{index}: {speaker.name}{marker}")
    except ImportError:
        print("Install soundcard first: pip install soundcard")


def get_default_input_device_index() -> int | None:
    import sounddevice as sd

    default_input = sd.default.device[0]
    if default_input is None or default_input < 0:
        return None
    return int(default_input)


def get_default_output_device_index() -> int | None:
    import soundcard as sc

    speakers = sc.all_speakers()
    default_speaker = sc.default_speaker()
    for index, speaker in enumerate(speakers):
        if speaker.name == default_speaker.name:
            return index
    if not speakers:
        return None
    return 0


def format_device(device: int | str | None, output: bool = False) -> str:
    import sounddevice as sd

    if output:
        try:
            import soundcard as sc

            speakers = sc.all_speakers()
            if device is None:
                default_speaker = sc.default_speaker()
                return f"default: {default_speaker.name}"
            if isinstance(device, int) and 0 <= device < len(speakers):
                return f"{device}: {speakers[device].name}"
            return str(device)
        except ImportError:
            return str(device) if device is not None else "system default output"

    if device is None:
        device = get_default_output_device_index() if output else get_default_input_device_index()
        if device is None:
            kind = "output" if output else "input"
            return f"system default {kind} (unknown)"
    try:
        info = sd.query_devices(device)
        return f"{device}: {info['name']}"
    except Exception:
        return str(device)


def print_selected_capture_device(config: AppConfig) -> None:
    if config.source == "system":
        print(f"Capturing system audio from output device: {format_device(config.device, output=True)}")
    else:
        print(f"Capturing microphone input from device: {format_device(config.device)}")


def get_capture_channels(source: str, device: int | str | None) -> int:
    if source == "system":
        return 2

    import sounddevice as sd

    resolved = device
    if resolved is None:
        resolved = get_default_input_device_index()
    if resolved is None:
        return 1
    info = sd.query_devices(resolved)
    return 1


def get_capture_device(source: str, device: int | str | None) -> int | str | None:
    if device is not None:
        return device
    if source == "system":
        return get_default_output_device_index()
    return None


def resolve_device(device: str | None) -> int | str | None:
    if device is None:
        return None
    try:
        return int(device)
    except ValueError:
        return device


def load_prompt(prompt: str | None, prompt_file: str | None) -> str:
    if prompt_file:
        return Path(prompt_file).read_text(encoding="utf-8").strip()
    if prompt:
        return prompt.strip()
    return "English speech. Return accurate subtitles."


async def run_cheap(config: AppConfig) -> None:
    from audio_capture import (
        MicrophoneStream,
        SystemAudioStream,
        collect_audio_chunk,
        is_probably_silent,
    )
    from terminal_ui import CheapTerminalUI
    from transcription_client import ChunkedTranscriptionClient

    ui = CheapTerminalUI()
    print_selected_capture_device(config)
    ui.start()
    audio_config = AudioConfig(
        sample_rate=config.cheap_sample_rate,
        chunk_ms=100,
        channels=get_capture_channels(config.source, config.device),
        loopback=config.source == "system",
        gain=config.gain,
    )
    client = ChunkedTranscriptionClient(config)
    stream_type = SystemAudioStream if config.source == "system" else MicrophoneStream
    async with stream_type(
        audio_config,
        device=get_capture_device(config.source, config.device),
    ) as mic:
        while True:
            pcm, duration = await collect_audio_chunk(
                mic,
                seconds=config.chunk_seconds,
                sample_rate=config.cheap_sample_rate,
            )
            try:
                if config.skip_silence and is_probably_silent(
                    pcm,
                    config.silence_threshold,
                ):
                    ui.print_skipped(duration, config.silence_threshold)
                    continue
                text, api_seconds = await client.transcribe_pcm16(
                    pcm,
                    sample_rate=config.cheap_sample_rate,
                )
                ui.print_result(duration, api_seconds, text)
            except Exception as exc:
                ui.print_error(str(exc))


async def run_realtime(config: AppConfig) -> None:
    from realtime_client import stream_microphone_to_realtime
    from terminal_ui import RealtimeTerminalUI

    print_selected_capture_device(config)
    with RealtimeTerminalUI() as ui:
        await stream_microphone_to_realtime(config, ui)


async def async_main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.list_devices:
        list_devices()
        return 0

    try:
        api_key = load_api_key(args.api_key)
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    config = AppConfig(
        mode=args.mode,
        api_key=api_key,
        realtime_model=args.realtime_model,
        cheap_model=args.cheap_model,
        chunk_seconds=args.chunk_seconds,
        gain=args.gain,
        source=args.source,
        device=resolve_device(args.device),
        manual_commit=args.manual_commit,
        language=args.language,
        prompt=load_prompt(args.prompt, args.prompt_file),
        skip_silence=args.skip_silence,
        silence_threshold=args.silence_threshold,
        vad_mode=args.vad_mode,
        semantic_eagerness=args.semantic_eagerness,
        vad_threshold=args.vad_threshold,
        vad_silence_ms=args.vad_silence_ms,
        verbose=args.verbose,
    )

    try:
        if config.mode == "realtime":
            await run_realtime(config)
        else:
            await run_cheap(config)
    except KeyboardInterrupt:
        print("\nStopped.")
        return 0
    return 0


def main() -> None:
    raise SystemExit(asyncio.run(async_main()))


if __name__ == "__main__":
    main()
