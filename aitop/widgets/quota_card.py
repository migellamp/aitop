"""Interactive Provider Quota Card widget for AGY, Claude, and Codex."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from rich.text import Text
from textual.message import Message
from textual.widgets import Static

from ..charts import PROVIDER_COLORS, quota_color, render_quota_bar
from ..models import ProviderSnapshot
from ..pricing import fmt_age, fmt_cost, fmt_countdown, fmt_tokens, short_model_name

_STATUS_BADGES: dict[str, tuple[str, str]] = {
    "live": ("● LIVE", "#22c55e"),
    "local-only": ("◐ LOCAL", "#38bdf8"),
    "stale": ("◑ STALE", "#facc15"),
    "standby": ("○ STANDBY", "#64748b"),
    "error": ("✖ ERROR", "#f43f5e"),
}

_PROVIDER_ICONS: dict[str, str] = {
    "agy": "◈",
    "claude": "✦",
    "codex": "⬡",
}


class ProviderQuotaCard(Static):
    """Displays 5h/weekly quota gauges, reset timers, and token usage for one provider."""

    class Selected(Message):
        def __init__(self, provider: str) -> None:
            self.provider = provider
            super().__init__()

    def __init__(self, provider: str, **kwargs) -> None:
        super().__init__(**kwargs)
        self.provider = provider
        self._snapshot: Optional[ProviderSnapshot] = None
        self._show_remaining: bool = False
        self._compact: bool = False

    def update_snapshot(
        self,
        snapshot: ProviderSnapshot,
        show_remaining: bool = False,
        compact: bool = False,
    ) -> None:
        self._snapshot = snapshot
        self._show_remaining = show_remaining
        self._compact = compact
        self.refresh()

    def on_click(self) -> None:
        self.post_message(self.Selected(self.provider))

    def render(self) -> Text:
        snap = self._snapshot
        accent = PROVIDER_COLORS.get(self.provider, "#38bdf8")
        icon = _PROVIDER_ICONS.get(self.provider, "●")
        avail_w = max(30, self.content_size.width or 42)

        if snap is None:
            t = Text()
            t.append(f"{icon} {self.provider.upper()}\n", style=f"bold {accent}")
            t.append("Loading telemetry…", style="#64748b")
            return t

        now = datetime.now(timezone.utc)
        badge_txt, badge_col = _STATUS_BADGES.get(snap.status, ("○ UNKNOWN", "#64748b"))

        t = Text()
        # Header line: Icon + Display Name + Status badge right-aligned
        left_hdr = f"{icon} {snap.display_name}"
        t.append(left_hdr, style=f"bold {accent}")
        if snap.plan and snap.plan.lower() != snap.display_name.lower() and avail_w >= 38:
            plan_short = f" ({snap.plan})"
            if len(left_hdr) + len(plan_short) + len(badge_txt) + 2 <= avail_w:
                t.append(plan_short, style="#94a3b8")
                left_hdr += plan_short
        pad = max(1, avail_w - len(left_hdr) - len(badge_txt))
        t.append(" " * pad)
        t.append(badge_txt + "\n", style=f"bold {badge_col}")

        # Divider
        t.append("─" * avail_w + "\n", style="#1e293b")

        # Quotas section
        if snap.quotas:
            last_group = ""
            groups_count = len({b.group for b in snap.quotas})
            exhausted_groups = {
                b.group for b in snap.quotas if b.window == "weekly" and b.used_percent >= 100.0
            }
            bar_w = max(8, min(22, avail_w - 26))
            for q in snap.quotas:
                # Print group subheader when multiple groups exist (e.g. AGY Gemini vs 3P)
                if groups_count > 1 and q.group != last_group:
                    last_group = q.group
                    t.append(f"▸ {q.group}", style="bold #cbd5e1")
                    if q.group in exhausted_groups:
                        t.append("  EXHAUSTED", style="bold #f43f5e")
                    t.append("\n")

                w_tag = "5h " if q.window == "5h" else "7d " if q.window == "weekly" else "lim"
                col = quota_color(q.used_percent, q.computed_severity, disabled=q.disabled)
                reset_str = fmt_countdown(q.resets_at, now)

                t.append(f" {w_tag} ", style="bold #94a3b8")
                t.append_text(
                    render_quota_bar(
                        q.used_percent,
                        q.remaining_percent,
                        width=bar_w,
                        show_remaining=self._show_remaining,
                        severity=q.computed_severity,
                        disabled=q.disabled,
                    )
                )
                if q.disabled:
                    t.append(" LOCKED", style="bold #f43f5e")
                    if avail_w >= 36:
                        reason = q.disabled_reason or "Disabled"
                        t.append(f" ({reason[:16]})", style="#94a3b8")
                    t.append("\n")
                else:
                    val_pct = q.remaining_percent if self._show_remaining else q.used_percent
                    unit = "left" if self._show_remaining else "used"
                    pct_str = f"{val_pct:5.1f}% {unit}"
                    t.append(f" {pct_str}", style=f"bold {col}")
                    if reset_str != "—" and avail_w >= 36:
                        t.append(f" ↻{reset_str}", style="#64748b")
                    t.append("\n")

                    if not self._compact and avail_w >= 36:
                        other = (
                            f"{q.used_percent:.1f}% used"
                            if self._show_remaining
                            else f"{q.remaining_percent:.1f}% left"
                        )
                        if q.window == "weekly" and q.resets_at:
                            reset_local = q.resets_at.astimezone().strftime("%b %d %H:%M")
                            t.append(f"     {other} · resets {reset_local}\n", style="#475569")
                        elif q.resets_at:
                            reset_local = q.resets_at.astimezone().strftime("%H:%M")
                            t.append(f"     {other} · resets {reset_local}\n", style="#475569")
        else:
            if snap.status == "standby":
                t.append("\n  Waiting for provider setup\n", style="#94a3b8")
                if self.provider == "codex":
                    t.append("  Install: ", style="#64748b")
                    t.append("npm i -g @openai/codex\n", style="#34d399")
                    t.append("  Login:   ", style="#64748b")
                    t.append("codex login\n", style="#34d399")
                    t.append("  Auto-detects ~/.codex live!\n", style="#475569")
                else:
                    t.append(f"  {snap.status_detail}\n", style="#64748b")
            else:
                t.append(f"  {snap.status_detail or 'No quota buckets yet'}\n", style="#64748b")

        # Claude 7-day breakdown strip if present
        if snap.breakdown and not self._compact:
            parts = [f"{b.label} {b.percent:.0f}%" for b in snap.breakdown if b.percent > 0]
            if parts:
                t.append(" 7d share: ", style="#64748b")
                t.append(" · ".join(parts[:3]) + "\n", style="#94a3b8")

        # Token & Session summary footer
        t.append("─" * avail_w + "\n", style="#1e293b")
        t.append(" Tok Today ", style="#64748b")
        t.append(f"{fmt_tokens(snap.tokens_today):<7}", style="bold #f8fafc")
        t.append(" All ", style="#64748b")
        t.append(f"{fmt_tokens(snap.total_tokens):<7}", style="#cbd5e1")
        t.append(" Est ", style="#64748b")
        t.append(f"{fmt_cost(snap.total_cost_usd)}\n", style="#34d399")

        t.append(" In/Out/C ", style="#64748b")
        t.append(
            f"{fmt_tokens(snap.total_input_tokens)}/"
            f"{fmt_tokens(snap.total_output_tokens)}/"
            f"{fmt_tokens(snap.total_cache_read_tokens)}",
            style="#94a3b8",
        )
        if snap.latest_model and avail_w >= 38:
            t.append(f" · {short_model_name(snap.latest_model)}\n", style=accent)
        else:
            t.append("\n")

        # Sync status line
        sync_str = fmt_age(snap.last_api_sync, now) if snap.last_api_sync else "local"
        lat_str = f"{snap.api_latency_ms:.0f}ms" if snap.api_latency_ms else "—"
        t.append(
            f" Sess:{len(snap.sessions)} ({snap.active_sessions} act) · Sync:{sync_str} · {lat_str}",
            style="#475569",
        )
        if snap.api_error and snap.status != "standby":
            t.append(f"\n ⚠ {snap.api_error[:avail_w - 4]}", style="#facc15")

        return t
