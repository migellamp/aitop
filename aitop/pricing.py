"""Token pricing estimates and human-readable formatting helpers."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

# Approximate USD per 1M tokens: (input, output, cache_read, cache_write)
MODEL_PRICING: list[tuple[str, tuple[float, float, float, float]]] = [
    # Claude models
    ("opus", (15.0, 75.0, 1.5, 18.75)),
    ("sonnet", (3.0, 15.0, 0.3, 3.75)),
    ("haiku", (0.8, 4.0, 0.08, 1.0)),
    # Gemini / AGY models
    ("neon", (2.5, 15.0, 0.25, 2.5)),
    ("carbon", (1.25, 10.0, 0.125, 1.25)),
    ("helium", (0.3, 2.5, 0.03, 0.3)),
    ("hydrogen", (0.15, 0.6, 0.015, 0.15)),
    ("gemini-2.5-pro", (1.25, 10.0, 0.31, 1.25)),
    ("gemini-2.5-flash", (0.15, 0.6, 0.0375, 0.15)),
    ("gemini", (1.25, 10.0, 0.25, 1.25)),
    # OpenAI / Codex models
    ("gpt-5", (2.5, 10.0, 0.25, 2.5)),
    ("o3", (2.0, 8.0, 0.5, 2.0)),
    ("o4-mini", (1.1, 4.4, 0.275, 1.1)),
    ("codex", (1.5, 6.0, 0.15, 1.5)),
    ("gpt-4.1", (2.0, 8.0, 0.5, 2.0)),
    ("gpt-4o", (2.5, 10.0, 1.25, 2.5)),
]


def estimate_cost_usd(
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cache_read_tokens: int = 0,
    cache_write_tokens: int = 0,
    reasoning_tokens: int = 0,
) -> float:
    """Estimate USD equivalent cost from token counts."""
    m = (model or "").lower()
    rates = (1.5, 6.0, 0.15, 1.5)
    for key, r in MODEL_PRICING:
        if key in m:
            rates = r
            break
    in_r, out_r, cr_r, cw_r = rates
    return (
        (input_tokens * in_r)
        + ((output_tokens + reasoning_tokens) * out_r)
        + (cache_read_tokens * cr_r)
        + (cache_write_tokens * cw_r)
    ) / 1_000_000.0


def fmt_tokens(n: int | float) -> str:
    """Format large token counts concisely (e.g. 1.24M, 45.2K, 812)."""
    n = float(n)
    abs_n = abs(n)
    if abs_n >= 1_000_000_000:
        return f"{n / 1_000_000_000:.2f}B"
    if abs_n >= 1_000_000:
        return f"{n / 1_000_000:.2f}M"
    if abs_n >= 10_000:
        return f"{n / 1_000:.1f}K"
    if abs_n >= 1_000:
        return f"{n / 1_000:.2f}K"
    return f"{int(n)}"


def fmt_cost(usd: float) -> str:
    """Format USD cost."""
    if usd <= 0:
        return "$0.00"
    if usd < 0.01:
        return f"${usd:.4f}"
    if usd < 100:
        return f"${usd:.2f}"
    return f"${usd:,.1f}"


def fmt_bytes(size: int) -> str:
    """Format byte sizes cleanly."""
    if size >= 1_073_741_824:
        return f"{size / 1_073_741_824:.1f} GB"
    if size >= 1_048_576:
        return f"{size / 1_048_576:.1f} MB"
    if size >= 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size} B"


def fmt_countdown(target: Optional[datetime], now: Optional[datetime] = None) -> str:
    """Format time remaining until a quota reset timestamp."""
    if target is None:
        return "—"
    if now is None:
        now = datetime.now(timezone.utc)
    if target.tzinfo is None:
        target = target.replace(tzinfo=timezone.utc)
    delta = (target - now).total_seconds()
    if delta <= 0:
        return "resetting"
    days = int(delta // 86400)
    hours = int((delta % 86400) // 3600)
    mins = int((delta % 3600) // 60)
    if days > 0:
        return f"{days}d {hours}h"
    if hours > 0:
        return f"{hours}h {mins:02d}m"
    if mins > 0:
        return f"{mins}m"
    return f"{int(delta)}s"


def fmt_age(ts: Optional[datetime], now: Optional[datetime] = None) -> str:
    """Format how long ago a timestamp occurred."""
    if ts is None:
        return "—"
    if now is None:
        now = datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    delta = max(0.0, (now - ts).total_seconds())
    if delta < 60:
        return f"{int(delta)}s ago"
    if delta < 3600:
        return f"{int(delta // 60)}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    return f"{int(delta // 86400)}d ago"


def fmt_uptime(seconds: float) -> str:
    """Format process/server uptime."""
    s = max(0, int(seconds))
    d, rem = divmod(s, 86400)
    h, rem = divmod(rem, 3600)
    m, sec = divmod(rem, 60)
    if d > 0:
        return f"{d}d {h}h"
    if h > 0:
        return f"{h}h {m:02d}m"
    if m > 0:
        return f"{m}m {sec:02d}s"
    return f"{sec}s"


def parse_iso_dt(value: Optional[str | int | float]) -> Optional[datetime]:
    """Robustly parse ISO-8601 strings or Unix timestamps into UTC datetime."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        # Handle milliseconds vs seconds
        ts = float(value)
        if ts > 1e12:
            ts /= 1000.0
        try:
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return None
    s = str(value).strip()
    if not s:
        return None
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def short_model_name(model: str) -> str:
    """Make long model IDs compact and readable."""
    if not model:
        return "—"
    m = model.strip()
    replacements = [
        ("claude-opus-", "opus-"),
        ("claude-sonnet-", "sonnet-"),
        ("claude-haiku-", "haiku-"),
        ("gemini-4-", "gem4-"),
        ("gemini-3-", "gem3-"),
        ("gemini-2.5-", "gem2.5-"),
    ]
    for old, new in replacements:
        if m.startswith(old):
            m = new + m[len(old):]
    if len(m) > 24:
        m = m[:23] + "…"
    return m
