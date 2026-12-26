"""Interactive modal dialogs: Help overlay and Session detail inspector."""

from __future__ import annotations

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from ..charts import PROVIDER_COLORS
from ..models import SessionInfo
from ..pricing import fmt_age, fmt_bytes, fmt_cost, fmt_tokens


class HelpModal(ModalScreen[None]):
    """Keyboard shortcut and configuration reference modal."""

    BINDINGS = [("escape", "dismiss", "Close"), ("?", "dismiss", "Close"), ("q", "dismiss", "Close")]

    def compose(self) -> ComposeResult:
        with Vertical(id="help-dialog"):
            yield Static(self._build_help(), id="help-body")
            yield Button("Close [Esc]", variant="primary", id="close-help")

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.dismiss()

    def _build_help(self) -> Text:
        t = Text()
        t.append("⚡ AITOP — Interactive AI Server Monitor\n", style="bold #38bdf8")
        t.append("Real-time quotas (5h & weekly), token telemetry, charts & logs\n\n", style="#94a3b8")

        keys = [
            ("1 – 5", "Switch views (Overview / Charts / Sessions / Logs / Inspector)"),
            ("r", "Force immediate refresh (AGY CLI + Claude OAuth + Codex API + local)"),
            ("t", "Cycle chart timeframe (1h / 24h / 7d / 30d)"),
            ("f", "Cycle provider filter (All / AGY / Claude / Codex)"),
            ("u", "Toggle quota bar display (% Used vs % Remaining)"),
            ("d", "Toggle compact / detailed quota cards (great for narrow Zellij panes)"),
            ("p", "Pause / resume real-time auto-refresh"),
            ("/", "Focus log search bar (in Live Logs tab)"),
            ("Enter", "Inspect selected session (in Sessions tab)"),
            ("?", "Toggle this help screen"),
            ("q", "Quit aitop"),
        ]
        t.append("KEYBOARD SHORTCUTS\n", style="bold #e2e8f0")
        for k, desc in keys:
            t.append(f"  {k:<8}", style="bold #34d399")
            t.append(f" {desc}\n", style="#cbd5e1")

        t.append("\nDATA SOURCES MONITORED\n", style="bold #e2e8f0")
        t.append("  ◈ AGY    ", style=f"bold {PROVIDER_COLORS['agy']}")
        t.append("agy usage --json · agy conversations list · ~/.gemini/antigravity-cli/brain/*/transcript.jsonl\n", style="#94a3b8")
        t.append("  ✦ Claude ", style=f"bold {PROVIDER_COLORS['claude']}")
        t.append("api.anthropic.com/api/oauth/usage · ~/.claude/projects/**/*.jsonl · history.jsonl · daemon.log\n", style="#94a3b8")
        t.append("  ⬡ Codex  ", style=f"bold {PROVIDER_COLORS['codex']}")
        t.append("chatgpt.com/backend-api/wham/usage · ~/.codex/sessions/**/*.jsonl (auto-detects)\n", style="#94a3b8")
        t.append("  ▤ Store  ", style="bold #c084fc")
        t.append("~/.local/share/aitop/history.db (30-day quota trend SQLite DB)\n", style="#94a3b8")
        return t


class SessionDetailModal(ModalScreen[None]):
    """Detailed popup for a single AI session/conversation."""

    BINDINGS = [("escape", "dismiss", "Close"), ("q", "dismiss", "Close")]

    def __init__(self, session: SessionInfo) -> None:
        super().__init__()
        self._session = session

    def compose(self) -> ComposeResult:
        with Vertical(id="session-dialog"):
            yield Static(self._build_body(), id="session-body")
            yield Button("Close [Esc]", variant="primary", id="close-session")

    def on_button_pressed(self, _event: Button.Pressed) -> None:
        self.dismiss()

    def _build_body(self) -> Text:
        s = self._session
        accent = PROVIDER_COLORS.get(s.provider, "#38bdf8")
        t = Text()
        t.append(f"[{s.provider.upper()}] ", style=f"bold {accent}")
        t.append(f"{s.title}\n\n", style="bold #f8fafc")

        rows = [
            ("Session ID", s.session_id),
            ("Status", s.status.upper()),
            ("Project", s.project or "—"),
            ("Model", s.model or "—"),
            ("Last Activity", f"{fmt_age(s.updated_at)} ({s.updated_at.astimezone().strftime('%Y-%m-%d %H:%M:%S') if s.updated_at else '—'})"),
            ("Turns / Steps", str(s.turns)),
            ("Input Tokens", f"{s.input_tokens:,} ({fmt_tokens(s.input_tokens)})"),
            ("Output Tokens", f"{s.output_tokens:,} ({fmt_tokens(s.output_tokens)})"),
            ("Cache Read", f"{s.cache_read_tokens:,} ({fmt_tokens(s.cache_read_tokens)})"),
            ("Total Tokens", f"{s.total_tokens:,} ({fmt_tokens(s.total_tokens)})"),
            ("Est. Cost", fmt_cost(s.cost_usd)),
            ("Disk Size", fmt_bytes(s.size_bytes)),
        ]
        for k, v in rows:
            t.append(f"  {k:<15}", style="#64748b")
            t.append(f" {v}\n", style="#e2e8f0")

        if s.preview:
            t.append("\nFirst Prompt Preview:\n", style="bold #94a3b8")
            t.append(f"  {s.preview}\n", style="#cbd5e1")
        return t
