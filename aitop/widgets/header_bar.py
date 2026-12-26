"""Top real-time KPI telemetry strip widget."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from rich.text import Text
from textual.widgets import Static

from ..models import ProviderSnapshot, SystemStats
from ..pricing import fmt_cost, fmt_tokens


class TelemetryHeader(Static):
    """Single-line (or compact) top KPI telemetry strip."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._snapshots: dict[str, ProviderSnapshot] = {}
        self._sys: Optional[SystemStats] = None
        self._paused: bool = False
        self._syncing: bool = False
        self._show_remaining: bool = False

    def update_state(
        self,
        snapshots: dict[str, ProviderSnapshot],
        sys_stats: Optional[SystemStats],
        paused: bool = False,
        syncing: bool = False,
        show_remaining: bool = False,
    ) -> None:
        self._snapshots = snapshots
        self._sys = sys_stats
        self._paused = paused
        self._syncing = syncing
        self._show_remaining = show_remaining
        self.refresh()

    def render(self) -> Text:
        now_local = datetime.now().strftime("%H:%M:%S")
        tok_today = sum(s.tokens_today for s in self._snapshots.values())
        tok_5h = sum(s.tokens_5h for s in self._snapshots.values())
        total_cost = sum(s.total_cost_usd for s in self._snapshots.values())
        active_sess = sum(s.active_sessions for s in self._snapshots.values())
        n_procs = len(self._sys.ai_processes) if self._sys else 0
        host = self._sys.hostname if self._sys else "server"
        cpu = self._sys.cpu_percent if self._sys else 0.0
        mem = self._sys.mem_percent if self._sys else 0.0

        t = Text()
        t.append(" ⚡ AITOP ", style="bold #0b1120 on #38bdf8")
        t.append(f" {host} ", style="bold #e2e8f0 on #1e293b")
        t.append(" │ ", style="#334155")

        if self._paused:
            t.append("⏸ PAUSED", style="bold #facc15")
        elif self._syncing:
            t.append("↻ SYNC", style="bold #38bdf8")
        else:
            t.append("● LIVE", style="bold #22c55e")

        t.append(" │ ", style="#334155")
        t.append("TODAY ", style="#64748b")
        t.append(fmt_tokens(tok_today), style="bold #f8fafc")

        t.append("  5H ", style="#64748b")
        t.append(fmt_tokens(tok_5h), style="bold #38bdf8")

        t.append("  EST ", style="#64748b")
        t.append(fmt_cost(total_cost), style="bold #34d399")

        t.append(" │ ", style="#334155")
        t.append("SESS ", style="#64748b")
        t.append(f"{active_sess}", style="bold #c084fc")
        t.append("  PROCS ", style="#64748b")
        t.append(f"{n_procs}", style="bold #fb923c")

        t.append(" │ ", style="#334155")
        cpu_col = "#f43f5e" if cpu >= 85 else "#facc15" if cpu >= 60 else "#94a3b8"
        mem_col = "#f43f5e" if mem >= 85 else "#facc15" if mem >= 60 else "#94a3b8"
        t.append("CPU ", style="#64748b")
        t.append(f"{cpu:4.1f}%", style=cpu_col)
        t.append(" RAM ", style="#64748b")
        t.append(f"{mem:4.1f}%", style=mem_col)

        t.append(" │ ", style="#334155")
        mode_lbl = "REM%" if self._show_remaining else "USED%"
        t.append(f"[{mode_lbl}] ", style="#94a3b8")
        t.append(now_local, style="bold #e2e8f0")
        return t
