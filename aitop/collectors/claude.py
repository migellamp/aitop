"""Claude Code collector: Anthropic OAuth usage API + local JSONL sessions & logs."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ..history import HistoryStore
from ..models import (
    BreakdownItem,
    LogEvent,
    ProviderSnapshot,
    QuotaBucket,
    SessionInfo,
    TokenEvent,
)
from ..pricing import estimate_cost_usd, fmt_countdown, fmt_tokens, parse_iso_dt
from .base import FileParseCache, aggregate_token_stats, http_get_json, safe_home


class ClaudeCollector:
    """Collects live 5h/weekly quotas via Anthropic OAuth API and local Claude Code logs."""

    USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
    MIN_POLL_INTERVAL = 180.0  # Anthropic OAuth usage endpoint strictly rate-limits frequent polling
    KEYCHAIN_CACHE_TTL = 60.0

    def __init__(self, store: Optional[HistoryStore] = None) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._cache = FileParseCache()
        self._quotas: list[QuotaBucket] = []
        self._breakdown: list[BreakdownItem] = []
        self._extra_meta: dict[str, str] = {}
        self._last_api_sync: Optional[datetime] = None
        self._last_poll_attempt: float = 0.0
        self._api_latency_ms: Optional[float] = None
        self._api_error: str = ""
        self._collector_logs: list[LogEvent] = []
        self._backoff_until: float = 0.0
        self._consecutive_429: int = 0
        self._keychain_cache: tuple[float, dict[str, Any]] = (0.0, {})
        if self._store is not None:
            cached = self._store.load_quota_cache("claude")
            if cached:
                self._last_api_sync, self._quotas, self._breakdown, extra = cached
                for k, v in extra.items():
                    self._extra_meta[str(k)] = str(v)

    def _claude_dir(self) -> Path:
        return safe_home() / ".claude"

    def _read_keychain_oauth(self, force: bool = False) -> dict[str, Any]:
        """Read Claude Code OAuth metadata from macOS Keychain (in-memory only, cached)."""
        if sys.platform != "darwin":
            return {}
        now_m = time.monotonic()
        with self._lock:
            cached_ts, cached_val = self._keychain_cache
        if not force and cached_ts > 0.0 and (now_m - cached_ts) < self.KEYCHAIN_CACHE_TTL:
            return dict(cached_val)
        result: dict[str, Any] = {}
        try:
            proc = subprocess.run(
                [
                    "security",
                    "find-generic-password",
                    "-s",
                    "Claude Code-credentials",
                    "-w",
                ],
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout.strip())
                oauth = data.get("claudeAiOauth") if isinstance(data, dict) else None
                if isinstance(oauth, dict):
                    result = oauth
        except Exception:
            pass
        with self._lock:
            self._keychain_cache = (now_m, dict(result))
        return result

    def _read_oauth_meta(self, force_keychain: bool = False) -> dict[str, Any]:
        cred_path = self._claude_dir() / ".credentials.json"
        if cred_path.exists():
            try:
                with cred_path.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
                oauth = data.get("claudeAiOauth")
                if isinstance(oauth, dict) and oauth.get("accessToken"):
                    return oauth
            except Exception:
                pass
        return self._read_keychain_oauth(force=force_keychain)

    def _append_log(self, ev: LogEvent) -> None:
        with self._lock:
            self._collector_logs.append(ev)
            if len(self._collector_logs) > 60:
                self._collector_logs = self._collector_logs[-60:]

    def refresh_remote(self, force: bool = False) -> None:
        """Query Anthropic OAuth usage endpoint for 5h & 7d utilization."""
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
            # Avoid hitting Anthropic immediately on restart if disk cache is still fresh (< 3 min)
            if (
                last_poll_attempt == 0
                and last_api_sync is not None
                and (now - last_api_sync).total_seconds() < self.MIN_POLL_INTERVAL
            ):
                with self._lock:
                    self._last_poll_attempt = last_api_sync.timestamp()
                return

        oauth = self._read_oauth_meta(force_keychain=force)
        access_token = oauth.get("accessToken")
        if not access_token:
            with self._lock:
                self._api_error = "No Claude OAuth credentials"
            return

        with self._lock:
            self._last_poll_attempt = now_ts
        headers = {
            "Authorization": f"Bearer {access_token}",
            "anthropic-beta": "oauth-2025-04-20",
            "User-Agent": "claude-code/2.1",
            "Accept": "application/json",
        }
        data, status, ms, err, rheaders = http_get_json(self.USAGE_URL, headers=headers, timeout=10.0)

        if data is not None and status == 200:
            buckets, breakdown, extra_updates = self._parse_usage_response(data)
            with self._lock:
                self._api_latency_ms = ms
                self._quotas = buckets
                self._breakdown = breakdown
                self._extra_meta.update(extra_updates)
                self._last_api_sync = now
                self._api_error = ""
                self._consecutive_429 = 0
                self._backoff_until = 0.0
                extra_copy = dict(self._extra_meta)
            if self._store is not None:
                self._store.save_quota_cache(
                    "claude",
                    buckets,
                    now,
                    breakdown=breakdown,
                    extra=extra_copy,
                )
            self._append_log(
                LogEvent(
                    timestamp=now,
                    provider="claude",
                    level="INFO",
                    source="oauth-api",
                    message=f"Usage API 200 OK ({len(buckets)} limits) in {ms:.0f}ms",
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
                    cooldown = max(retry_hdr, min(600, 180 * (2 ** (self._consecutive_429 - 1))))
                    self._backoff_until = now_ts + cooldown
                    api_err = f"429 rate-limit (retry in {cooldown}s)"
                elif status == 401:
                    api_err = "OAuth token expired (run `claude` to refresh)"
                else:
                    api_err = (err or f"HTTP {status}")[:120]
                self._api_error = api_err
            self._append_log(
                LogEvent(
                    timestamp=now,
                    provider="claude",
                    level="WARN",
                    source="oauth-api",
                    message=f"Usage API failed: {api_err}",
                )
            )

    def _parse_usage_response(
        self, data: dict[str, Any]
    ) -> tuple[list[QuotaBucket], list[BreakdownItem], dict[str, str]]:
        buckets: list[QuotaBucket] = []

        def _add_bucket(
            bid: str,
            group: str,
            label: str,
            window: str,
            obj: Optional[dict[str, Any]],
            severity: str = "normal",
        ) -> None:
            if not isinstance(obj, dict):
                return
            util = obj.get("utilization_precise")
            if util is None:
                util = obj.get("utilization")
            if util is None:
                return
            used = max(0.0, min(100.0, float(util)))
            rem = max(0.0, min(100.0, 100.0 - used))
            buckets.append(
                QuotaBucket(
                    provider="claude",
                    bucket_id=bid,
                    group=group,
                    label=label,
                    window=window,
                    used_percent=round(used, 2),
                    remaining_percent=round(rem, 2),
                    resets_at=parse_iso_dt(obj.get("resets_at")),
                    severity=severity,
                )
            )

        # Extract severity & active flags from `limits` array if present
        sev_map: dict[str, str] = {}
        active_map: dict[str, bool] = {}
        for lim in data.get("limits") or []:
            if isinstance(lim, dict):
                kind = str(lim.get("kind") or "")
                sev_map[kind] = str(lim.get("severity") or "normal")
                if "is_active" in lim:
                    active_map[kind] = bool(lim["is_active"])

        seven_day_obj = data.get("seven_day") if isinstance(data.get("seven_day"), dict) else {}
        seven_day_util = seven_day_obj.get("utilization_precise")
        if seven_day_util is None:
            seven_day_util = seven_day_obj.get("utilization")
        weekly_exhausted = seven_day_util is not None and float(seven_day_util) >= 100.0

        five_hour_obj = data.get("five_hour") if isinstance(data.get("five_hour"), dict) else None
        five_hour_locked = bool(
            (five_hour_obj and five_hour_obj.get("locked_reason"))
            or (weekly_exhausted and active_map.get("session") is False)
            or weekly_exhausted
        )

        if five_hour_obj is not None:
            if five_hour_locked:
                buckets.append(
                    QuotaBucket(
                        provider="claude",
                        bucket_id="claude-5h",
                        group="Claude Plan",
                        label="5h Session",
                        window="5h",
                        used_percent=100.0,
                        remaining_percent=0.0,
                        resets_at=parse_iso_dt(five_hour_obj.get("resets_at")),
                        severity="critical",
                        disabled=True,
                        disabled_reason=str(five_hour_obj.get("locked_reason") or "Weekly limit hit"),
                    )
                )
            else:
                _add_bucket(
                    "claude-5h",
                    "Claude Plan",
                    "5h Session",
                    "5h",
                    five_hour_obj,
                    sev_map.get("session", "normal"),
                )
        _add_bucket(
            "claude-weekly",
            "Claude Plan",
            "Weekly All",
            "weekly",
            data.get("seven_day"),
            sev_map.get("weekly_all", "normal"),
        )
        _add_bucket(
            "claude-weekly-sonnet",
            "Model Scopes",
            "Weekly Sonnet",
            "weekly",
            data.get("seven_day_sonnet"),
        )
        _add_bucket(
            "claude-weekly-opus",
            "Model Scopes",
            "Weekly Opus",
            "weekly",
            data.get("seven_day_opus"),
        )

        # Parse 7-day breakdown (Claude Code, Chats, Cowork, Other)
        bd_items: list[BreakdownItem] = []
        bd = data.get("seven_day_breakdown") or {}
        for row in bd.get("rows") or []:
            if isinstance(row, dict):
                pct = float(row.get("percent") or 0.0)
                bd_items.append(
                    BreakdownItem(
                        label=str(row.get("display_name") or row.get("key") or "Other"),
                        percent=pct,
                    )
                )

        extra = data.get("extra_usage") or {}
        spend = data.get("spend") or {}
        used_amt = spend.get("used") or {}
        minor = used_amt.get("amount_minor") or 0
        exp = used_amt.get("exponent") or 2
        extra_updates = {
            "extra_usage": "enabled" if extra.get("is_enabled") else "disabled",
            "spend_used": f"${minor / (10 ** exp):.2f}",
        }
        return buckets, bd_items, extra_updates

    def _parse_project_jsonl(
        self, path: Path
    ) -> tuple[list[TokenEvent], list[LogEvent], SessionInfo]:
        # Deduplicate assistant usage by requestId or message.id
        assistant_by_key: dict[str, TokenEvent] = {}
        logs: list[LogEvent] = []
        session_id = path.stem
        project_slug = path.parent.name
        project_name = project_slug.replace("-", "/").lstrip("/") or "default"
        resolved_cwd = ""
        first_prompt = ""
        latest_ts: Optional[datetime] = None
        latest_model = ""
        cost_state_usd = 0.0
        turns = 0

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

                    rtype = str(rec.get("type") or "")
                    if not resolved_cwd and isinstance(rec.get("cwd"), str) and rec["cwd"].strip():
                        resolved_cwd = rec["cwd"].strip()
                    ts = parse_iso_dt(rec.get("timestamp"))
                    if ts and (latest_ts is None or ts > latest_ts):
                        latest_ts = ts

                    if rtype == "user" and not rec.get("isMeta"):
                        msg = rec.get("message") or {}
                        content = msg.get("content", "")
                        if isinstance(content, list):
                            parts = [
                                str(c.get("text") or "")
                                for c in content
                                if isinstance(c, dict) and c.get("type") == "text"
                            ]
                            content = " ".join(parts)
                        text = str(content).strip().replace("\n", " ")
                        if text and not first_prompt and not text.startswith("<"):
                            first_prompt = text[:90]
                        if ts and text:
                            logs.append(
                                LogEvent(
                                    timestamp=ts,
                                    provider="claude",
                                    level="CMD",
                                    source="user",
                                    message=text[:120],
                                    session_id=session_id,
                                )
                            )

                    elif rtype == "assistant":
                        msg = rec.get("message")
                        if not isinstance(msg, dict):
                            continue
                        usage = msg.get("usage")
                        model = str(msg.get("model") or "")
                        if model:
                            latest_model = model
                        if isinstance(usage, dict):
                            in_tok = int(usage.get("input_tokens") or 0)
                            out_tok = int(usage.get("output_tokens") or 0)
                            cr_tok = int(usage.get("cache_read_input_tokens") or 0)
                            cw_tok = int(usage.get("cache_creation_input_tokens") or 0)
                            req_key = str(
                                rec.get("requestId")
                                or msg.get("id")
                                or rec.get("uuid")
                                or f"turn-{len(assistant_by_key)}"
                            )
                            cost = rec.get("costUSD")
                            cost_val = (
                                float(cost)
                                if cost is not None
                                else estimate_cost_usd(
                                    model,
                                    input_tokens=in_tok,
                                    output_tokens=out_tok,
                                    cache_read_tokens=cr_tok,
                                    cache_write_tokens=cw_tok,
                                )
                            )
                            ev_ts = ts or latest_ts or datetime.fromtimestamp(
                                path.stat().st_mtime, tz=timezone.utc
                            )
                            ev = TokenEvent(
                                timestamp=ev_ts,
                                provider="claude",
                                model=model or "claude",
                                session_id=session_id,
                                input_tokens=in_tok,
                                output_tokens=out_tok,
                                cache_read_tokens=cr_tok,
                                cache_write_tokens=cw_tok,
                                cost_usd=cost_val,
                            )
                            prev = assistant_by_key.get(req_key)
                            if prev is None or ev.output_tokens >= prev.output_tokens:
                                assistant_by_key[req_key] = ev

                    elif rtype == "cost-state":
                        c = rec.get("totalCostUSD")
                        if c is not None:
                            cost_state_usd = max(cost_state_usd, float(c))

                    elif rtype == "system" and ts:
                        sub = str(rec.get("subtype") or "system")
                        content = str(rec.get("content") or "").strip().replace("\n", " ")
                        if content:
                            logs.append(
                                LogEvent(
                                    timestamp=ts,
                                    provider="claude",
                                    level="INFO",
                                    source=sub,
                                    message=content[:120],
                                    session_id=session_id,
                                )
                            )
        except OSError:
            pass

        events = list(assistant_by_key.values())
        turns = len(events)
        t_in = sum(e.input_tokens for e in events)
        t_out = sum(e.output_tokens for e in events)
        t_cr = sum(e.cache_read_tokens for e in events)
        t_cost = max(cost_state_usd, sum(e.cost_usd for e in events))

        for ev in events:
            logs.append(
                LogEvent(
                    timestamp=ev.timestamp,
                    provider="claude",
                    level="TOKEN",
                    source="assistant",
                    model=ev.model,
                    tokens=ev.total_tokens,
                    session_id=session_id,
                    message=(
                        f"in:{fmt_tokens(ev.input_tokens)} out:{fmt_tokens(ev.output_tokens)} "
                        f"cache:{fmt_tokens(ev.cache_read_tokens)}"
                    ),
                )
            )

        if latest_ts is None:
            try:
                latest_ts = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            except OSError:
                latest_ts = datetime.now(timezone.utc)

        final_project = resolved_cwd or project_name
        project_short = Path(resolved_cwd).name if resolved_cwd else project_name
        now = datetime.now(timezone.utc)
        is_active = (now - latest_ts).total_seconds() < 300
        sess = SessionInfo(
            provider="claude",
            session_id=session_id,
            title=first_prompt or f"{project_short} ({session_id[:8]})",
            status="active" if is_active else "idle",
            model=latest_model,
            project=final_project,
            updated_at=latest_ts,
            size_bytes=path.stat().st_size if path.exists() else 0,
            turns=turns,
            input_tokens=t_in,
            output_tokens=t_out,
            cache_read_tokens=t_cr,
            cost_usd=t_cost,
            preview=first_prompt,
        )
        return events, logs, sess

    def _parse_history(self, path: Path) -> list[LogEvent]:
        logs: list[LogEvent] = []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
            for line in lines:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except json.JSONDecodeError:
                    continue
                ts = parse_iso_dt(rec.get("timestamp"))
                disp = str(rec.get("display") or "").strip().replace("\n", " ")
                if ts and disp:
                    logs.append(
                        LogEvent(
                            timestamp=ts,
                            provider="claude",
                            level="CMD",
                            source="history",
                            message=f"{disp[:110]} ({rec.get('project', '')})",
                            session_id=str(rec.get("sessionId") or ""),
                        )
                    )
        except OSError:
            pass
        return logs

    def _parse_daemon_log(self, path: Path) -> list[LogEvent]:
        logs: list[LogEvent] = []
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
            fallback_ts = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
            for line in lines:
                text = line.strip()
                if not text:
                    continue
                lvl = "ERROR" if "error" in text.lower() else "WARN" if "warn" in text.lower() else "INFO"
                # Try parsing leading ISO timestamp if present
                ts = fallback_ts
                parts = text.split(" ", 1)
                maybe_ts = parse_iso_dt(parts[0].strip("[]"))
                if maybe_ts:
                    ts = maybe_ts
                    text = parts[1] if len(parts) > 1 else text
                logs.append(
                    LogEvent(
                        timestamp=ts,
                        provider="claude",
                        level=lvl,
                        source="daemon",
                        message=text[:130],
                    )
                )
        except OSError:
            pass
        return logs

    def collect_local(self) -> ProviderSnapshot:
        """Scan local Claude Code logs/sessions and merge with OAuth usage state."""
        now = datetime.now(timezone.utc)
        cdir = self._claude_dir()
        binary = shutil.which("claude") or (
            str(safe_home() / ".local" / "bin" / "claude")
            if (safe_home() / ".local" / "bin" / "claude").exists()
            else None
        )
        installed = binary is not None or cdir.exists()

        oauth = self._read_oauth_meta()
        authenticated = bool(oauth.get("accessToken"))
        sub_type = str(oauth.get("subscriptionType") or "").title()
        rate_tier = str(oauth.get("rateLimitTier") or "")
        exp_dt = parse_iso_dt(oauth.get("expiresAt"))
        if authenticated:
            if exp_dt and exp_dt > now:
                auth_detail = f"OAuth valid ({fmt_countdown(exp_dt, now)} left)"
            elif exp_dt:
                auth_detail = "OAuth token expired"
            else:
                auth_detail = "OAuth configured"
        else:
            auth_detail = "Not signed in"

        with self._lock:
            quotas = list(self._quotas)
            breakdown = list(self._breakdown)
            collector_logs = list(self._collector_logs)
            extra_meta = dict(self._extra_meta)
            last_api_sync = self._last_api_sync
            api_latency_ms = self._api_latency_ms
            api_error = self._api_error

        all_events: list[TokenEvent] = []
        all_logs: list[LogEvent] = collector_logs
        sessions: list[SessionInfo] = []
        valid_paths: set[str] = set()

        proj_dir = cdir / "projects"
        if proj_dir.exists():
            for p in proj_dir.rglob("*.jsonl"):
                valid_paths.add(str(p))
                parsed = self._cache.get_or_parse(p, self._parse_project_jsonl)
                if not parsed:
                    continue
                evs, lgs, sess = parsed
                all_events.extend(evs)
                all_logs.extend(lgs)
                sessions.append(sess)

        hist_path = cdir / "history.jsonl"
        if hist_path.exists():
            valid_paths.add(str(hist_path))
            hl = self._cache.get_or_parse(hist_path, self._parse_history)
            if hl:
                all_logs.extend(hl)

        dlog_path = cdir / "daemon.log"
        if dlog_path.exists():
            valid_paths.add(str(dlog_path))
            dl = self._cache.get_or_parse(dlog_path, self._parse_daemon_log)
            if dl:
                all_logs.extend(dl)

        self._cache.prune(valid_paths)

        # Count live session json files in ~/.claude/sessions
        active_sess_files = 0
        sdir = cdir / "sessions"
        if sdir.exists():
            active_sess_files = sum(1 for f in sdir.glob("*.json"))

        sessions.sort(
            key=lambda s: s.updated_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        all_logs.sort(key=lambda x: x.timestamp, reverse=True)

        if not installed:
            status = "standby"
            detail = "Claude CLI not installed"
        elif quotas and not api_error:
            status = "live"
            detail = "OAuth API + Local Logs"
        elif quotas and api_error:
            status = "stale"
            detail = api_error[:50]
        elif authenticated:
            status = "local-only"
            detail = api_error[:50] or "Waiting for OAuth API"
        else:
            status = "standby"
            detail = "Run `claude` to authenticate"

        meta = extra_meta
        meta["binary"] = binary or "not found"
        meta["tier"] = rate_tier or "default"
        meta["session_files"] = str(active_sess_files)

        snap = ProviderSnapshot(
            provider="claude",
            display_name="Claude Code",
            status=status,
            status_detail=detail,
            plan=f"Claude {sub_type}" if sub_type else "Claude Code",
            installed=installed,
            authenticated=authenticated,
            auth_detail=auth_detail,
            data_dir=str(cdir),
            quotas=quotas,
            breakdown=breakdown,
            token_events=all_events,
            sessions=sessions,
            logs=all_logs[:250],
            active_sessions=max(
                active_sess_files, sum(1 for s in sessions if s.status == "active")
            ),
            last_local_sync=now,
            last_api_sync=last_api_sync,
            api_latency_ms=api_latency_ms,
            api_error=api_error,
            extra_meta=meta,
        )
        aggregate_token_stats(snap, all_events)
        # Preserve cost-state totals if higher than per-message estimates
        sess_cost = sum(s.cost_usd for s in sessions)
        if sess_cost > snap.total_cost_usd:
            snap.total_cost_usd = sess_cost
        return snap
