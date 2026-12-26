"""OpenAI Codex collector: ChatGPT wham usage API + local `~/.codex/sessions` JSONL."""

from __future__ import annotations

import json
import os
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ..history import HistoryStore
from ..models import LogEvent, ProviderSnapshot, QuotaBucket, SessionInfo, TokenEvent
from ..pricing import estimate_cost_usd, fmt_tokens, parse_iso_dt
from .base import FileParseCache, aggregate_token_stats, http_get_json, safe_home


class CodexCollector:
    """Collects live 5h/weekly quotas and token logs from OpenAI Codex CLI."""

    USAGE_URL = "https://chatgpt.com/backend-api/wham/usage"
    MIN_POLL_INTERVAL = 120.0

    def __init__(self, store: Optional[HistoryStore] = None) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._cache = FileParseCache()
        self._api_quotas: list[QuotaBucket] = []
        self._local_quotas: list[QuotaBucket] = []
        self._plan_type: str = ""
        self._credits_info: str = ""
        self._last_api_sync: Optional[datetime] = None
        self._last_poll_attempt: float = 0.0
        self._api_latency_ms: Optional[float] = None
        self._api_error: str = ""
        self._collector_logs: list[LogEvent] = []
        self._backoff_until: float = 0.0
        self._consecutive_429: int = 0
        if self._store is not None:
            cached = self._store.load_quota_cache("codex")
            if cached:
                self._last_api_sync, self._api_quotas, _, extra = cached
                self._plan_type = str(extra.get("plan_type") or "")
                self._credits_info = str(extra.get("credits") or "")

    def _codex_dir(self) -> Path:
        env_home = os.environ.get("CODEX_HOME")
        if env_home:
            return Path(env_home).expanduser()
        return safe_home() / ".codex"

    def _read_auth(self) -> dict[str, Any]:
        auth_path = self._codex_dir() / "auth.json"
        if not auth_path.exists():
            return {}
        try:
            with auth_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                return data
        except Exception:
            pass
        return {}

    def _append_log(self, ev: LogEvent) -> None:
        with self._lock:
            self._collector_logs.append(ev)
            if len(self._collector_logs) > 60:
                self._collector_logs = self._collector_logs[-60:]

    def refresh_remote(self, force: bool = False) -> None:
        """Query ChatGPT Codex backend usage API if OAuth tokens exist."""
        now = datetime.now(timezone.utc)
        now_ts = now.timestamp()
        with self._lock:
            backoff_until = self._backoff_until
            last_poll_attempt = self._last_poll_attempt
            last_api_sync = self._last_api_sync
        if not force:
            if now_ts < backoff_until:
                return
            if last_poll_attempt > 0 and (now_ts - last_poll_attempt) < self.MIN_POLL_INTERVAL:
                return
            if (
                last_poll_attempt == 0
                and last_api_sync is not None
                and (now - last_api_sync).total_seconds() < self.MIN_POLL_INTERVAL
            ):
                with self._lock:
                    self._last_poll_attempt = last_api_sync.timestamp()
                return

        auth = self._read_auth()
        tokens = auth.get("tokens") if isinstance(auth.get("tokens"), dict) else {}
        access_token = tokens.get("access_token") or auth.get("access_token")
        account_id = tokens.get("account_id") or auth.get("account_id")
        if not access_token:
            return

        with self._lock:
            self._last_poll_attempt = now_ts
        headers = {
            "Authorization": f"Bearer {access_token}",
            "User-Agent": "codex-cli/1.0",
            "Accept": "application/json",
        }
        if account_id:
            headers["ChatGPT-Account-Id"] = str(account_id)

        data, status, ms, err, rheaders = http_get_json(self.USAGE_URL, headers=headers, timeout=10.0)

        if data is not None and status == 200:
            buckets, plan_type, credits_info = self._parse_api_usage(data)
            with self._lock:
                self._api_latency_ms = ms
                self._api_quotas = buckets
                self._plan_type = plan_type
                self._credits_info = credits_info
                self._last_api_sync = now
                self._api_error = ""
                self._consecutive_429 = 0
                self._backoff_until = 0.0
            if self._store is not None:
                self._store.save_quota_cache(
                    "codex",
                    buckets,
                    now,
                    extra={"plan_type": plan_type, "credits": credits_info},
                )
            self._append_log(
                LogEvent(
                    timestamp=now,
                    provider="codex",
                    level="INFO",
                    source="wham-api",
                    message=f"Codex usage 200 OK ({len(buckets)} windows) in {ms:.0f}ms",
                )
            )
        else:
            with self._lock:
                self._api_latency_ms = ms
                if status == 429:
                    self._consecutive_429 += 1
                    retry_hdr = 0
                    try:
                        retry_hdr = int(float(rheaders.get("retry-after", "0") or 0))
                    except ValueError:
                        retry_hdr = 0
                    cooldown = max(retry_hdr, min(600, 120 * (2 ** (self._consecutive_429 - 1))))
                    self._backoff_until = now_ts + cooldown
                    api_err = f"429 rate-limit (retry in {cooldown}s)"
                elif status == 401:
                    api_err = "Codex token expired (run `codex login`)"
                else:
                    api_err = (err or f"HTTP {status}")[:120]
                self._api_error = api_err
            self._append_log(
                LogEvent(
                    timestamp=now,
                    provider="codex",
                    level="WARN",
                    source="wham-api",
                    message=f"Codex usage API failed: {api_err}",
                )
            )

    def _parse_api_usage(self, data: dict[str, Any]) -> tuple[list[QuotaBucket], str, str]:
        plan_type = str(data.get("plan_type") or "").title()
        credits_info = ""
        buckets: list[QuotaBucket] = []

        rl = data.get("rate_limit") or {}
        for key, default_win, default_lbl in [
            ("primary_window", "5h", "5h Limit"),
            ("secondary_window", "weekly", "Weekly Limit"),
        ]:
            w = rl.get(key)
            if not isinstance(w, dict):
                continue
            used = w.get("used_percent")
            if used is None:
                continue
            used_pct = max(0.0, min(100.0, float(used)))
            rem_pct = max(0.0, min(100.0, 100.0 - used_pct))
            secs = int(w.get("limit_window_seconds") or 0)
            win = "5h" if secs <= 21600 and secs > 0 else "weekly" if secs >= 86400 else default_win
            lbl = "5h Limit" if win == "5h" else "Weekly Limit" if win == "weekly" else default_lbl
            resets_at = parse_iso_dt(w.get("reset_at"))
            buckets.append(
                QuotaBucket(
                    provider="codex",
                    bucket_id=f"codex-{win}",
                    group="Codex Rate Limit",
                    label=lbl,
                    window=win,
                    used_percent=round(used_pct, 2),
                    remaining_percent=round(rem_pct, 2),
                    resets_at=resets_at,
                )
            )

        cr = data.get("code_review_rate_limit") or {}
        cr_w = cr.get("primary_window")
        if isinstance(cr_w, dict) and cr_w.get("used_percent") is not None:
            used_pct = max(0.0, min(100.0, float(cr_w["used_percent"])))
            buckets.append(
                QuotaBucket(
                    provider="codex",
                    bucket_id="codex-review",
                    group="Code Review",
                    label="Review Window",
                    window="other",
                    used_percent=round(used_pct, 2),
                    remaining_percent=round(100.0 - used_pct, 2),
                    resets_at=parse_iso_dt(cr_w.get("reset_at")),
                )
            )

        credits = data.get("credits")
        if isinstance(credits, dict):
            if credits.get("unlimited"):
                credits_info = "Unlimited"
            elif credits.get("has_credits"):
                bal = credits.get("balance")
                credits_info = f"${bal}" if bal is not None else "Available"
            else:
                credits_info = "None"

        # If weekly limit is exhausted, mark 5h bucket as disabled/locked
        weekly_hit = any(b.window == "weekly" and b.used_percent >= 100.0 for b in buckets)
        if weekly_hit:
            for b in buckets:
                if b.window == "5h":
                    b.disabled = True
                    b.disabled_reason = "Weekly limit hit"
                    b.used_percent = 100.0
                    b.remaining_percent = 0.0
                    b.severity = "critical"

        return buckets, plan_type, credits_info

    def _parse_session_jsonl(
        self, path: Path
    ) -> tuple[list[TokenEvent], list[LogEvent], SessionInfo, Optional[tuple[datetime, list[QuotaBucket]]]]:
        events: list[TokenEvent] = []
        logs: list[LogEvent] = []
        session_id = path.stem
        cwd = ""
        model = "codex"
        first_prompt = ""
        latest_ts: Optional[datetime] = None
        latest_rl: Optional[tuple[datetime, list[QuotaBucket]]] = None

        prev_totals: Optional[tuple[int, int, int, int]] = None
        t_in = t_out = t_cr = t_rs = 0
        t_cost = 0.0

        try:
            with path.open("r", encoding="utf-8", errors="replace") as fh:
                for raw in fh:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        rec = json.loads(raw)
                    except json.JSONDecodeError:
                        continue

                    ts = parse_iso_dt(rec.get("timestamp"))
                    if ts and (latest_ts is None or ts > latest_ts):
                        latest_ts = ts

                    rtype = str(rec.get("type") or "")
                    payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}

                    if rtype == "session_meta":
                        session_id = str(payload.get("id") or session_id)
                        cwd = str(payload.get("cwd") or cwd)
                    elif rtype == "turn_context":
                        m = payload.get("model")
                        if m:
                            model = str(m)
                    elif rtype == "event_msg":
                        ptype = str(payload.get("type") or "")
                        if ptype == "token_count":
                            ev_ts = ts or latest_ts or datetime.fromtimestamp(
                                path.stat().st_mtime, tz=timezone.utc
                            )
                            # Extract rate_limits if present (5h & 7d local fallback!)
                            rls = payload.get("rate_limits")
                            if isinstance(rls, dict):
                                rl_buckets: list[QuotaBucket] = []
                                for rk, dwin, dlbl in [
                                    ("primary", "5h", "5h Limit"),
                                    ("secondary", "weekly", "Weekly Limit"),
                                ]:
                                    rb = rls.get(rk)
                                    if isinstance(rb, dict) and rb.get("used_percent") is not None:
                                        up = max(0.0, min(100.0, float(rb["used_percent"])))
                                        mins = int(rb.get("window_minutes") or 0)
                                        win = "5h" if 0 < mins <= 360 else "weekly" if mins >= 1440 else dwin
                                        lbl = "5h Limit" if win == "5h" else "Weekly Limit" if win == "weekly" else dlbl
                                        rl_buckets.append(
                                            QuotaBucket(
                                                provider="codex",
                                                bucket_id=f"codex-{win}",
                                                group="Codex Rate Limit",
                                                label=lbl,
                                                window=win,
                                                used_percent=round(up, 2),
                                                remaining_percent=round(100.0 - up, 2),
                                                resets_at=parse_iso_dt(rb.get("resets_at")),
                                            )
                                        )
                                if rl_buckets:
                                    latest_rl = (ev_ts, rl_buckets)

                            info = payload.get("info")
                            if isinstance(info, dict):
                                last_u = info.get("last_token_usage")
                                tot_u = info.get("total_token_usage")
                                in_d = out_d = cr_d = rs_d = 0
                                if isinstance(last_u, dict):
                                    in_d = int(last_u.get("input_tokens") or 0)
                                    cr_d = int(last_u.get("cached_input_tokens") or 0)
                                    out_d = int(last_u.get("output_tokens") or 0)
                                    rs_d = int(last_u.get("reasoning_output_tokens") or 0)
                                elif isinstance(tot_u, dict):
                                    cur = (
                                        int(tot_u.get("input_tokens") or 0),
                                        int(tot_u.get("cached_input_tokens") or 0),
                                        int(tot_u.get("output_tokens") or 0),
                                        int(tot_u.get("reasoning_output_tokens") or 0),
                                    )
                                    if prev_totals is not None:
                                        in_d = max(0, cur[0] - prev_totals[0])
                                        cr_d = max(0, cur[1] - prev_totals[1])
                                        out_d = max(0, cur[2] - prev_totals[2])
                                        rs_d = max(0, cur[3] - prev_totals[3])
                                    else:
                                        in_d, cr_d, out_d, rs_d = cur
                                    prev_totals = cur

                                if in_d + out_d + cr_d + rs_d > 0:
                                    # Avoid double-counting cached inside input and reasoning inside output
                                    non_cached_in = max(0, in_d - cr_d) if cr_d <= in_d else in_d
                                    non_reasoning_out = max(0, out_d - rs_d) if rs_d <= out_d else out_d
                                    cost = estimate_cost_usd(
                                        model,
                                        input_tokens=non_cached_in,
                                        output_tokens=non_reasoning_out,
                                        cache_read_tokens=cr_d,
                                        reasoning_tokens=rs_d,
                                    )
                                    t_in += non_cached_in
                                    t_out += non_reasoning_out
                                    t_cr += cr_d
                                    t_rs += rs_d
                                    t_cost += cost
                                    ev = TokenEvent(
                                        timestamp=ev_ts,
                                        provider="codex",
                                        model=model,
                                        session_id=session_id,
                                        input_tokens=non_cached_in,
                                        output_tokens=non_reasoning_out,
                                        cache_read_tokens=cr_d,
                                        reasoning_tokens=rs_d,
                                        cost_usd=cost,
                                    )
                                    events.append(ev)
                                    logs.append(
                                        LogEvent(
                                            timestamp=ev_ts,
                                            provider="codex",
                                            level="TOKEN",
                                            source="token_count",
                                            model=model,
                                            tokens=ev.total_tokens,
                                            session_id=session_id,
                                            message=(
                                                f"in:{fmt_tokens(non_cached_in)} out:{fmt_tokens(non_reasoning_out)} "
                                                f"cache:{fmt_tokens(cr_d)} reason:{fmt_tokens(rs_d)}"
                                            ),
                                        )
                                    )
                        elif ptype == "user_message":
                            msg_txt = str(payload.get("message") or "").strip().replace("\n", " ")
                            if msg_txt and not first_prompt:
                                first_prompt = msg_txt[:90]
                            if ts and msg_txt:
                                logs.append(
                                    LogEvent(
                                        timestamp=ts,
                                        provider="codex",
                                        level="CMD",
                                        source="user",
                                        message=msg_txt[:120],
                                        session_id=session_id,
                                    )
                                )
        except OSError:
            pass

        if latest_ts is None:
            try:
                latest_ts = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            except OSError:
                latest_ts = datetime.now(timezone.utc)

        now = datetime.now(timezone.utc)
        is_active = (now - latest_ts).total_seconds() < 300
        sess = SessionInfo(
            provider="codex",
            session_id=session_id,
            title=first_prompt or (Path(cwd).name if cwd else session_id[:12]),
            status="active" if is_active else "idle",
            model=model,
            project=cwd or "~/.codex",
            updated_at=latest_ts,
            size_bytes=path.stat().st_size if path.exists() else 0,
            turns=len(events),
            input_tokens=t_in,
            output_tokens=t_out + t_rs,
            cache_read_tokens=t_cr,
            cost_usd=t_cost,
            preview=first_prompt,
        )
        return events, logs, sess, latest_rl

    def collect_local(self) -> ProviderSnapshot:
        """Scan `~/.codex` sessions, auth, and history."""
        now = datetime.now(timezone.utc)
        cdir = self._codex_dir()
        binary = shutil.which("codex")
        installed = binary is not None or cdir.exists()

        auth = self._read_auth()
        tokens = auth.get("tokens") if isinstance(auth.get("tokens"), dict) else {}
        has_oauth = bool(tokens.get("access_token") or auth.get("access_token"))
        has_apikey = bool(auth.get("OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY"))
        authenticated = has_oauth or has_apikey
        auth_detail = (
            "ChatGPT OAuth"
            if has_oauth
            else "API Key"
            if has_apikey
            else "Not signed in (run `codex login`)"
        )

        with self._lock:
            api_quotas = list(self._api_quotas)
            local_quotas = list(self._local_quotas)
            collector_logs = list(self._collector_logs)
            plan_type = self._plan_type
            credits_info = self._credits_info
            last_api_sync = self._last_api_sync
            api_latency_ms = self._api_latency_ms
            api_error = self._api_error

        all_events: list[TokenEvent] = []
        all_logs: list[LogEvent] = collector_logs
        sessions: list[SessionInfo] = []
        valid_paths: set[str] = set()
        newest_rl: Optional[tuple[datetime, list[QuotaBucket]]] = None

        for sub in ("sessions", "archived_sessions"):
            sdir = cdir / sub
            if not sdir.exists():
                continue
            for p in sdir.rglob("*.jsonl"):
                valid_paths.add(str(p))
                parsed = self._cache.get_or_parse(p, self._parse_session_jsonl)
                if not parsed:
                    continue
                evs, lgs, sess, rl = parsed
                all_events.extend(evs)
                all_logs.extend(lgs)
                sessions.append(sess)
                if rl and (newest_rl is None or rl[0] > newest_rl[0]):
                    newest_rl = rl

        self._cache.prune(valid_paths)
        if newest_rl:
            local_quotas = list(newest_rl[1])
            with self._lock:
                self._local_quotas = list(newest_rl[1])

        quotas = api_quotas if api_quotas else local_quotas
        sessions.sort(
            key=lambda s: s.updated_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        all_logs.sort(key=lambda x: x.timestamp, reverse=True)

        if not installed:
            status = "standby"
            detail = "Waiting for ~/.codex (auto-detects)"
        elif api_quotas and not api_error:
            status = "live"
            detail = "Wham API + Session Logs"
        elif local_quotas:
            status = "live" if not api_error else "local-only"
            detail = "Session Rate Limits + Logs"
        elif all_events:
            status = "local-only"
            detail = api_error[:50] or "Local Session Logs"
        else:
            status = "standby"
            detail = auth_detail

        plan = f"Codex {plan_type}" if plan_type else "OpenAI Codex"
        extra_meta = {
            "binary": binary or "not installed",
            "auth": auth_detail,
            "credits": credits_info or "—",
            "watch_path": str(cdir),
        }

        snap = ProviderSnapshot(
            provider="codex",
            display_name="OpenAI Codex",
            status=status,
            status_detail=detail,
            plan=plan,
            installed=installed,
            authenticated=authenticated,
            auth_detail=auth_detail,
            data_dir=str(cdir),
            quotas=list(quotas),
            token_events=all_events,
            sessions=sessions,
            logs=all_logs[:250],
            active_sessions=sum(1 for s in sessions if s.status == "active"),
            last_local_sync=now,
            last_api_sync=last_api_sync,
            api_latency_ms=api_latency_ms,
            api_error=api_error,
            extra_meta=extra_meta,
        )
        aggregate_token_stats(snap, all_events)
        return snap
