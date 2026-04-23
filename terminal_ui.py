from __future__ import annotations

import sys
from collections import deque

from rich.console import Console
from rich.live import Live
from rich.panel import Panel
from rich.text import Text


class RealtimeTerminalUI:
    def __init__(self, history_size: int = 8):
        self.console = Console()
        self.history: deque[str] = deque(maxlen=history_size)
        self.partial = ""
        self.status = "Listening..."
        self._live: Live | None = None

    def __enter__(self) -> "RealtimeTerminalUI":
        self._live = Live(self._render(), console=self.console, refresh_per_second=8)
        self._live.__enter__()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._live is not None:
            self._live.__exit__(exc_type, exc, tb)

    def update_partial(self, text: str) -> None:
        self.partial = text
        self.refresh()

    def add_final(self, text: str) -> None:
        clean = text.strip()
        if clean:
            self.history.append(clean)
        self.partial = ""
        self.refresh()

    def set_status(self, text: str) -> None:
        self.status = text
        self.refresh()

    def refresh(self) -> None:
        if self._live is not None:
            self._live.update(self._render())

    def _render(self) -> Panel:
        body = Text()
        body.append(self.status + "\n\n", style="bold green")
        for line in self.history:
            body.append("[final] ", style="bold cyan")
            body.append(line + "\n")
        if self.partial:
            body.append("[partial] ", style="bold yellow")
            body.append(self.partial)
        else:
            body.append("[partial] ", style="bold yellow")
        return Panel(body, title="OpenAI realtime subtitles", border_style="blue")


class CheapTerminalUI:
    def __init__(self):
        self.console = Console()

    def start(self) -> None:
        self.console.print("[bold green]Listening...[/bold green]")

    def print_result(self, audio_seconds: float, api_seconds: float, text: str) -> None:
        clean = text.strip()
        if not clean:
            clean = "(no speech detected)"
        self.console.print(
            f"[cyan][{audio_seconds:.1f}s audio | {api_seconds:.1f}s API][/cyan] {clean}"
        )

    def print_skipped(self, audio_seconds: float, threshold: int) -> None:
        self.console.print(
            f"[dim][{audio_seconds:.1f}s audio | skipped locally | peak < {threshold}][/dim]"
        )

    def print_error(self, message: str) -> None:
        print(f"[error] {message}", file=sys.stderr)
