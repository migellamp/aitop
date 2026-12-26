"""Custom crisp Rich-native terminal charts: Braille line charts, stacked bars, sparklines, gauges."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Sequence

from rich.text import Text

from .models import TokenEvent
from .pricing import fmt_tokens

# Provider theme colors (Tokyo-Night / Cyber Slate)
PROVIDER_COLORS: dict[str, str] = {
    "agy": "#38bdf8",      # Electric Sky Cyan
    "claude": "#fb923c",   # Warm Coral Amber
    "codex": "#34d399",    # Emerald Mint
    "system": "#94a3b8",   # Slate
}

BUCKET_COLORS: dict[str, str] = {
    "gemini-5h": "#38bdf8",
    "gemini-weekly": "#0ea5e9",
    "3p-5h": "#c084fc",
    "3p-weekly": "#a855f7",
    "claude-5h": "#fb923c",
    "claude-weekly": "#f97316",
    "codex-5h": "#34d399",
    "codex-weekly": "#10b981",
}

_SPARK_CHARS = " ▁▂▃▄▅▆▇█"
_HBAR_PARTIALS = " ▏▎▍▌▋▊▉█"
_VBAR_PARTIALS = " ▁▂▃▄▅▆▇█"

# Braille dot bitmask for (col in 0..1, row in 0..3)
_BRAILLE_BITS = (
    (0x01, 0x08),
    (0x02, 0x10),
    (0x04, 0x20),
    (0x40, 0x80),
)


def quota_color(used_percent: float, severity: str = "normal", disabled: bool = False) -> str:
    """Return hex color for a quota utilization percentage."""
    if disabled or severity == "critical" or used_percent >= 90.0:
        return "#f43f5e"  # Rose Red (<=10% left or locked)
    if used_percent >= 75.0:
        return "#fb923c"  # Deep Orange (11-25% left)
    if severity == "warning" or used_percent >= 50.0:
        return "#facc15"  # Amber Yellow (26-50% left)
    return "#22c55e"      # Emerald Green (>50% left)


def render_quota_bar(
    used_percent: float,
    remaining_percent: float,
    width: int = 20,
    show_remaining: bool = False,
    severity: str = "normal",
    disabled: bool = False,
) -> Text:
    """Render a smooth sub-character horizontal quota progress bar."""
    width = max(8, width)
    if disabled:
        bar = Text()
        bar.append("╳" * width, style="#9f1239")
        return bar

    display_pct = remaining_percent if show_remaining else used_percent
    pct_clamped = max(0.0, min(100.0, display_pct))
    color = quota_color(used_percent, severity)

    exact = (pct_clamped / 100.0) * width
    full = int(exact)
    frac = exact - full
    partial_idx = int(round(frac * 8))
    if partial_idx == 8:
        full += 1
        partial_idx = 0

    full = min(width, full)
    bar = Text()
    if full > 0:
        bar.append("█" * full, style=color)
    rem_cells = width - full
    if rem_cells > 0 and partial_idx > 0:
        bar.append(_HBAR_PARTIALS[partial_idx], style=color)
        rem_cells -= 1
    if rem_cells > 0:
        bar.append("░" * rem_cells, style="#273247")
    return bar


def render_sparkline(
    values: Sequence[float],
    width: int = 20,
    color: str = "#38bdf8",
    fixed_max: float | None = None,
) -> Text:
    """Render a compact single-line Unicode sparkline."""
    txt = Text()
    if not values:
        txt.append("─" * width, style="#334155")
        return txt
    # Resample or take tail to match width
    if len(values) > width:
        step = len(values) / width
        sampled = [values[min(len(values) - 1, int(i * step))] for i in range(width)]
    else:
        sampled = [0.0] * (width - len(values)) + list(values)

    vmax = fixed_max if fixed_max is not None else max(sampled)
    if vmax <= 0:
        txt.append("▁" * width, style="#334155")
        return txt

    for v in sampled:
        if v <= 0:
            txt.append("▁", style="#273247")
        else:
            idx = max(1, min(8, int(round((v / vmax) * 8))))
            txt.append(_SPARK_CHARS[idx], style=color)
    return txt


def bucket_token_events(
    events: Sequence[TokenEvent],
    timeframe: str = "24h",
    provider_filter: str = "all",
    now: datetime | None = None,
) -> tuple[list[str], dict[str, list[float]]]:
    """Bucket TokenEvents into time slots for stacked bar charts.

    Timeframes:
      - '1h':  30 buckets of 2 minutes each
      - '24h': 24 buckets of 1 hour each
      - '7d':  14 buckets of 12 hours each
      - '30d': 30 buckets of 1 day each
    """
    if now is None:
        now = datetime.now(timezone.utc)
    local_now = now.astimezone()

    if timeframe == "1h":
        n_buckets = 30
        step_sec = 120
        end = local_now.replace(second=0, microsecond=0) + timedelta(minutes=2)
        start = end - timedelta(seconds=n_buckets * step_sec)
        labels = [
            (start + timedelta(seconds=i * step_sec)).strftime("%H:%M")
            for i in range(n_buckets)
        ]
    elif timeframe == "7d":
        n_buckets = 14
        step_sec = 43200
        end = local_now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=12)
        start = end - timedelta(seconds=n_buckets * step_sec)
        labels = [
            (start + timedelta(seconds=i * step_sec)).strftime("%m/%d")
            for i in range(n_buckets)
        ]
    elif timeframe == "30d":
        n_buckets = 30
        step_sec = 86400
        end = local_now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
        start = end - timedelta(seconds=n_buckets * step_sec)
        labels = [
            (start + timedelta(seconds=i * step_sec)).strftime("%m/%d")
            for i in range(n_buckets)
        ]
    else:  # "24h"
        n_buckets = 24
        step_sec = 3600
        end = local_now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        start = end - timedelta(seconds=n_buckets * step_sec)
        labels = [
            (start + timedelta(seconds=i * step_sec)).strftime("%H:00")
            for i in range(n_buckets)
        ]

    start_ts = start.timestamp()
    series: dict[str, list[float]] = {
        "agy": [0.0] * n_buckets,
        "claude": [0.0] * n_buckets,
        "codex": [0.0] * n_buckets,
    }

    for ev in events:
        if provider_filter != "all" and ev.provider != provider_filter:
            continue
        if ev.provider not in series:
            continue
        ev_ts = ev.timestamp.timestamp()
        idx = int((ev_ts - start_ts) // step_sec)
        if 0 <= idx < n_buckets:
            series[ev.provider][idx] += float(ev.total_tokens)

    return labels, series


def render_stacked_bar_chart(
    labels: Sequence[str],
    series: dict[str, Sequence[float]],
    width: int = 60,
    height: int = 9,
    colors: dict[str, str] | None = None,
) -> Text:
    """Render a crisp multi-provider vertical stacked bar chart with Y/X axes."""
    colors = colors or PROVIDER_COLORS
    height = max(4, height)
    n = len(labels)
    if n == 0:
        return Text("No data yet", style="#64748b")

    keys = [k for k in ("agy", "claude", "codex") if k in series]
    for k in series:
        if k not in keys:
            keys.append(k)

    # Calculate totals per bucket
    totals = [sum(float(series[k][i]) for k in keys) for i in range(n)]
    vmax = max(totals) if totals else 0.0
    if vmax <= 0:
        vmax = 1.0

    y_axis_w = 7
    plot_w = max(10, width - y_axis_w - 1)
    # Decide bar width & spacing to fill plot_w nicely
    if plot_w >= n * 2:
        bar_w = max(1, min(3, (plot_w // n) - 1))
        gap = 1
    else:
        bar_w = 1
        gap = 0
    # If still wider than plot_w, resample columns
    stride = bar_w + gap
    max_cols = max(4, plot_w // max(1, stride))
    if n > max_cols:
        # Merge adjacent buckets
        ratio = n / max_cols
        new_labels = []
        new_series: dict[str, list[float]] = {k: [] for k in keys}
        for c in range(max_cols):
            i0 = int(c * ratio)
            i1 = max(i0 + 1, int((c + 1) * ratio))
            new_labels.append(labels[i0])
            for k in keys:
                new_series[k].append(sum(series[k][i0:i1]))
        labels = new_labels
        series = new_series
        n = len(labels)
        totals = [sum(float(series[k][i]) for k in keys) for i in range(n)]
        vmax = max(totals) if totals else 1.0
        if vmax <= 0:
            vmax = 1.0

    out = Text()

    for row in range(height - 1, -1, -1):
        # Y-axis label on top, middle, and bottom
        if row == height - 1:
            ylabel = fmt_tokens(vmax)
        elif row == height // 2:
            ylabel = fmt_tokens(vmax / 2.0)
        elif row == 0:
            ylabel = "0"
        else:
            ylabel = ""
        out.append(f"{ylabel:>{y_axis_w - 1}} ", style="#64748b")
        out.append("│", style="#334155")

        row_lo = (row / height) * vmax
        row_hi = ((row + 1) / height) * vmax
        row_span = row_hi - row_lo

        for i in range(n):
            tot = totals[i]
            if tot <= row_lo:
                ch = "·" if (row == height // 2 and i % 2 == 0) else " "
                out.append(ch * bar_w, style="#1e293b")
            else:
                # Determine which provider owns the visible top of this cell
                cum = 0.0
                dominant_key = keys[0]
                for k in keys:
                    val = float(series[k][i])
                    if val <= 0:
                        continue
                    cum += val
                    if cum > row_lo:
                        dominant_key = k
                        if cum >= min(tot, row_hi):
                            break
                if tot >= row_hi:
                    block = "█"
                else:
                    frac = (tot - row_lo) / row_span if row_span > 0 else 1.0
                    idx = max(1, min(8, int(round(frac * 8))))
                    block = _VBAR_PARTIALS[idx]
                out.append(block * bar_w, style=colors.get(dominant_key, "#38bdf8"))
            if gap:
                out.append(" ")
        out.append("\n")

    # X-axis baseline
    chart_chars = n * (bar_w + gap)
    out.append(" " * y_axis_w, style="#64748b")
    out.append("└" + "─" * max(1, chart_chars), style="#334155")
    out.append("\n")

    # X-axis ticks (start, ~1/3, ~2/3, end)
    tick_line = [" "] * (chart_chars + 10)
    tick_indices = sorted({0, n // 3, (2 * n) // 3, n - 1})
    last_end = -1
    for ti in tick_indices:
        pos = ti * (bar_w + gap)
        lbl = str(labels[ti])
        if pos <= last_end + 1:
            continue
        for j, ch in enumerate(lbl):
            if pos + j < len(tick_line):
                tick_line[pos + j] = ch
        last_end = pos + len(lbl)
    out.append(" " * (y_axis_w + 1) + "".join(tick_line).rstrip(), style="#64748b")
    return out


def render_braille_line_chart(
    series_list: Sequence[
        tuple[str, Sequence[float] | Sequence[tuple[int | float, float]], str]
    ],
    width: int = 56,
    height: int = 8,
    y_min: float = 0.0,
    y_max: float = 100.0,
    y_suffix: str = "%",
    x_start_label: str = "",
    x_end_label: str = "now",
    x_min: float | None = None,
    x_max: float | None = None,
) -> Text:
    """Render a multi-series high-resolution 2x4 Unicode Braille line chart.

    Each series accepts either plain y-values (evenly spaced) or timestamped
    ``(timestamp, value)`` pairs (plotted proportionally along the time axis).
    """
    height = max(4, height)
    y_axis_w = 6
    plot_cols = max(12, width - y_axis_w - 2)
    px_w = plot_cols * 2
    px_h = height * 4

    # Track per-cell bitmask and last-writer color
    grid_bits = [[0] * plot_cols for _ in range(height)]
    grid_color: list[list[str]] = [[""] * plot_cols for _ in range(height)]

    span = max(1e-6, y_max - y_min)

    def _is_ts_series(vals: Sequence[float] | Sequence[tuple[int | float, float]]) -> bool:
        return bool(vals) and isinstance(vals[0], tuple)

    # Determine time range when timestamped series are provided
    all_ts: list[float] = []
    for _name, vals, _color in series_list:
        if _is_ts_series(vals):
            for pt in vals:
                all_ts.append(float(pt[0]))  # type: ignore[index]
    t_lo = float(x_min) if x_min is not None else (min(all_ts) if all_ts else 0.0)
    t_hi = float(x_max) if x_max is not None else (max(all_ts) if all_ts else 0.0)
    t_span = t_hi - t_lo

    def _plot_px(x: int, y: int, color: str) -> None:
        if x < 0 or x >= px_w or y < 0 or y >= px_h:
            return
        cx = x // 2
        cy = (px_h - 1 - y) // 4
        dx = x % 2
        dy = (px_h - 1 - y) % 4
        grid_bits[cy][cx] |= _BRAILLE_BITS[dy][dx]
        grid_color[cy][cx] = color

    def _draw_line(x0: int, y0: int, x1: int, y1: int, color: str) -> None:
        steps = max(abs(x1 - x0), abs(y1 - y0), 1)
        for s in range(steps + 1):
            t = s / steps
            x = int(round(x0 + (x1 - x0) * t))
            y = int(round(y0 + (y1 - y0) * t))
            _plot_px(x, y, color)

    for _name, vals, color in series_list:
        if not vals:
            continue
        if _is_ts_series(vals):
            ts_pts: list[tuple[float, float]] = [
                (float(p[0]), float(p[1])) for p in vals  # type: ignore[index]
            ]
            if len(ts_pts) == 1 or t_span <= 0.0:
                v = max(y_min, min(y_max, ts_pts[-1][1]))
                y = int(round(((v - y_min) / span) * (px_h - 1)))
                if t_span <= 0.0:
                    _draw_line(0, y, px_w - 1, y, color)
                else:
                    tx = max(0.0, min(1.0, (ts_pts[0][0] - t_lo) / t_span))
                    x = int(round(tx * (px_w - 1)))
                    _draw_line(max(0, x - 2), y, min(px_w - 1, x + 2), y, color)
                continue
            pts: list[tuple[int, int]] = []
            for raw_t, raw_v in ts_pts:
                tx = max(0.0, min(1.0, (raw_t - t_lo) / t_span))
                v = max(y_min, min(y_max, raw_v))
                x = int(round(tx * (px_w - 1)))
                y = int(round(((v - y_min) / span) * (px_h - 1)))
                pts.append((x, y))
            for i in range(len(pts) - 1):
                _draw_line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], color)
            continue

        num_vals: list[float] = [float(v) for v in vals]  # type: ignore[arg-type]
        if len(num_vals) == 1:
            v = max(y_min, min(y_max, num_vals[0]))
            y = int(round(((v - y_min) / span) * (px_h - 1)))
            _draw_line(0, y, px_w - 1, y, color)
            continue
        pts = []
        n = len(num_vals)
        for i, raw_v in enumerate(num_vals):
            v = max(y_min, min(y_max, raw_v))
            x = int(round((i / (n - 1)) * (px_w - 1)))
            y = int(round(((v - y_min) / span) * (px_h - 1)))
            pts.append((x, y))
        for i in range(len(pts) - 1):
            _draw_line(pts[i][0], pts[i][1], pts[i + 1][0], pts[i + 1][1], color)

    out = Text()
    for r in range(height):
        if r == 0:
            yl = f"{int(y_max)}{y_suffix}"
        elif r == height // 2:
            yl = f"{int((y_min + y_max) / 2)}{y_suffix}"
        elif r == height - 1:
            yl = f"{int(y_min)}{y_suffix}"
        else:
            yl = ""
        out.append(f"{yl:>{y_axis_w - 1}} ", style="#64748b")
        out.append("│", style="#334155")

        for c in range(plot_cols):
            bits = grid_bits[r][c]
            if bits:
                out.append(chr(0x2800 + bits), style=grid_color[r][c] or "#38bdf8")
            elif r == height // 2 and c % 3 == 0:
                out.append("┄", style="#1e293b")
            else:
                out.append(" ")
        out.append("\n")

    out.append(" " * y_axis_w, style="#64748b")
    out.append("└" + "─" * plot_cols + "\n", style="#334155")

    # X labels + wrapped legend
    if x_start_label or x_end_label:
        pad = max(1, plot_cols - len(x_start_label) - len(x_end_label))
        out.append(
            " " * (y_axis_w + 1) + x_start_label + (" " * pad) + x_end_label + "\n",
            style="#64748b",
        )

    # Legend with line wrapping so labels never clip horizontally
    indent = " " * (y_axis_w + 1)
    max_line_w = max(20, width - y_axis_w - 2)
    cur_w = 0
    out.append(indent)
    for name, vals, color in series_list:
        if vals:
            last_v = float(vals[-1][1]) if _is_ts_series(vals) else float(vals[-1])  # type: ignore[index,arg-type]
            latest = f"{last_v:.0f}{y_suffix}"
        else:
            latest = "—"
        entry_txt = f"{name}:{latest}  "
        entry_w = 2 + len(entry_txt)
        if cur_w > 0 and cur_w + entry_w > max_line_w:
            out.append("\n" + indent)
            cur_w = 0
        out.append("● ", style=color)
        out.append(entry_txt, style="#cbd5e1")
        cur_w += entry_w
    return out


def render_horizontal_bars(
    items: Sequence[tuple[str, float, str, str]],
    width: int = 44,
    max_rows: int = 7,
) -> Text:
    """Render proportional horizontal bars.

    Each item: (label, value, formatted_value_str, hex_color).
    """
    out = Text()
    if not items:
        out.append("No usage recorded yet", style="#64748b")
        return out

    trimmed = list(items[:max_rows])
    total = sum(v for _, v, _, _ in trimmed) or 1.0
    vmax = max(v for _, v, _, _ in trimmed) or 1.0

    label_w = min(20, max(10, max(len(lbl) for lbl, _, _, _ in trimmed)))
    val_w = 13
    bar_w = max(8, width - label_w - val_w - 3)

    for idx, (lbl, val, val_str, color) in enumerate(trimmed):
        short_lbl = lbl[:label_w] if len(lbl) <= label_w else lbl[: label_w - 1] + "…"
        pct = (val / total) * 100.0
        fill_exact = (val / vmax) * bar_w
        full = int(fill_exact)
        frac = int(round((fill_exact - full) * 8))
        if frac == 8:
            full += 1
            frac = 0
        full = min(bar_w, full)
        rem = bar_w - full

        out.append(f"{short_lbl:<{label_w}} ", style="#e2e8f0")
        if full > 0:
            out.append("█" * full, style=color)
        if rem > 0 and frac > 0:
            out.append(_HBAR_PARTIALS[frac], style=color)
            rem -= 1
        if rem > 0:
            out.append("░" * rem, style="#1e293b")
        out.append(f" {val_str:>6} ", style="#cbd5e1")
        out.append(f"{pct:4.0f}%", style="#64748b")
        if idx < len(trimmed) - 1:
            out.append("\n")

    return out
