"""Responsive chart panel widgets that automatically fit container dimensions."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Sequence

from rich.text import Text
from textual.widgets import Static

from ..charts import (
    BUCKET_COLORS,
    PROVIDER_COLORS,
    bucket_token_events,
    render_braille_line_chart,
    render_horizontal_bars,
    render_stacked_bar_chart,
)
from ..models import ProviderSnapshot, TokenEvent
from ..pricing import fmt_tokens, short_model_name


class TokenTimelinePanel(Static):
    """Stacked bar chart of token consumption over 1h / 24h / 7d / 30d."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._events: list[TokenEvent] = []
        self._timeframe: str = "24h"
        self._provider_filter: str = "all"

    def update_data(
        self,
        events: Sequence[TokenEvent],
        timeframe: str = "24h",
        provider_filter: str = "all",
    ) -> None:
        self._events = list(events)
        self._timeframe = timeframe
        self._provider_filter = provider_filter
        self.refresh()

    def render(self) -> Text:
        w = max(36, self.content_size.width or 60)
        h = max(6, (self.content_size.height or 12) - 3)

        labels, series = bucket_token_events(
            self._events, timeframe=self._timeframe, provider_filter=self._provider_filter
        )
        tot_agy = sum(series["agy"])
        tot_claude = sum(series["claude"])
        tot_codex = sum(series["codex"])
        grand = tot_agy + tot_claude + tot_codex

        out = Text()
        out.append(f"📊 TOKEN USAGE TIMELINE [{self._timeframe.upper()}]", style="bold #e2e8f0")
        if self._provider_filter != "all":
            out.append(f" ({self._provider_filter.upper()})", style="bold #38bdf8")
        out.append(f"  Total: {fmt_tokens(grand)}\n", style="#94a3b8")

        chart = render_stacked_bar_chart(labels, series, width=w, height=max(4, h - 1))
        out.append_text(chart)
        out.append("\n")

        # Legend
        out.append("  ■ ", style=PROVIDER_COLORS["agy"])
        out.append(f"AGY {fmt_tokens(tot_agy)}   ", style="#cbd5e1")
        out.append("■ ", style=PROVIDER_COLORS["claude"])
        out.append(f"Claude {fmt_tokens(tot_claude)}   ", style="#cbd5e1")
        out.append("■ ", style=PROVIDER_COLORS["codex"])
        out.append(f"Codex {fmt_tokens(tot_codex)}", style="#cbd5e1")
        return out


class BrailleQuotaPanel(Static):
    """Braille line chart of 5h & Weekly quota utilization % over time."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._history: dict[str, list[tuple[int, float]]] = {}
        self._snapshots: dict[str, ProviderSnapshot] = {}
        self._hours: int = 24
        self._provider_filter: str = "all"

    def update_data(
        self,
        history: dict[str, list[tuple[int, float]]],
        snapshots: dict[str, ProviderSnapshot],
        hours: int = 24,
        provider_filter: str = "all",
    ) -> None:
        self._history = history
        self._snapshots = snapshots
        self._hours = hours
        self._provider_filter = provider_filter
        self.refresh()

    def render(self) -> Text:
        w = max(36, self.content_size.width or 56)
        h = max(5, (self.content_size.height or 12) - 5)

        series_list: list[tuple[str, list[tuple[int, float]], str]] = []
        bucket_labels = {
            "gemini-5h": "Gem5h",
            "gemini-weekly": "Gem7d",
            "3p-5h": "3P5h",
            "3p-weekly": "3P7d",
            "claude-5h": "Cld5h",
            "claude-weekly": "Cld7d",
            "codex-5h": "Cdx5h",
            "codex-weekly": "Cdx7d",
        }

        now_ts = int(datetime.now(timezone.utc).timestamp())
        # Build timestamped series from SQLite history, falling back to current snapshot point
        all_ts: list[int] = []
        for bid, label in bucket_labels.items():
            prov = "agy" if bid.startswith(("gemini", "3p")) else "claude" if bid.startswith("claude") else "codex"
            if self._provider_filter != "all" and prov != self._provider_filter:
                continue
            pts = self._history.get(bid) or []
            if pts:
                all_ts.extend(p[0] for p in pts)
                series_list.append((label, list(pts), BUCKET_COLORS.get(bid, "#38bdf8")))
            else:
                # Check current live snapshot so chart never looks blank on first launch
                snap = self._snapshots.get(prov)
                if snap:
                    for q in snap.quotas:
                        if q.bucket_id == bid:
                            used = 100.0 if q.disabled else q.used_percent
                            series_list.append(
                                (label, [(now_ts, used)], BUCKET_COLORS.get(bid, "#38bdf8"))
                            )

        x_min_ts: float | None = None
        x_max_ts: float | None = None
        x_start = f"-{self._hours}h"
        if all_ts:
            earliest = min(all_ts)
            x_min_ts = float(earliest)
            x_max_ts = float(max(max(all_ts), now_ts))
            fmt = "%H:%M" if self._hours <= 24 else "%b %d"
            x_start = datetime.fromtimestamp(earliest).strftime(fmt)

        out = Text()
        out.append(f"📈 QUOTA UTILIZATION HISTORY ({self._hours}H)\n", style="bold #e2e8f0")
        if not series_list:
            out.append("Collecting quota snapshots…", style="#64748b")
            return out

        chart = render_braille_line_chart(
            series_list,
            width=w,
            height=max(4, h),
            y_min=0.0,
            y_max=100.0,
            y_suffix="%",
            x_start_label=x_start,
            x_end_label="now",
            x_min=x_min_ts,
            x_max=x_max_ts,
        )
        out.append_text(chart)
        return out


class ModelSharePanel(Static):
    """Horizontal bar distribution of tokens by model (and provider)."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self._events: list[TokenEvent] = []
        self._provider_filter: str = "all"

    def update_data(self, events: Sequence[TokenEvent], provider_filter: str = "all") -> None:
        self._events = list(events)
        self._provider_filter = provider_filter
        self.refresh()

    def render(self) -> Text:
        w = max(32, self.content_size.width or 48)
        max_rows = max(4, (self.content_size.height or 10) - 2)

        by_model: dict[tuple[str, str], int] = {}
        for ev in self._events:
            if self._provider_filter != "all" and ev.provider != self._provider_filter:
                continue
            key = (ev.provider, ev.model or ev.provider)
            by_model[key] = by_model.get(key, 0) + ev.total_tokens

        sorted_items = sorted(by_model.items(), key=lambda kv: kv[1], reverse=True)
        bar_items = [
            (
                short_model_name(model),
                float(toks),
                fmt_tokens(toks),
                PROVIDER_COLORS.get(prov, "#38bdf8"),
            )
            for (prov, model), toks in sorted_items
        ]

        out = Text()
        out.append("🧩 MODEL TOKEN SHARE\n", style="bold #e2e8f0")
        out.append_text(render_horizontal_bars(bar_items, width=w, max_rows=max_rows))
        return out
