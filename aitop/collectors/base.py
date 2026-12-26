"""Shared utilities for provider collectors."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from ..models import ProviderSnapshot, TokenEvent


class FileParseCache:
    """Caches parsed file results keyed by (path, mtime_ns, size)."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[int, int, Any]] = {}

    def get_or_parse(self, path: Path, parser: Callable[[Path], Any]) -> Any:
        key = str(path)
        try:
            st = path.stat()
        except OSError:
            self._cache.pop(key, None)
            return None
        cached = self._cache.get(key)
        if cached and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
        result = parser(path)
        self._cache[key] = (st.st_mtime_ns, st.st_size, result)
        return result

    def prune(self, valid_paths: set[str]) -> None:
        stale = [k for k in self._cache if k not in valid_paths]
        for k in stale:
            self._cache.pop(k, None)


def http_get_json(
    url: str,
    headers: dict[str, str],
    timeout: float = 10.0,
) -> tuple[Optional[dict[str, Any]], Optional[int], float, str, dict[str, str]]:
    """Perform an HTTP GET returning (json_data, status_code, latency_ms, error_msg, resp_headers)."""
    t0 = time.monotonic()
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            ms = (time.monotonic() - t0) * 1000.0
            rheaders = {k.lower(): v for k, v in resp.headers.items()}
            return json.loads(raw), resp.status, ms, "", rheaders
    except urllib.error.HTTPError as e:
        ms = (time.monotonic() - t0) * 1000.0
        rheaders = {k.lower(): v for k, v in e.headers.items()} if e.headers else {}
        body = ""
        try:
            body = e.read().decode("utf-8", errors="replace")[:200]
        except Exception:
            pass
        return None, e.code, ms, f"HTTP {e.code}: {body.strip() or e.reason}", rheaders
    except Exception as e:
        ms = (time.monotonic() - t0) * 1000.0
        return None, None, ms, str(e), {}


def aggregate_token_stats(snapshot: ProviderSnapshot, events: list[TokenEvent]) -> None:
    """Populate aggregate token & cost counters on a ProviderSnapshot from TokenEvents."""
    now = datetime.now(timezone.utc)
    start_today = (
        datetime.now()
        .astimezone()
        .replace(hour=0, minute=0, second=0, microsecond=0)
        .astimezone(timezone.utc)
    )
    cutoff_5h = now - timedelta(hours=5)
    cutoff_7d = now - timedelta(days=7)

    t_in = t_out = t_cr = t_cw = t_rs = 0
    t_cost = 0.0
    t_today = t_5h = t_7d = 0
    latest_ts: Optional[datetime] = None
    latest_model = ""

    for ev in events:
        t_in += ev.input_tokens
        t_out += ev.output_tokens
        t_cr += ev.cache_read_tokens
        t_cw += ev.cache_write_tokens
        t_rs += ev.reasoning_tokens
        t_cost += ev.cost_usd
        tot = ev.total_tokens
        if ev.timestamp >= start_today:
            t_today += tot
        if ev.timestamp >= cutoff_5h:
            t_5h += tot
        if ev.timestamp >= cutoff_7d:
            t_7d += tot
        if ev.model and (latest_ts is None or ev.timestamp >= latest_ts):
            latest_ts = ev.timestamp
            latest_model = ev.model

    snapshot.total_input_tokens = t_in
    snapshot.total_output_tokens = t_out
    snapshot.total_cache_read_tokens = t_cr
    snapshot.total_cache_write_tokens = t_cw
    snapshot.total_reasoning_tokens = t_rs
    snapshot.total_cost_usd = t_cost
    snapshot.tokens_today = t_today
    snapshot.tokens_5h = t_5h
    snapshot.tokens_7d = t_7d
    if latest_model:
        snapshot.latest_model = latest_model


def safe_home() -> Path:
    return Path(os.path.expanduser("~"))
