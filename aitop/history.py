"""SQLite historical store for quota utilization trends and cached API snapshots."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from .models import BreakdownItem, ProviderSnapshot, QuotaBucket
from .pricing import parse_iso_dt


class HistoryStore:
    """Persists quota % snapshots, token rate telemetry, and last verified API cache to SQLite."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        if db_path is None:
            base = Path(os.path.expanduser("~")) / ".local" / "share" / "aitop"
            base.mkdir(parents=True, exist_ok=True)
            db_path = base / "history.db"
        self.db_path = db_path
        self._lock = threading.Lock()
        self._last_recorded: dict[str, float] = {}
        self._init_db()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        try:
            with self._connection() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS quota_history (
                        ts INTEGER NOT NULL,
                        provider TEXT NOT NULL,
                        bucket_id TEXT NOT NULL,
                        window TEXT NOT NULL,
                        used_percent REAL NOT NULL,
                        remaining_percent REAL NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_qh_ts ON quota_history(ts)")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_qh_bucket ON quota_history(bucket_id, ts)"
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS token_samples (
                        ts INTEGER NOT NULL,
                        provider TEXT NOT NULL,
                        tokens_today INTEGER NOT NULL,
                        tokens_5h INTEGER NOT NULL,
                        cost_usd REAL NOT NULL
                    )
                    """
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_ts_ts ON token_samples(ts)")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS quota_cache (
                        provider TEXT PRIMARY KEY,
                        synced_at INTEGER NOT NULL,
                        payload_json TEXT NOT NULL
                    )
                    """
                )
            try:
                os.chmod(self.db_path, 0o600)
            except OSError:
                pass
        except sqlite3.Error:
            pass

    def save_quota_cache(
        self,
        provider: str,
        quotas: list[QuotaBucket],
        synced_at: datetime,
        breakdown: Optional[list[BreakdownItem]] = None,
        extra: Optional[dict[str, Any]] = None,
    ) -> None:
        """Persist last verified remote quota payload to survive restarts and 429 cooldowns."""
        payload = {
            "quotas": [
                {
                    "provider": q.provider,
                    "bucket_id": q.bucket_id,
                    "group": q.group,
                    "label": q.label,
                    "window": q.window,
                    "used_percent": q.used_percent,
                    "remaining_percent": q.remaining_percent,
                    "resets_at": q.resets_at.isoformat() if q.resets_at else None,
                    "description": q.description,
                    "severity": q.severity,
                    "disabled": q.disabled,
                    "disabled_reason": q.disabled_reason,
                }
                for q in quotas
            ],
            "breakdown": [
                {"label": b.label, "percent": b.percent} for b in (breakdown or [])
            ],
            "extra": extra or {},
        }
        try:
            with self._connection() as conn:
                conn.execute(
                    """
                    INSERT INTO quota_cache (provider, synced_at, payload_json)
                    VALUES (?, ?, ?)
                    ON CONFLICT(provider) DO UPDATE SET
                        synced_at = excluded.synced_at,
                        payload_json = excluded.payload_json
                    """,
                    (provider, int(synced_at.timestamp()), json.dumps(payload)),
                )
        except sqlite3.Error:
            pass

    def load_quota_cache(
        self, provider: str
    ) -> Optional[tuple[datetime, list[QuotaBucket], list[BreakdownItem], dict[str, Any]]]:
        """Load last verified remote quota payload if available."""
        try:
            with self._connection() as conn:
                row = conn.execute(
                    "SELECT synced_at, payload_json FROM quota_cache WHERE provider = ?",
                    (provider,),
                ).fetchone()
            if not row:
                return None
            synced_at = datetime.fromtimestamp(int(row[0]), tz=timezone.utc)
            data = json.loads(row[1])
            quotas = [
                QuotaBucket(
                    provider=str(q.get("provider") or provider),
                    bucket_id=str(q.get("bucket_id") or ""),
                    group=str(q.get("group") or ""),
                    label=str(q.get("label") or ""),
                    window=str(q.get("window") or "other"),
                    used_percent=float(q.get("used_percent") or 0.0),
                    remaining_percent=float(q.get("remaining_percent") or 0.0),
                    resets_at=parse_iso_dt(q.get("resets_at")),
                    description=str(q.get("description") or ""),
                    severity=str(q.get("severity") or "normal"),
                    disabled=bool(q.get("disabled", False)),
                    disabled_reason=str(q.get("disabled_reason") or ""),
                )
                for q in data.get("quotas") or []
            ]
            breakdown = [
                BreakdownItem(label=str(b.get("label") or ""), percent=float(b.get("percent") or 0.0))
                for b in data.get("breakdown") or []
            ]
            extra = data.get("extra") if isinstance(data.get("extra"), dict) else {}
            return synced_at, quotas, breakdown, extra
        except Exception:
            return None

    def record_snapshots(
        self, snapshots: dict[str, ProviderSnapshot], min_interval_sec: int = 25
    ) -> None:
        """Record current quota buckets & token totals (throttled per bucket)."""
        now_ts = int(datetime.now(timezone.utc).timestamp())
        quota_rows: list[tuple[int, str, str, str, float, float]] = []
        tok_rows: list[tuple[int, str, int, int, float]] = []

        with self._lock:
            for prov, snap in snapshots.items():
                for q in snap.quotas:
                    key = f"q:{q.bucket_id}"
                    last = self._last_recorded.get(key, 0.0)
                    if now_ts - last >= min_interval_sec:
                        used = 100.0 if q.disabled else q.used_percent
                        rem = 0.0 if q.disabled else q.remaining_percent
                        quota_rows.append((now_ts, prov, q.bucket_id, q.window, used, rem))
                        self._last_recorded[key] = float(now_ts)
                tkey = f"t:{prov}"
                if now_ts - self._last_recorded.get(tkey, 0.0) >= min_interval_sec:
                    tok_rows.append(
                        (now_ts, prov, snap.tokens_today, snap.tokens_5h, snap.total_cost_usd)
                    )
                    self._last_recorded[tkey] = float(now_ts)

        if not quota_rows and not tok_rows:
            return

        try:
            with self._connection() as conn:
                if quota_rows:
                    conn.executemany(
                        "INSERT INTO quota_history (ts, provider, bucket_id, window, used_percent, remaining_percent) "
                        "VALUES (?, ?, ?, ?, ?, ?)",
                        quota_rows,
                    )
                if tok_rows:
                    conn.executemany(
                        "INSERT INTO token_samples (ts, provider, tokens_today, tokens_5h, cost_usd) "
                        "VALUES (?, ?, ?, ?, ?)",
                        tok_rows,
                    )
                # Keep 30 days of history
                cutoff = int((datetime.now(timezone.utc) - timedelta(days=30)).timestamp())
                conn.execute("DELETE FROM quota_history WHERE ts < ?", (cutoff,))
                conn.execute("DELETE FROM token_samples WHERE ts < ?", (cutoff,))
        except sqlite3.Error:
            pass

    def get_quota_series(
        self, hours: int = 24, bucket_ids: Optional[list[str]] = None
    ) -> dict[str, list[tuple[int, float]]]:
        """Return {bucket_id: [(unix_ts, used_percent), ...]} over the given lookback hours."""
        cutoff = int((datetime.now(timezone.utc) - timedelta(hours=hours)).timestamp())
        result: dict[str, list[tuple[int, float]]] = {}
        try:
            with self._connection() as conn:
                if bucket_ids:
                    placeholders = ",".join("?" for _ in bucket_ids)
                    rows = conn.execute(
                        f"SELECT bucket_id, ts, used_percent FROM quota_history "
                        f"WHERE ts >= ? AND bucket_id IN ({placeholders}) ORDER BY ts ASC",
                        [cutoff, *bucket_ids],
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT bucket_id, ts, used_percent FROM quota_history "
                        "WHERE ts >= ? ORDER BY ts ASC",
                        (cutoff,),
                    ).fetchall()
                for bid, ts, used in rows:
                    result.setdefault(str(bid), []).append((int(ts), float(used)))
        except sqlite3.Error:
            pass
        return result
