"""CLI entry point for aitop (interactive TUI + --once snapshot mode)."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from . import __version__
from .charts import PROVIDER_COLORS, quota_color, render_quota_bar
from .collectors import AgyCollector, ClaudeCollector, CodexCollector, SystemCollector
from .history import HistoryStore
from .pricing import fmt_cost, fmt_countdown, fmt_tokens


def _run_once(show_remaining: bool = False) -> None:
    console = Console()
    store = HistoryStore()
    agy = AgyCollector(store=store)
    claude = ClaudeCollector(store=store)
    codex = CodexCollector(store=store)
    sysc = SystemCollector()

    with ThreadPoolExecutor(max_workers=4) as ex:
        f_agy = ex.submit(agy.refresh_remote, True)
        f_claude = ex.submit(claude.refresh_remote, False)
        f_codex = ex.submit(codex.refresh_remote, False)
        f_sys = ex.submit(sysc.collect)
        f_agy.result()
        f_claude.result()
        f_codex.result()
        sys_stats = f_sys.result()

    snaps = [agy.collect_local(), claude.collect_local(), codex.collect_local()]
    now = datetime.now(timezone.utc)

    table = Table(
        title=f"⚡ aitop v{__version__} — {sys_stats.hostname} (CPU {sys_stats.cpu_percent:.1f}% · RAM {sys_stats.mem_percent:.0f}%)",
        border_style="#334155",
        header_style="bold #38bdf8",
        box=None,
        pad_edge=False,
        padding=(0, 1),
    )
    table.add_column("Prov", no_wrap=True)
    table.add_column("State", no_wrap=True)
    table.add_column("Window", no_wrap=True)
    table.add_column("Quota", no_wrap=True)
    table.add_column("Reset", no_wrap=True, justify="right")
    table.add_column("Today", no_wrap=True, justify="right")
    table.add_column("Est$", no_wrap=True, justify="right")

    for snap in snaps:
        pcol = PROVIDER_COLORS.get(snap.provider, "#e2e8f0")
        tok_col = fmt_tokens(snap.tokens_today)
        short_name = {"agy": "AGY", "claude": "Claude", "codex": "Codex"}.get(snap.provider, snap.display_name)
        st_lbl = {
            "live": Text("LIVE", style="bold #22c55e"),
            "stale": Text("CACHE", style="bold #facc15"),
            "local-only": Text("LOCAL", style="#38bdf8"),
            "standby": Text("WAIT", style="#64748b"),
        }.get(snap.status, Text(snap.status.upper(), style="#94a3b8"))

        if snap.quotas:
            for idx, q in enumerate(snap.quotas):
                bar = render_quota_bar(
                    q.used_percent,
                    q.remaining_percent,
                    width=10,
                    show_remaining=show_remaining,
                    severity=q.computed_severity,
                    disabled=q.disabled,
                )
                qcell = Text()
                qcell.append_text(bar)
                if q.disabled:
                    qcell.append(" LOCKED", style="bold #f43f5e")
                else:
                    pct = q.remaining_percent if show_remaining else q.used_percent
                    lbl = "left" if show_remaining else "used"
                    qcell.append(
                        f" {pct:5.1f}% {lbl}",
                        style=f"bold {quota_color(q.used_percent, q.computed_severity)}",
                    )
                short_grp = q.group.replace(" (Claude/GPT)", "").replace(" Plan", "").replace(" Rate Limit", "")
                win_lbl = "7d" if q.window == "weekly" else q.window
                table.add_row(
                    Text(short_name, style=f"bold {pcol}") if idx == 0 else "",
                    st_lbl if idx == 0 else "",
                    f"{short_grp} {win_lbl}",
                    qcell,
                    fmt_countdown(q.resets_at, now),
                    tok_col if idx == 0 else "",
                    fmt_cost(snap.total_cost_usd) if idx == 0 else "",
                )
        else:
            table.add_row(
                Text(short_name, style=f"bold {pcol}"),
                st_lbl,
                "—",
                Text((snap.status_detail or "No data")[:22], style="#64748b"),
                "—",
                tok_col,
                fmt_cost(snap.total_cost_usd),
            )

    console.print(Panel(table, border_style="#1e293b", padding=(0, 1)))


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="aitop",
        description="Real-time interactive AI server monitor TUI for AGY, Claude, and Codex",
    )
    parser.add_argument("--version", action="version", version=f"aitop {__version__}")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Print a one-shot Rich table snapshot to stdout and exit",
    )
    parser.add_argument(
        "--remaining",
        action="store_true",
        help="Show %% Remaining instead of %% Used by default",
    )
    parser.add_argument(
        "--refresh",
        type=float,
        default=3.0,
        help="Local log/process refresh interval in seconds (default: 3.0)",
    )
    parser.add_argument(
        "--api-refresh",
        type=float,
        default=30.0,
        help="Remote quota API refresh interval in seconds (default: 30.0)",
    )
    args = parser.parse_args()

    if args.once:
        _run_once(show_remaining=args.remaining)
        return

    from .app import AitopApp

    app = AitopApp(local_interval=args.refresh, remote_interval=args.api_refresh)
    app.show_remaining = args.remaining
    app.run()


if __name__ == "__main__":
    main()
