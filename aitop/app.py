"""Main Textual interactive TUI application for aitop."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Optional

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Button,
    DataTable,
    Footer,
    Input,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
)

from .charts import PROVIDER_COLORS, quota_color, render_quota_bar, render_sparkline
from .collectors import AgyCollector, ClaudeCollector, CodexCollector, SystemCollector
from .history import HistoryStore
from .models import LogEvent, ProviderSnapshot, SessionInfo, SystemStats, TokenEvent
from .pricing import (
    fmt_age,
    fmt_bytes,
    fmt_cost,
    fmt_countdown,
    fmt_tokens,
    fmt_uptime,
    short_model_name,
)
from .widgets import (
    BrailleQuotaPanel,
    HelpModal,
    ModelSharePanel,
    ProviderQuotaCard,
    SessionDetailModal,
    TelemetryHeader,
    TokenTimelinePanel,
)

_TIMEFRAMES = ["1h", "24h", "7d", "30d"]
_TF_HOURS = {"1h": 1, "24h": 24, "7d": 168, "30d": 720}
_PROVIDERS = ["all", "agy", "claude", "codex"]
_LOG_FILTERS = ["all", "agy", "claude", "codex", "system"]


class AitopApp(App[None]):
    """Real-time interactive AI server monitoring TUI for AGY, Claude, and Codex."""

    TITLE = "aitop"
    CSS_PATH = "styles.tcss"

    BINDINGS = [
        Binding("1", "switch_tab('tab-overview')", "Overview"),
        Binding("2", "switch_tab('tab-charts')", "Charts"),
        Binding("3", "switch_tab('tab-sessions')", "Sessions"),
        Binding("4", "switch_tab('tab-logs')", "Logs"),
        Binding("5", "switch_tab('tab-inspector')", "Inspector"),
        Binding("r", "force_refresh", "Refresh"),
        Binding("t", "cycle_timeframe", "Timeframe"),
        Binding("f", "cycle_provider", "Filter"),
        Binding("u", "toggle_remaining", "%Used/Left"),
        Binding("d", "toggle_compact", "Compact"),
        Binding("p", "toggle_pause", "Pause"),
        Binding("/", "focus_search", "Search", show=False),
        Binding("escape", "blur_search", "Unfocus", show=False),
        Binding("?", "show_help", "Help"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(self, local_interval: float = 3.0, remote_interval: float = 30.0) -> None:
        super().__init__()
        self.local_interval = max(1.0, local_interval)
        self.remote_interval = max(10.0, remote_interval)

        self.history = HistoryStore()
        self.agy = AgyCollector(store=self.history)
        self.claude = ClaudeCollector(store=self.history)
        self.codex = CodexCollector(store=self.history)
        self.sys_collector = SystemCollector()

        self.snapshots: dict[str, ProviderSnapshot] = {}
        self.sys_stats: Optional[SystemStats] = None
        self.quota_history: dict[str, list[tuple[int, float]]] = {}
        self._sessions_list: list[SessionInfo] = []
        self._system_logs: list[LogEvent] = [
            LogEvent(
                timestamp=datetime.now(timezone.utc),
                provider="system",
                level="INFO",
                source="aitop",
                message="aitop started — polling AGY, Claude, Codex & server telemetry",
            )
        ]

        # UI state
        self.timeframe: str = "24h"
        self.provider_filter: str = "all"
        self.log_provider_filter: str = "all"
        self.log_search_query: str = ""
        self.show_remaining: bool = False
        self.compact_cards: bool = False
        self.paused: bool = False
        self._syncing_remote: bool = False
        self._last_activity_sig: str = ""
        self._last_logs_sig: str = ""

    def compose(self) -> ComposeResult:
        yield TelemetryHeader(id="telemetry-header")

        with TabbedContent(initial="tab-overview", id="main-tabs"):
            # TAB 1: OVERVIEW
            with TabPane("1 Overview", id="tab-overview"):
                with VerticalScroll(id="overview-scroll"):
                    with Horizontal(id="quota-row"):
                        yield ProviderQuotaCard("agy", id="card-agy")
                        yield ProviderQuotaCard("claude", id="card-claude")
                        yield ProviderQuotaCard("codex", id="card-codex")
                    with Horizontal(id="overview-charts-row"):
                        yield TokenTimelinePanel(id="overview-timeline")
                        yield BrailleQuotaPanel(id="overview-right-chart")
                    with Vertical(id="overview-activity-box"):
                        yield Static(
                            "⚡ LIVE ACTIVITY FEED  (press 4 for full searchable logs · ? for help)",
                            id="overview-activity-title",
                        )
                        yield RichLog(
                            id="overview-activity-log",
                            highlight=False,
                            markup=False,
                            wrap=True,
                            auto_scroll=False,
                        )

            # TAB 2: CHARTS & ANALYTICS
            with TabPane("2 Charts", id="tab-charts"):
                with Horizontal(classes="toolbar-row"):
                    yield Static("Window:", classes="toolbar-label")
                    for tf in _TIMEFRAMES:
                        cls = "filter-btn -active" if tf == self.timeframe else "filter-btn"
                        yield Button(tf.upper(), id=f"tf-{tf}", classes=cls)
                    yield Static("  Provider:", classes="toolbar-label")
                    for prov in _PROVIDERS:
                        cls = "filter-btn -active" if prov == self.provider_filter else "filter-btn"
                        yield Button(prov.upper(), id=f"pf-{prov}", classes=cls)
                with Horizontal(id="analytics-charts-top"):
                    yield TokenTimelinePanel(id="analytics-timeline")
                    yield BrailleQuotaPanel(id="analytics-quota-braille")
                with Horizontal(id="analytics-bottom"):
                    yield ModelSharePanel(id="analytics-model-bars")
                    with Vertical(id="analytics-model-table-wrap"):
                        yield Static("📋 MODEL BREAKDOWN & EFFICIENCY", classes="section-title")
                        yield DataTable(id="model-table", zebra_stripes=True)

            # TAB 3: SESSIONS & SERVER
            with TabPane("3 Sessions", id="tab-sessions"):
                with Vertical(id="sessions-split"):
                    with Vertical(id="sessions-table-box"):
                        yield Static(
                            "💬 AI SESSIONS & CONVERSATIONS  (press Enter on a row for details)",
                            classes="section-title",
                        )
                        yield DataTable(id="sessions-table", zebra_stripes=True, cursor_type="row")
                    with Vertical(id="server-box"):
                        yield Static("", id="server-stats-bar")
                        yield DataTable(id="procs-table", zebra_stripes=True)

            # TAB 4: LIVE LOGS
            with TabPane("4 Logs", id="tab-logs"):
                with Horizontal(classes="toolbar-row"):
                    yield Static("Source:", classes="toolbar-label")
                    for lf in _LOG_FILTERS:
                        cls = "filter-btn -active" if lf == self.log_provider_filter else "filter-btn"
                        yield Button(lf.upper(), id=f"lf-{lf}", classes=cls)
                    yield Input(placeholder="Search logs (/) …", id="log-search")
                with Vertical(id="log-stream-wrap"):
                    yield RichLog(
                        id="full-log-view",
                        highlight=False,
                        markup=False,
                        wrap=True,
                        auto_scroll=False,
                    )

            # TAB 5: INSPECTOR
            with TabPane("5 Inspector", id="tab-inspector"):
                with VerticalScroll(id="inspector-scroll"):
                    yield Static("Loading provider diagnostics…", id="inspector-body")

        yield Footer()

    def on_mount(self) -> None:
        # Configure DataTable columns
        mt = self.query_one("#model-table", DataTable)
        mt.add_columns("Provider", "Model", "Turns", "Input", "Output", "Cache", "Hit%", "Est$")

        st = self.query_one("#sessions-table", DataTable)
        st.add_columns("Prov", "Status", "Title", "Model", "Turns", "Tokens", "Est$", "Updated")

        pt = self.query_one("#procs-table", DataTable)
        pt.add_columns("PID", "Prov", "Process", "CPU%", "Mem", "Uptime", "Command")

        # Initial fast local collect + async remote API fetch
        self.run_worker(self._initial_boot(), exclusive=False)

        # Periodic timers
        self.set_interval(self.local_interval, self._tick_local)
        self.set_interval(self.remote_interval, self._tick_remote)
        self.set_interval(1.0, self._tick_clock)

    async def _initial_boot(self) -> None:
        await self._collect_local_async()
        self._refresh_all_views()
        await self._collect_remote_async()

    def _tick_clock(self) -> None:
        # Keep header clock and quota reset countdowns alive every second
        self.query_one("#telemetry-header", TelemetryHeader).update_state(
            self.snapshots,
            self.sys_stats,
            paused=self.paused,
            syncing=self._syncing_remote,
            show_remaining=self.show_remaining,
        )
        for cid in ("#card-agy", "#card-claude", "#card-codex"):
            card = self.query_one(cid, ProviderQuotaCard)
            if card._snapshot is not None:
                card.refresh()

    def _tick_local(self) -> None:
        if not self.paused:
            self.run_worker(self._collect_local_and_render(), exclusive=False)

    def _tick_remote(self) -> None:
        if not self.paused and not self._syncing_remote:
            self.run_worker(self._collect_remote_async(), exclusive=False)

    async def _collect_local_and_render(self) -> None:
        await self._collect_local_async()
        self._refresh_all_views()

    async def _collect_local_async(self) -> None:
        agy_snap, claude_snap, codex_snap, sys_snap = await asyncio.gather(
            asyncio.to_thread(self.agy.collect_local),
            asyncio.to_thread(self.claude.collect_local),
            asyncio.to_thread(self.codex.collect_local),
            asyncio.to_thread(self.sys_collector.collect),
        )
        self.snapshots = {
            "agy": agy_snap,
            "claude": claude_snap,
            "codex": codex_snap,
        }
        self.sys_stats = sys_snap
        await asyncio.to_thread(self.history.record_snapshots, self.snapshots)
        hours = _TF_HOURS.get(self.timeframe, 24)
        self.quota_history = await asyncio.to_thread(self.history.get_quota_series, hours)

    async def _collect_remote_async(self, force: bool = False) -> None:
        if self._syncing_remote:
            return
        self._syncing_remote = True
        self._tick_clock()
        try:
            await asyncio.gather(
                asyncio.to_thread(self.agy.refresh_remote, force),
                asyncio.to_thread(self.claude.refresh_remote, force),
                asyncio.to_thread(self.codex.refresh_remote, force),
            )
            await self._collect_local_async()
        finally:
            self._syncing_remote = False
            self._refresh_all_views()

    def _all_token_events(self) -> list[TokenEvent]:
        evs: list[TokenEvent] = []
        for snap in self.snapshots.values():
            evs.extend(snap.token_events)
        return evs

    def _all_logs(self) -> list[LogEvent]:
        logs: list[LogEvent] = list(self._system_logs)
        for snap in self.snapshots.values():
            logs.extend(snap.logs)
        logs.sort(key=lambda e: e.timestamp, reverse=True)
        return logs

    def _refresh_all_views(self) -> None:
        # 1. Header
        self._tick_clock()

        # 2. Quota Cards
        for prov, cid in (("agy", "#card-agy"), ("claude", "#card-claude"), ("codex", "#card-codex")):
            snap = self.snapshots.get(prov)
            if snap:
                self.query_one(cid, ProviderQuotaCard).update_snapshot(
                    snap, show_remaining=self.show_remaining, compact=self.compact_cards
                )

        # 3. Charts (Overview + Analytics)
        all_events = self._all_token_events()
        hours = _TF_HOURS.get(self.timeframe, 24)

        self.query_one("#overview-timeline", TokenTimelinePanel).update_data(
            all_events, timeframe=self.timeframe, provider_filter=self.provider_filter
        )
        self.query_one("#overview-right-chart", BrailleQuotaPanel).update_data(
            self.quota_history, self.snapshots, hours=hours, provider_filter=self.provider_filter
        )
        self.query_one("#analytics-timeline", TokenTimelinePanel).update_data(
            all_events, timeframe=self.timeframe, provider_filter=self.provider_filter
        )
        self.query_one("#analytics-quota-braille", BrailleQuotaPanel).update_data(
            self.quota_history, self.snapshots, hours=hours, provider_filter=self.provider_filter
        )
        self.query_one("#analytics-model-bars", ModelSharePanel).update_data(
            all_events, provider_filter=self.provider_filter
        )

        # 4. Model table
        self._update_model_table(all_events)

        # 5. Sessions & Server
        self._update_sessions_and_server()

        # 6. Logs (Overview activity tail + Full log viewer)
        all_logs = self._all_logs()
        self._update_activity_tail(all_logs)
        self._update_full_logs(all_logs)

        # 7. Inspector
        self._update_inspector()

    def _format_log_line(self, ev: LogEvent) -> Text:
        ts_str = ev.timestamp.astimezone().strftime("%H:%M:%S")
        pcol = PROVIDER_COLORS.get(ev.provider, "#94a3b8")
        lvl_col = {
            "ERROR": "#f43f5e",
            "WARN": "#facc15",
            "TOKEN": "#38bdf8",
            "CMD": "#c084fc",
            "INFO": "#64748b",
        }.get(ev.level, "#94a3b8")

        line = Text()
        line.append(f"{ts_str} ", style="#475569")
        line.append(f"[{ev.provider.upper():<6}] ", style=f"bold {pcol}")
        line.append(f"{ev.level:<5} ", style=f"bold {lvl_col}")
        if ev.model:
            line.append(f"{short_model_name(ev.model)} ", style="#94a3b8")
        elif ev.source:
            line.append(f"{ev.source:<10} ", style="#64748b")
        if ev.tokens > 0:
            line.append(f"+{fmt_tokens(ev.tokens):<6} ", style="bold #34d399")
        line.append(ev.message, style="#e2e8f0")
        return line

    def _update_activity_tail(self, logs: list[LogEvent]) -> None:
        subset = [
            ev
            for ev in logs
            if self.provider_filter == "all" or ev.provider == self.provider_filter
        ][:30]
        sig = "|".join(f"{e.timestamp.timestamp():.1f}:{e.provider}:{e.message[:20]}" for e in subset[:8])
        if sig == self._last_activity_sig:
            return
        self._last_activity_sig = sig
        rlog = self.query_one("#overview-activity-log", RichLog)
        rlog.clear()
        for ev in subset:
            rlog.write(self._format_log_line(ev))

    def _update_full_logs(self, logs: list[LogEvent]) -> None:
        q = self.log_search_query.strip().lower()
        filtered: list[LogEvent] = []
        for ev in logs:
            if self.log_provider_filter != "all" and ev.provider != self.log_provider_filter:
                continue
            if q:
                hay = f"{ev.provider} {ev.level} {ev.source} {ev.model} {ev.message}".lower()
                if q not in hay:
                    continue
            filtered.append(ev)
            if len(filtered) >= 220:
                break

        sig = f"{self.log_provider_filter}|{q}|{len(filtered)}|" + "|".join(
            f"{e.timestamp.timestamp():.1f}:{e.message[:16]}" for e in filtered[:6]
        )
        if sig == self._last_logs_sig:
            return
        self._last_logs_sig = sig
        rlog = self.query_one("#full-log-view", RichLog)
        rlog.clear()
        if not filtered:
            rlog.write(Text("No log events match the current filter.", style="#64748b"))
            return
        for ev in filtered:
            rlog.write(self._format_log_line(ev))

    def _update_model_table(self, events: list[TokenEvent]) -> None:
        agg: dict[tuple[str, str], dict[str, float]] = {}
        for ev in events:
            if self.provider_filter != "all" and ev.provider != self.provider_filter:
                continue
            key = (ev.provider, ev.model or ev.provider)
            row = agg.setdefault(
                key,
                {"turns": 0, "in": 0, "out": 0, "cache": 0, "cost": 0.0},
            )
            row["turns"] += 1
            row["in"] += ev.input_tokens
            row["out"] += ev.output_tokens + ev.reasoning_tokens
            row["cache"] += ev.cache_read_tokens
            row["cost"] += ev.cost_usd

        table = self.query_one("#model-table", DataTable)
        table.clear()
        sorted_rows = sorted(
            agg.items(),
            key=lambda kv: kv[1]["in"] + kv[1]["out"] + kv[1]["cache"],
            reverse=True,
        )
        for (prov, model), st in sorted_rows[:25]:
            denom = st["in"] + st["cache"]
            hit_pct = (st["cache"] / denom * 100.0) if denom > 0 else 0.0
            pcol = PROVIDER_COLORS.get(prov, "#e2e8f0")
            table.add_row(
                Text(prov.upper(), style=f"bold {pcol}"),
                short_model_name(model),
                str(int(st["turns"])),
                fmt_tokens(st["in"]),
                fmt_tokens(st["out"]),
                fmt_tokens(st["cache"]),
                f"{hit_pct:4.0f}%",
                fmt_cost(st["cost"]),
            )

    def _update_sessions_and_server(self) -> None:
        # Sessions table
        all_sess: list[SessionInfo] = []
        for snap in self.snapshots.values():
            if self.provider_filter != "all" and snap.provider != self.provider_filter:
                continue
            all_sess.extend(snap.sessions)
        all_sess.sort(
            key=lambda s: s.updated_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        self._sessions_list = all_sess[:80]

        st = self.query_one("#sessions-table", DataTable)
        prev_row = st.cursor_row
        st.clear()
        for idx, s in enumerate(self._sessions_list):
            pcol = PROVIDER_COLORS.get(s.provider, "#e2e8f0")
            stat_txt = (
                Text("● active", style="bold #22c55e")
                if s.status == "active"
                else Text("○ idle", style="#64748b")
            )
            title = s.title if len(s.title) <= 44 else s.title[:43] + "…"
            st.add_row(
                Text(s.provider.upper(), style=f"bold {pcol}"),
                stat_txt,
                title,
                short_model_name(s.model) if s.model else "—",
                str(s.turns) if s.turns else "—",
                fmt_tokens(s.total_tokens) if s.total_tokens else fmt_bytes(s.size_bytes),
                fmt_cost(s.cost_usd) if s.cost_usd > 0 else "—",
                fmt_age(s.updated_at),
                key=str(idx),
            )
        if 0 <= prev_row < len(self._sessions_list):
            try:
                st.move_cursor(row=prev_row)
            except Exception:
                pass

        # Server stats & processes
        if self.sys_stats:
            ss = self.sys_stats
            hdr = Text()
            hdr.append(f"🖥  SERVER HEALTH ({ss.hostname})  ", style="bold #e2e8f0")
            hdr.append("CPU ", style="#64748b")
            hdr.append_text(render_quota_bar(ss.cpu_percent, 100 - ss.cpu_percent, width=12))
            hdr.append(f" {ss.cpu_percent:4.1f}% ({ss.cpu_count}c)   ", style="#cbd5e1")
            hdr.append("RAM ", style="#64748b")
            hdr.append_text(render_quota_bar(ss.mem_percent, 100 - ss.mem_percent, width=12))
            hdr.append(
                f" {ss.mem_used_gb:.1f}/{ss.mem_total_gb:.1f}GB ({ss.mem_percent:.0f}%)   ",
                style="#cbd5e1",
            )
            hdr.append(
                f"Load {ss.load_avg[0]:.2f} {ss.load_avg[1]:.2f} {ss.load_avg[2]:.2f} · Up {fmt_uptime(ss.uptime_seconds)}",
                style="#64748b",
            )
            self.query_one("#server-stats-bar", Static).update(hdr)

            pt = self.query_one("#procs-table", DataTable)
            pt.clear()
            for p in ss.ai_processes:
                pcol = PROVIDER_COLORS.get(p.provider, "#94a3b8")
                pt.add_row(
                    str(p.pid),
                    Text(p.provider.upper(), style=f"bold {pcol}"),
                    p.name,
                    f"{p.cpu_percent:4.1f}%",
                    f"{p.memory_mb:6.1f} MB",
                    fmt_uptime(p.uptime_seconds),
                    p.cmdline[:68],
                )

    def _update_inspector(self) -> None:
        now = datetime.now(timezone.utc)
        t = Text()
        t.append("🔍 PROVIDER DIAGNOSTICS & QUOTA INSPECTOR\n", style="bold #38bdf8")
        t.append(
            f"History DB: {self.history.db_path}  ·  Local poll: {self.local_interval:.0f}s  ·  API poll: {self.remote_interval:.0f}s\n\n",
            style="#64748b",
        )

        for prov in ("agy", "claude", "codex"):
            snap = self.snapshots.get(prov)
            if not snap:
                continue
            accent = PROVIDER_COLORS.get(prov, "#38bdf8")
            t.append(f"━━ {snap.display_name} [{snap.status.upper()}] ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━\n", style=f"bold {accent}")
            t.append(f"  Plan / Auth : {snap.plan}  ·  {snap.auth_detail}\n", style="#cbd5e1")
            t.append(f"  Data Path   : {snap.data_dir}\n", style="#94a3b8")
            if snap.last_api_sync:
                lat = (
                    f" ({snap.api_latency_ms:.0f}ms)"
                    if snap.api_latency_ms is not None
                    else " (cached)"
                )
                sync_info = f"{fmt_age(snap.last_api_sync, now)}{lat}"
            else:
                sync_info = "not synced yet"
            t.append(f"  API Sync    : {sync_info}", style="#94a3b8")
            if snap.api_error:
                t.append(f"  ⚠ {snap.api_error}", style="#facc15")
            t.append("\n")

            if snap.extra_meta:
                meta_str = " · ".join(f"{k}={v}" for k, v in snap.extra_meta.items())
                t.append(f"  Metadata    : {meta_str}\n", style="#64748b")

            t.append(
                f"  Tokens      : Today {fmt_tokens(snap.tokens_today)} | 5h {fmt_tokens(snap.tokens_5h)} | "
                f"7d {fmt_tokens(snap.tokens_7d)} | All {fmt_tokens(snap.total_tokens)} "
                f"(In {fmt_tokens(snap.total_input_tokens)}, Out {fmt_tokens(snap.total_output_tokens)}, "
                f"Cache {fmt_tokens(snap.total_cache_read_tokens)}) | Est {fmt_cost(snap.total_cost_usd)}\n",
                style="#e2e8f0",
            )

            if snap.quotas:
                t.append("  Quota Buckets:\n", style="bold #cbd5e1")
                for q in snap.quotas:
                    col = quota_color(q.used_percent, q.computed_severity, disabled=q.disabled)
                    reset_abs = (
                        q.resets_at.astimezone().strftime("%Y-%m-%d %H:%M %Z")
                        if q.resets_at
                        else "—"
                    )
                    reset_cd = fmt_countdown(q.resets_at, now)
                    t.append(f"    • {q.group:<16} {q.label:<14} ", style="#cbd5e1")
                    t.append_text(
                        render_quota_bar(
                            q.used_percent,
                            q.remaining_percent,
                            width=18,
                            show_remaining=self.show_remaining,
                            severity=q.computed_severity,
                            disabled=q.disabled,
                        )
                    )
                    if q.disabled:
                        t.append(
                            f" LOCKED ({q.disabled_reason or 'Disabled'})",
                            style="bold #f43f5e",
                        )
                        t.append("\n")
                    else:
                        t.append(
                            f" {q.used_percent:5.1f}% used ({q.remaining_percent:5.1f}% left)",
                            style=f"bold {col}",
                        )
                        t.append(f"  ↻ {reset_cd} ({reset_abs})\n", style="#64748b")
                    # Sparkline from SQLite history if available
                    hist_pts = self.quota_history.get(q.bucket_id) or []
                    if len(hist_pts) >= 2:
                        t.append("      trend: ", style="#475569")
                        t.append_text(
                            render_sparkline([p[1] for p in hist_pts], width=28, color=accent, fixed_max=100.0)
                        )
                        t.append(f" ({len(hist_pts)} samples)\n", style="#475569")
            else:
                t.append("  Quota Buckets: None detected yet\n", style="#64748b")

            if snap.breakdown:
                bd = " · ".join(f"{b.label}: {b.percent:.0f}%" for b in snap.breakdown)
                t.append(f"  7d Breakdown: {bd}\n", style="#94a3b8")
            t.append("\n")

        self.query_one("#inspector-body", Static).update(t)

    # ── Event handlers ──────────────────────────────────────────────────────

    def on_provider_quota_card_selected(self, event: ProviderQuotaCard.Selected) -> None:
        self.provider_filter = event.provider if self.provider_filter != event.provider else "all"
        self._sync_filter_buttons()
        self._refresh_all_views()
        self.notify(f"Filter: {self.provider_filter.upper()}", timeout=1.5)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("tf-"):
            self.timeframe = bid[3:]
            self._sync_filter_buttons()
            self.run_worker(self._reload_history_and_render(), exclusive=False)
        elif bid.startswith("pf-"):
            self.provider_filter = bid[3:]
            self._sync_filter_buttons()
            self._refresh_all_views()
        elif bid.startswith("lf-"):
            self.log_provider_filter = bid[3:]
            self._sync_filter_buttons()
            self._last_logs_sig = ""
            self._update_full_logs(self._all_logs())

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "log-search":
            self.log_search_query = event.value
            self._last_logs_sig = ""
            self._update_full_logs(self._all_logs())

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "sessions-table" and event.row_key.value is not None:
            try:
                idx = int(event.row_key.value)
                if 0 <= idx < len(self._sessions_list):
                    self.push_screen(SessionDetailModal(self._sessions_list[idx]))
            except ValueError:
                pass

    async def _reload_history_and_render(self) -> None:
        hours = _TF_HOURS.get(self.timeframe, 24)
        self.quota_history = await asyncio.to_thread(self.history.get_quota_series, hours)
        self._refresh_all_views()

    def _sync_filter_buttons(self) -> None:
        for tf in _TIMEFRAMES:
            btn = self.query_one(f"#tf-{tf}", Button)
            btn.set_class(tf == self.timeframe, "-active")
        for prov in _PROVIDERS:
            btn = self.query_one(f"#pf-{prov}", Button)
            btn.set_class(prov == self.provider_filter, "-active")
        for lf in _LOG_FILTERS:
            btn = self.query_one(f"#lf-{lf}", Button)
            btn.set_class(lf == self.log_provider_filter, "-active")

    # ── Keyboard Actions ────────────────────────────────────────────────────

    def action_switch_tab(self, tab_id: str) -> None:
        self.query_one("#main-tabs", TabbedContent).active = tab_id

    def action_force_refresh(self) -> None:
        self.notify("Force refreshing live quotas & logs…", timeout=1.8)
        self.run_worker(self._collect_remote_async(force=True), exclusive=False)

    def action_cycle_timeframe(self) -> None:
        idx = (_TIMEFRAMES.index(self.timeframe) + 1) % len(_TIMEFRAMES)
        self.timeframe = _TIMEFRAMES[idx]
        self._sync_filter_buttons()
        self.notify(f"Chart window: {self.timeframe.upper()}", timeout=1.5)
        self.run_worker(self._reload_history_and_render(), exclusive=False)

    def action_cycle_provider(self) -> None:
        idx = (_PROVIDERS.index(self.provider_filter) + 1) % len(_PROVIDERS)
        self.provider_filter = _PROVIDERS[idx]
        self._sync_filter_buttons()
        self._refresh_all_views()
        self.notify(f"Provider filter: {self.provider_filter.upper()}", timeout=1.5)

    def action_toggle_remaining(self) -> None:
        self.show_remaining = not self.show_remaining
        self._refresh_all_views()
        mode = "% Remaining" if self.show_remaining else "% Used"
        self.notify(f"Quota bars: {mode}", timeout=1.5)

    def action_toggle_compact(self) -> None:
        self.compact_cards = not self.compact_cards
        self._refresh_all_views()
        self.notify("Compact cards: ON" if self.compact_cards else "Compact cards: OFF", timeout=1.5)

    def action_toggle_pause(self) -> None:
        self.paused = not self.paused
        self._tick_clock()
        self.notify("Auto-refresh PAUSED" if self.paused else "Auto-refresh RESUMED", timeout=1.5)

    def action_focus_search(self) -> None:
        self.query_one("#main-tabs", TabbedContent).active = "tab-logs"
        self.query_one("#log-search", Input).focus()

    def action_blur_search(self) -> None:
        if isinstance(self.focused, Input):
            self.set_focus(None)

    def action_show_help(self) -> None:
        self.push_screen(HelpModal())
