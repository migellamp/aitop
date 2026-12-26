"""SQLite historical store for quota utilization trends and token snapshots."""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .models import ProviderSnapshot


class HistoryStore:
    """Persists quota % snapshots and token rate telemetry to SQLite."""

    def __init__(self, db_path: Optional[Path] = None) -> None:
        if db_path is None:
            base = Path(os.path.expanduser("~")) / ".local" / "share" / "aitop"
            base.mkdir(parents=True, exist_ok=True)
            db_path = base / "history.db"
        self.db_path = db_path
        self._last_recorded: dict[str, float] = {}
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self) -> None:
        try:
            with self._connect() as conn:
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
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_qh_ts ON quota_history(ts)"
                )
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
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_ts_ts ON token_samples(ts)"
                )
        except sqlite3.Error:
            pass

    def record_snapshots(self, snapshots: dict[str, ProviderSnapshot], min_interval_sec: int = 25) -> None:
        """Record current quota buckets & token totals (throttled per bucket)."""
        now_ts = int(datetime.now(timezone.utc).timestamp())
        quota_rows: list[tuple[int, str, str, str, float, float]] = []
        tok_rows: list[tuple[int, str, int, int, float]] = []

        for prov, snap in snapshots.items():
            for q in snap.quotas:
                key = f"q:{q.bucket_id}"
                last = self._last_recorded.get(key, 0.0)
                if now_ts - last >= min_interval_sec:
                    quota_rows.append(
                        (now_ts, prov, q.bucket_id, q.window, q.used_percent, q.remaining_percent)
                    )
                    self._last_recorded[key] = float(now_ts)
            tkey = f"t:{prov}"
            if now_ts - self._last_recorded.get(tkey, 0.0) >= min_interval_sec:
                tok_rows.append((now_ts, prov, snap.tokens_today, snap.tokens_5h, snap.total_cost_usd))
                self._last_recorded[tkey] = float(now_ts)

        if not quota_rows and not tok_rows:
            return

        try:
            with self._connect() as conn:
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
            with self._connect() as conn:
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
