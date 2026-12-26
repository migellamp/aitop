"""Unified data models for aitop across AGY, Claude, and Codex."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


@dataclass
class QuotaBucket:
    """Represents a single rate-limit / quota window (e.g., 5h or weekly)."""

    provider: str  # "agy", "claude", "codex"
    bucket_id: str  # e.g. "gemini-5h", "gemini-weekly", "claude-5h", "codex-weekly"
    group: str  # e.g. "Gemini Models", "Claude & GPT", "Claude Code", "Codex"
    label: str  # e.g. "5h Window", "Weekly"
    window: str  # "5h" or "weekly" or "other"
    used_percent: float  # 0.0 to 100.0
    remaining_percent: float  # 0.0 to 100.0
    resets_at: Optional[datetime] = None
    description: str = ""
    severity: str = "normal"  # "normal", "warning", "critical"
    disabled: bool = False
    disabled_reason: str = ""

    @property
    def computed_severity(self) -> str:
        if self.disabled:
            return "critical"
        if self.severity in ("warning", "critical"):
            return self.severity
        if self.used_percent >= 90.0:
            return "critical"
        if self.used_percent >= 70.0:
            return "warning"
        return "normal"


@dataclass
class TokenEvent:
    """Single LLM turn / response token accounting record."""

    timestamp: datetime
    provider: str  # "agy", "claude", "codex"
    model: str
    session_id: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    reasoning_tokens: int = 0
    cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return (
            self.input_tokens
            + self.output_tokens
            + self.cache_read_tokens
            + self.cache_write_tokens
            + self.reasoning_tokens
        )


@dataclass
class SessionInfo:
    """Summary of an AI conversation / session."""

    provider: str
    session_id: str
    title: str
    status: str  # "active", "idle", "archived"
    model: str = ""
    project: str = ""
    updated_at: Optional[datetime] = None
    size_bytes: int = 0
    turns: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    preview: str = ""

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens + self.cache_read_tokens


@dataclass
class LogEvent:
    """Unified real-time log line from any AI provider or system collector."""

    timestamp: datetime
    provider: str  # "agy", "claude", "codex", "system"
    level: str  # "INFO", "WARN", "ERROR", "TOKEN", "CMD"
    source: str  # e.g. "planner", "oauth-api", "daemon", "history"
    message: str
    model: str = ""
    tokens: int = 0
    session_id: str = ""


@dataclass
class BreakdownItem:
    """Key/percentage share item (e.g. Claude 7-day breakdown)."""

    label: str
    percent: float


@dataclass
class ProviderSnapshot:
    """Complete live state snapshot for one AI provider."""

    provider: str  # "agy", "claude", "codex"
    display_name: str
    status: str  # "live", "local-only", "standby", "stale", "error"
    status_detail: str = ""
    plan: str = ""
    installed: bool = False
    authenticated: bool = False
    auth_detail: str = ""
    data_dir: str = ""

    quotas: list[QuotaBucket] = field(default_factory=list)
    breakdown: list[BreakdownItem] = field(default_factory=list)
    token_events: list[TokenEvent] = field(default_factory=list)
    sessions: list[SessionInfo] = field(default_factory=list)
    logs: list[LogEvent] = field(default_factory=list)

    # Aggregated totals (all scanned logs)
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    total_cache_write_tokens: int = 0
    total_reasoning_tokens: int = 0
    total_cost_usd: float = 0.0
    tokens_today: int = 0
    tokens_5h: int = 0
    tokens_7d: int = 0
    active_sessions: int = 0
    latest_model: str = ""

    last_local_sync: Optional[datetime] = None
    last_api_sync: Optional[datetime] = None
    api_latency_ms: Optional[float] = None
    api_error: str = ""
    extra_meta: dict[str, str] = field(default_factory=dict)

    @property
    def total_tokens(self) -> int:
        return (
            self.total_input_tokens
            + self.total_output_tokens
            + self.total_cache_read_tokens
            + self.total_cache_write_tokens
            + self.total_reasoning_tokens
        )


@dataclass
class ProcessInfo:
    """Running AI process info on the server."""

    pid: int
    provider: str
    name: str
    cmdline: str
    cpu_percent: float
    memory_mb: float
    uptime_seconds: float
    status: str


@dataclass
class SystemStats:
    """Server hardware & AI process health snapshot."""

    hostname: str = ""
    cpu_percent: float = 0.0
    cpu_count: int = 1
    mem_used_gb: float = 0.0
    mem_total_gb: float = 0.0
    mem_percent: float = 0.0
    load_avg: tuple[float, float, float] = (0.0, 0.0, 0.0)
    uptime_seconds: float = 0.0
    ai_processes: list[ProcessInfo] = field(default_factory=list)
