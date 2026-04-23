# Realtime STT CLI

This prototype was developed with AI-assisted coding using OpenAI Codex.


Local Python command-line tool for testing English speech-to-text subtitles with
OpenAI.

It has two modes:

- `realtime`: streams microphone PCM audio to OpenAI Realtime transcription and
  shows partial and final subtitles in the terminal.
- `cheap`: records short microphone chunks, sends each chunk to the normal
  transcription API, and prints final text with timing data.

Cost depends on the selected transcription model, not only on the mode. Current
defaults use `gpt-4o-transcribe` for both modes, estimated at about
`$0.006/min`. Use `gpt-4o-mini-transcribe` for about `$0.003/min`.

This is intended for validation and cost/latency testing, not production polish.

## Code Map

Main entry point:

- `main.py` is the executable CLI entry point. Run this file with `python main.py`.

Project files:

- `main.py`: parses command-line arguments, builds `AppConfig`, lists audio
  devices, chooses `cheap` or `realtime` mode, and starts the selected workflow.
- `config.py`: stores constants and dataclasses. `AppConfig` holds CLI/runtime
  settings; `AudioConfig` holds sample rate, channels, chunk size, loopback, and
  gain settings.
- `audio_capture.py`: captures local audio. `MicrophoneStream` records normal
  microphone input through `sounddevice`; `SystemAudioStream` records Windows
  system output/loopback through `soundcard`; helper functions convert PCM to
  WAV, measure audio peak, apply gain, and detect silence.
- `realtime_client.py`: handles OpenAI Realtime transcription over WebSocket.
  It sends PCM chunks, receives partial/final transcript events, supports server
  VAD, and supports `--manual-commit` where pressing any key commits the current
  audio buffer.
- `transcription_client.py`: handles cheap chunked transcription with the normal
  HTTP `/audio/transcriptions` endpoint. It wraps captured PCM as WAV before
  upload.
- `terminal_ui.py`: renders terminal output. `RealtimeTerminalUI` shows a live
  updating subtitle panel; `CheapTerminalUI` prints one final line per processed
  chunk.
- `prompt-subtitles.txt`: reusable prompt for general subtitles, meetings,
  videos, calls, livestreams, podcasts, and screen recordings.
- `requirements.txt`: Python dependencies.
- `README.md`: setup, run commands, architecture notes, and troubleshooting.

High-level flow:

```mermaid
flowchart TD
    A["main.py CLI"] --> B["AppConfig / AudioConfig"]
    A --> C{"mode"}
    C -->|"cheap"| D["MicrophoneStream or SystemAudioStream"]
    D --> E["collect_audio_chunk"]
    E --> F["ChunkedTranscriptionClient"]
    F --> G["OpenAI /audio/transcriptions"]
    F --> H["CheapTerminalUI"]
    C -->|"realtime"| I["MicrophoneStream or SystemAudioStream"]
    I --> J["RealtimeTranscriptionClient"]
    J --> K["OpenAI Realtime WebSocket"]
    K --> J
    J --> L["RealtimeTerminalUI"]
```

Class/module relationships:

```mermaid
classDiagram
    class AppConfig {
        mode
        api_key
        realtime_model
        cheap_model
        source
        device
        gain
        manual_commit
        prompt
        vad_threshold
        vad_silence_ms
    }
    class AudioConfig {
        sample_rate
        channels
        chunk_ms
        loopback
        gain
        frames_per_chunk
    }
    class MicrophoneStream {
        chunks()
    }
    class SystemAudioStream {
        chunks()
    }
    class RealtimeTranscriptionClient {
        run()
        _send_audio()
        _receive_events()
        _manual_commit_loop()
    }
    class ChunkedTranscriptionClient {
        transcribe_pcm16()
    }
    class RealtimeTerminalUI {
        update_partial()
        add_final()
        set_status()
    }
    class CheapTerminalUI {
        print_result()
        print_skipped()
        print_error()
    }

    AppConfig --> RealtimeTranscriptionClient
    AppConfig --> ChunkedTranscriptionClient
    AudioConfig --> MicrophoneStream
    AudioConfig --> SystemAudioStream
    MicrophoneStream --> RealtimeTranscriptionClient
    SystemAudioStream --> RealtimeTranscriptionClient
    MicrophoneStream --> ChunkedTranscriptionClient
    SystemAudioStream --> ChunkedTranscriptionClient
    RealtimeTranscriptionClient --> RealtimeTerminalUI
    ChunkedTranscriptionClient --> CheapTerminalUI
```

Mode behavior:

- Cheap mode is batch-like. It records `--chunk-seconds` of audio, optionally
  skips quiet chunks with `--skip-silence`, uploads one WAV chunk, and prints the
  final transcript line.
- Realtime mode is streaming. It continuously sends small PCM chunks to OpenAI
  and receives transcript events. With normal server VAD, OpenAI decides when to
  commit audio. With `--manual-commit`, server VAD is disabled and pressing any
  key commits the current audio buffer.

Realtime turn detection options:

- `--vad-mode server`: default. Uses audio silence. Tuned by
  `--vad-threshold` and `--vad-silence-ms`.
- `--vad-mode semantic`: uses semantic VAD. Tuned by
  `--semantic-eagerness low|medium|high|auto`. This is closer to adaptive
  conversational turn detection.
- `--vad-mode off`: disables automatic turn detection.
- `--manual-commit`: disables automatic turn detection and commits audio when
  you press any key.

ChatGPT voice products likely combine several layers beyond this prototype:
device audio processing, gain control, noise suppression, echo cancellation,
semantic turn detection, UI state handling, and product-specific tuning. This
project exposes public API controls, but it does not reproduce all ChatGPT App
client behavior.

## Requirements

- Python 3.10+
- A working microphone
- An OpenAI API key
- PortAudio support for `sounddevice`

On Windows, `sounddevice` usually works from pip. On Linux, you may need a system
package such as `portaudio19-dev`.

## Setup

Windows PowerShell setup:

```bash
cd C:\Myfiles\MyProjects\realtime_stt_cli
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:OPENAI_API_KEY = "your_api_key_here"
```

If PowerShell blocks activation scripts, run this once in the same terminal:

```bash
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

To make the API key available only for the current PowerShell session:

```bash
$env:OPENAI_API_KEY = "sk-..."
```

To save the API key for future PowerShell sessions:

```bash
[Environment]::SetEnvironmentVariable("OPENAI_API_KEY", "sk-...", "User")
```

After saving it permanently, close and reopen PowerShell.

Verify the install:

```bash
python main.py --help
python main.py --list-devices
```

Install or refresh dependencies later:

```bash
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Deactivate the virtual environment:

```bash
deactivate
```

## Run

Current recommended command for YouTube / Zoom realtime subtitles:

```bash
python main.py --mode realtime --source system --device 0 --gain 3 --manual-commit --prompt-file prompt-subtitles.txt --verbose
```

With this mode, keep the terminal focused and press any key whenever you want to
commit the current audio buffer. `--manual-commit` disables automatic VAD, so
`--vad-mode`, `--vad-threshold`, `--vad-silence-ms`, and
`--semantic-eagerness` are ignored in this mode.

List audio devices:

```bash
python main.py --list-devices
```

This marks the current default microphone input and default system output.
Normal runs also print the device being used before listening starts.

Cheap mode, using 3 second chunks:

```bash
python main.py --mode cheap --chunk-seconds 3
```

Realtime mode:

```bash
python main.py --mode realtime
```

Select a specific input device:

```bash
python main.py --mode cheap --device 1
python main.py --mode realtime --device "Microphone"
```

Capture computer audio instead of the microphone:

```bash
python main.py --mode cheap --source system
python main.py --mode realtime --source system
```

Use this for YouTube, Zoom, Teams, or other audio playing on the same computer.
With `--source system`, `--device` refers to an output device, such as speakers,
headphones, or a virtual cable:

```bash
python main.py --mode cheap --source system --device 5
```

If you want only the other person's Zoom voice, capture system audio and wear
headphones. The microphone source captures you and room sound; the system source
captures what the computer is playing to you.

Skip quiet cheap-mode chunks locally so they are not uploaded:

```bash
python main.py --mode cheap --skip-silence
python main.py --mode cheap --source system --skip-silence --silence-threshold 500
```

`--silence-threshold` is a simple PCM peak threshold. Increase it if quiet noise
is still uploaded; decrease it if quiet speech is skipped.

Recommended commands for Zoom / YouTube / general listening tests:

```bash
python main.py --mode realtime --source system --gain 3 --manual-commit --prompt-file prompt-subtitles.txt --verbose
```

If system audio is clear to you but realtime misses quiet words, increase the
uploaded audio level:

```bash
python main.py --mode realtime --source system --gain 3 --vad-threshold 0.05 --vad-silence-ms 1500 --prompt-file prompt-subtitles.txt
```

If realtime waits too long before showing text, shorten the VAD silence window:

```bash
python main.py --mode realtime --source system --gain 3 --vad-threshold 0.05 --vad-silence-ms 300 --prompt-file prompt-subtitles.txt
```

Use `300` to favor lower latency. Use `700` to `1200` to favor more complete
sentences.

Semantic VAD mode:

```bash
python main.py --mode realtime --source system --gain 3 --vad-mode semantic --semantic-eagerness high --prompt-file prompt-subtitles.txt --verbose
```

`server_vad` cuts audio based on silence. `semantic_vad` asks a model whether
the speaker seems finished based on what was said. `--semantic-eagerness high`
returns transcript chunks faster; `low` waits longer; `auto` behaves like
`medium`.

Manual realtime commit mode:

```bash
python main.py --mode realtime --source system --gain 3 --manual-commit --prompt-file prompt-subtitles.txt --verbose
```

With `--manual-commit`, server VAD is disabled. Press any key in the terminal to
commit the current audio buffer and ask OpenAI to transcribe it. This is useful
for YouTube, Zoom, or continuous audio where automatic silence detection waits
too long.

Automatic VAD version:

```bash
python main.py --mode realtime --source system --gain 3 --vad-threshold 0.05 --vad-silence-ms 1500 --prompt-file prompt-subtitles.txt --verbose
```

Cheap mode version:

```bash
python main.py --mode cheap --source system --chunk-seconds 3 --skip-silence --silence-threshold 500 --prompt-file prompt-subtitles.txt
```

Add transcription context with a prompt:

```bash
python main.py --mode cheap --prompt "Transcribe the spoken audio as accurately as possible. The audio may contain one or more speakers, and some speakers may be quieter than others."
python main.py --mode realtime --prompt-file prompt.txt
```

## Expected Output

Cheap mode prints one final line per chunk:

```text
Listening...
[3.0s audio | 0.8s API] Hello world, this is a test.
[3.0s audio | 0.7s API] I want to compare price and latency.
```

Realtime mode keeps a live terminal panel with recent final lines and one
in-place partial line:

```text
Listening...

[final] Hello world, this is a test.
[partial] I want to compare...
```

## Models

Defaults:

- realtime: `gpt-4o-transcribe`
- cheap: `gpt-4o-transcribe`

Override them:

```bash
python main.py --mode realtime --realtime-model gpt-4o-mini-transcribe
python main.py --mode cheap --cheap-model gpt-4o-mini-transcribe
```

Use `gpt-4o-transcribe` when accuracy matters more. Use
`gpt-4o-mini-transcribe` for lower cost.

Current estimated transcription prices:

- `gpt-4o-transcribe`: about `$0.006 / minute`
- `gpt-4o-mini-transcribe`: about `$0.003 / minute`
- `whisper-1`: about `$0.006 / minute`

## Audio Notes

Cheap mode records mono PCM16 at 16 kHz and wraps each segment as WAV before
uploading it.

Realtime mode records mono PCM16 at 24 kHz because current OpenAI Realtime
transcription WebSocket sessions support `audio/pcm` input at 24 kHz. This is
different from the original target of 16 kHz, but avoids resampling and follows
the current API requirement.

## Cost and Latency Testing

For a simple manual comparison:

1. Run `python main.py --mode cheap --chunk-seconds 2`
2. Repeat with `--chunk-seconds 5`
3. Run `python main.py --mode realtime`
4. Compare:
   - how soon text appears
   - whether partial text is useful
   - final accuracy
   - API usage in the OpenAI dashboard

Cheap mode reports per-chunk API latency directly in the terminal. Realtime mode
is best judged by perceived subtitle delay and final transcript quality.

## API References

- [OpenAI speech-to-text guide](https://platform.openai.com/docs/guides/speech-to-text)
- [OpenAI realtime transcription guide](https://platform.openai.com/docs/guides/realtime-transcription)

## Troubleshooting

If no audio is captured, run:

```bash
python main.py --list-devices
```

Then pass the input device id with `--device`.

If realtime mode connects but prints no transcript, speak for a full sentence and
wait for voice activity detection to finalize the turn. You can make finalization
faster with:

```bash
python main.py --mode realtime --vad-silence-ms 300
```

If you see an authentication error, confirm `OPENAI_API_KEY` is set in the same
terminal session.
