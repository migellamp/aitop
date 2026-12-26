"""Antigravity (AGY) collector: quotas via `agy usage --json`, transcripts & conversations."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from ..history import HistoryStore
from ..models import LogEvent, ProviderSnapshot, QuotaBucket, SessionInfo, TokenEvent
from ..pricing import estimate_cost_usd, fmt_tokens, parse_iso_dt
from .base import FileParseCache, aggregate_token_stats, safe_home

_CONV_LINE_RE = re.compile(
    r"^(?P<id>[0-9a-f-]{8,})\s+"
    r"(?P<size>[0-9.]+\s*(?:B|KB|MB|GB))\s+"
    r"(?P<mod>\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2})\s+"
    r"(?P<status>\S+)\s*"
    r"(?P<title>.*)$"
)


def _parse_size_str(s: str) -> int:
    m = re.match(r"([0-9.]+)\s*(B|KB|MB|GB)", s.strip(), re.IGNORECASE)
    if not m:
        return 0
    val = float(m.group(1))
    unit = m.group(2).upper()
    mult = {"B": 1, "KB": 1024, "MB": 1048576, "GB": 1073741824}.get(unit, 1)
    return int(val * mult)


def _extract_json_from_output(output: str) -> Optional[dict[str, Any]]:
    """Extract the JSON payload even if log lines precede it."""
    text = output.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # Scan lines backwards for a JSON object line
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") and line.endswith("}"):
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
    idx = text.find("{")
    if idx != -1:
        try:
            return json.loads(text[idx:])
        except json.JSONDecodeError:
            pass
    return None


class AgyCollector:
    """Collects live quota, token usage, conversations, and logs from Antigravity CLI."""

    def __init__(self, store: Optional[HistoryStore] = None) -> None:
        self._store = store
        self._lock = threading.Lock()
        self._cache = FileParseCache()
        self._quotas: list[QuotaBucket] = []
        self._conv_meta: dict[str, dict[str, Any]] = {}
        self._last_api_sync: Optional[datetime] = None
        self._api_latency_ms: Optional[float] = None
        self._api_error: str = ""
        self._collector_logs: list[LogEvent] = []
        self._quota_description: str = ""
        if self._store is not None:
            cached = self._store.load_quota_cache("agy")
            if cached:
                self._last_api_sync, self._quotas, _, _ = cached

    def _find_binary(self) -> Optional[str]:
        found = shutil.which("agy")
        if found:
            return found
        fallback = safe_home() / ".local" / "bin" / "agy"
        if fallback.exists():
            return str(fallback)
        return None

    def _brain_dirs(self) -> list[Path]:
        gemini_dir = safe_home() / ".gemini"
        return [
            gemini_dir / "antigravity-cli" / "brain",
            gemini_dir / "antigravity" / "brain",
        ]

    def _brain_dir(self) -> Path:
        for d in self._brain_dirs():
            if d.exists():
                return d
        return self._brain_dirs()[0]

    def refresh_remote(self, force: bool = False) -> None:
        """Query `agy usage --json` and `agy conversations list`."""
        now = datetime.now(timezone.utc)
        binary = self._find_binary()
        if not binary:
            with self._lock:
                self._api_error = "agy binary not found"
            return

        # 1. Quota usage
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [binary, "usage", "--json"],
                capture_output=True,
                text=True,
                timeout=14,
            )
            ms = (time.monotonic() - t0) * 1000.0
            data = _extract_json_from_output(proc.stdout)
            if proc.returncode == 0 and data and data.get("status") == "SUCCESS":
                buckets, desc = self._parse_usage_json(data)
                with self._lock:
                    self._api_latency_ms = ms
                    self._quotas = buckets
                    self._quota_description = desc
                    self._last_api_sync = now
                    self._api_error = ""
                if self._store is not None:
                    self._store.save_quota_cache("agy", buckets, now)
                self._append_log(
                    LogEvent(
                        timestamp=now,
                        provider="agy",
                        level="INFO",
                        source="usage-cli",
                        message=f"Quota refreshed ({len(buckets)} buckets) in {ms:.0f}ms",
                    )
                )
            else:
                err_tail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip().splitlines()
                msg = err_tail[-1][:140] if err_tail else f"exit {proc.returncode}"
                with self._lock:
                    self._api_latency_ms = ms
                    self._api_error = msg
                self._append_log(
                    LogEvent(
                        timestamp=now,
                        provider="agy",
                        level="WARN",
                        source="usage-cli",
                        message=f"agy usage failed: {msg}",
                    )
                )
        except subprocess.TimeoutExpired:
            with self._lock:
                self._api_error = "agy usage timed out (14s)"
            self._append_log(
                LogEvent(
                    timestamp=now,
                    provider="agy",
                    level="WARN",
                    source="usage-cli",
                    message="agy usage timed out (14s)",
                )
            )
        except Exception as e:
            err_msg = str(e)[:140]
            with self._lock:
                self._api_error = err_msg
            self._append_log(
                LogEvent(
                    timestamp=now,
                    provider="agy",
                    level="ERROR",
                    source="usage-cli",
                    message=f"agy usage error: {err_msg}",
                )
            )

        # 2. Conversations list (for titles, sizes, active/idle status)
        try:
            proc2 = subprocess.run(
                [binary, "conversations", "list", "--limit", "40", "--sort", "age"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            if proc2.returncode == 0 and proc2.stdout:
                local_tz = datetime.now().astimezone().tzinfo
                parsed: dict[str, dict[str, Any]] = {}
                for line in proc2.stdout.splitlines():
                    m = _CONV_LINE_RE.match(line.strip())
                    if m:
                        cid = m.group("id")
                        mod_dt = None
                        try:
                            mod_dt = (
                                datetime.strptime(m.group("mod"), "%Y-%m-%d %H:%M")
                                .replace(tzinfo=local_tz)
                                .astimezone(timezone.utc)
                            )
                        except ValueError:
                            pass
                        parsed[cid] = {
                            "size_bytes": _parse_size_str(m.group("size")),
                            "updated_at": mod_dt,
                            "status": m.group("status").lower(),
                            "title": m.group("title").strip() or cid[:12],
                        }
                if parsed:
                    with self._lock:
                        self._conv_meta = parsed
        except Exception:
            pass

    def _parse_usage_json(self, data: dict[str, Any]) -> tuple[list[QuotaBucket], str]:
        cmd = data.get("command") or {}
        cdata = cmd.get("data") or {}
        quota_desc = str(cdata.get("description") or "")
        groups = cdata.get("groups") or []
        buckets: list[QuotaBucket] = []

        for grp in groups:
            gname = str(grp.get("name") or "AGY")
            short_group = (
                "Gemini"
                if "gemini" in gname.lower()
                else "3P (Claude/GPT)"
                if ("claude" in gname.lower() or "gpt" in gname.lower())
                else gname
            )
            raw_buckets = grp.get("buckets") or []
            weekly_exhausted = any(
                str(b.get("window") or "").lower() == "weekly"
                and (
                    b.get("remaining_fraction") is not None
                    and float(b.get("remaining_fraction")) <= 0.0
                )
                for b in raw_buckets
                if isinstance(b, dict)
            )
            for b in raw_buckets:
                if not isinstance(b, dict):
                    continue
                bid = str(b.get("id") or f"{short_group}-{b.get('window', '')}")
                window = str(b.get("window") or "other").lower()
                is_disabled = bool(b.get("disabled", False)) or (
                    window == "5h" and weekly_exhausted
                )
                raw_rem = b.get("remaining_fraction")
                rem_frac = 1.0 if raw_rem is None else float(raw_rem)
                if is_disabled:
                    rem_pct = 0.0
                    used_pct = 100.0
                else:
                    rem_pct = max(0.0, min(100.0, rem_frac * 100.0))
                    used_pct = max(0.0, min(100.0, 100.0 - rem_pct))
                label = (
                    "5h Limit"
                    if window == "5h"
                    else "Weekly Limit"
                    if window == "weekly"
                    else str(b.get("name") or window)
                )
                desc = str(b.get("description") or "")
                disabled_reason = (
                    "Weekly limit hit"
                    if is_disabled and ("weekly" in desc.lower() or weekly_exhausted)
                    else "Disabled"
                    if is_disabled
                    else ""
                )
                buckets.append(
                    QuotaBucket(
                        provider="agy",
                        bucket_id=bid,
                        group=short_group,
                        label=label,
                        window=window,
                        used_percent=round(used_pct, 2),
                        remaining_percent=round(rem_pct, 2),
                        resets_at=parse_iso_dt(b.get("reset_time")),
                        description=desc,
                        severity="critical" if (is_disabled or used_pct >= 90.0) else "normal",
                        disabled=is_disabled,
                        disabled_reason=disabled_reason,
                    )
                )
        # Sort so 5h comes before weekly within each group
        order = {"5h": 0, "weekly": 1}
        buckets.sort(key=lambda b: (0 if "Gemini" in b.group else 1, order.get(b.window, 2)))
        return buckets, quota_desc

    def _parse_transcript(self, path: Path) -> tuple[list[TokenEvent], list[LogEvent], dict[str, Any]]:
        events: list[TokenEvent] = []
        logs: list[LogEvent] = []
        session_id = path.parent.parent.parent.name
        first_user_prompt = ""
        latest_ts: Optional[datetime] = None
        latest_model = ""
        turns = 0
        t_in = t_out = t_cr = 0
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
                    rtype = str(rec.get("type") or "")
                    ts = parse_iso_dt(rec.get("created_at"))
                    if ts is None:
                        continue
                    if latest_ts is None or ts > latest_ts:
                        latest_ts = ts

                    if rtype == "USER_INPUT":
                        content = str(rec.get("content") or "").strip().replace("\n", " ")
                        # Strip XML tags if wrapped
                        content = re.sub(r"<[^>]+>", "", content).strip()
                        if content and not first_user_prompt:
                            first_user_prompt = content[:90]
                        logs.append(
                            LogEvent(
                                timestamp=ts,
                                provider="agy",
                                level="CMD",
                                source="user",
                                message=content[:120] or "(user message)",
                                session_id=session_id,
                            )
                        )
                    elif rtype == "PLANNER_RESPONSE":
                        model = str(rec.get("model") or "gemini")
                        in_tok = int(rec.get("input_tokens") or 0)
                        out_tok = int(rec.get("output_tokens") or 0)
                        cr_tok = int(rec.get("cache_read_tokens") or 0)
                        cost = estimate_cost_usd(
                            model,
                            input_tokens=in_tok,
                            output_tokens=out_tok,
                            cache_read_tokens=cr_tok,
                        )
                        latest_model = model
                        turns += 1
                        t_in += in_tok
                        t_out += out_tok
                        t_cr += cr_tok
                        t_cost += cost
                        events.append(
                            TokenEvent(
                                timestamp=ts,
                                provider="agy",
                                model=model,
                                session_id=session_id,
                                input_tokens=in_tok,
                                output_tokens=out_tok,
                                cache_read_tokens=cr_tok,
                                cost_usd=cost,
                            )
                        )
                        tools = rec.get("tool_calls") or []
                        tool_names = []
                        if isinstance(tools, list):
                            for tc in tools[:3]:
                                if isinstance(tc, dict):
                                    nm = tc.get("name") or tc.get("tool") or ""
                                    if nm:
                                        tool_names.append(str(nm).split(":")[-1])
                        tool_str = f" → {', '.join(tool_names)}" if tool_names else ""
                        total_step = in_tok + out_tok + cr_tok
                        logs.append(
                            LogEvent(
                                timestamp=ts,
                                provider="agy",
                                level="TOKEN",
                                source="planner",
                                model=model,
                                tokens=total_step,
                                session_id=session_id,
                                message=(
                                    f"step#{rec.get('step_index', '?')} "
                                    f"in:{fmt_tokens(in_tok)} out:{fmt_tokens(out_tok)} "
                                    f"cache:{fmt_tokens(cr_tok)}{tool_str}"
                                ),
                            )
                        )
        except OSError:
            pass

        meta = {
            "session_id": session_id,
            "title": first_user_prompt or session_id[:12],
            "updated_at": latest_ts,
            "model": latest_model,
            "turns": turns,
            "input_tokens": t_in,
            "output_tokens": t_out,
            "cache_read_tokens": t_cr,
            "cost_usd": t_cost,
            "size_bytes": path.stat().st_size if path.exists() else 0,
            "preview": first_user_prompt,
        }
        return events, logs, meta

    def _append_log(self, ev: LogEvent) -> None:
        with self._lock:
            self._collector_logs.append(ev)
            if len(self._collector_logs) > 60:
                self._collector_logs = self._collector_logs[-60:]

    def collect_local(self) -> ProviderSnapshot:
        """Scan local AGY transcripts and combine with latest quota snapshot."""
        now = datetime.now(timezone.utc)
        binary = self._find_binary()
        brain_dirs = [d for d in self._brain_dirs() if d.exists()]
        primary_brain = brain_dirs[0] if brain_dirs else self._brain_dirs()[0]
        installed = binary is not None or bool(brain_dirs)

        with self._lock:
            quotas = list(self._quotas)
            conv_meta = dict(self._conv_meta)
            collector_logs = list(self._collector_logs)
            last_api_sync = self._last_api_sync
            api_latency_ms = self._api_latency_ms
            api_error = self._api_error

        all_events: list[TokenEvent] = []
        all_logs: list[LogEvent] = collector_logs
        sessions_by_id: dict[str, SessionInfo] = {}
        valid_paths: set[str] = set()

        for brain_dir in brain_dirs:
            project_lbl = (
                "antigravity-cli"
                if "antigravity-cli" in str(brain_dir)
                else "antigravity"
            )
            try:
                conv_dirs = list(brain_dir.iterdir())
            except OSError:
                continue
            for conv_dir in conv_dirs:
                if not conv_dir.is_dir():
                    continue
                tpath = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
                if not tpath.exists():
                    continue
                valid_paths.add(str(tpath))
                parsed = self._cache.get_or_parse(tpath, self._parse_transcript)
                if not parsed:
                    continue
                evs, lgs, meta = parsed
                all_events.extend(evs)
                all_logs.extend(lgs)
                cid = meta["session_id"]
                cm = conv_meta.get(cid, {})
                updated = meta["updated_at"] or cm.get("updated_at")
                is_active = cm.get("status") == "active" or (
                    updated is not None and (now - updated).total_seconds() < 300
                )
                prev_sess = sessions_by_id.get(cid)
                if prev_sess is not None and prev_sess.updated_at and (
                    updated is None or prev_sess.updated_at >= updated
                ):
                    continue
                sessions_by_id[cid] = SessionInfo(
                    provider="agy",
                    session_id=cid,
                    title=cm.get("title") or meta["title"],
                    status="active" if is_active else "idle",
                    model=meta["model"],
                    project=project_lbl,
                    updated_at=updated,
                    size_bytes=max(meta["size_bytes"], int(cm.get("size_bytes") or 0)),
                    turns=meta["turns"],
                    input_tokens=meta["input_tokens"],
                    output_tokens=meta["output_tokens"],
                    cache_read_tokens=meta["cache_read_tokens"],
                    cost_usd=meta["cost_usd"],
                    preview=meta["preview"],
                )
        self._cache.prune(valid_paths)

        # Include conversations known via CLI list that aren't in local brain scan
        for cid, cm in conv_meta.items():
            if cid not in sessions_by_id:
                sessions_by_id[cid] = SessionInfo(
                    provider="agy",
                    session_id=cid,
                    title=cm.get("title") or cid[:12],
                    status=cm.get("status") or "idle",
                    project="antigravity-cli",
                    updated_at=cm.get("updated_at"),
                    size_bytes=int(cm.get("size_bytes") or 0),
                )

        sessions = sorted(
            sessions_by_id.values(),
            key=lambda s: s.updated_at or datetime.min.replace(tzinfo=timezone.utc),
            reverse=True,
        )
        all_logs.sort(key=lambda x: x.timestamp, reverse=True)

        if not installed:
            status = "standby"
            detail = "agy CLI not found"
        elif quotas and not api_error:
            status = "live"
            detail = "Quota API + Transcripts"
        elif quotas and api_error:
            status = "stale"
            detail = f"Cached quota ({api_error[:45]})"
        elif all_events:
            status = "local-only"
            detail = api_error[:50] or "Waiting for agy usage"
        else:
            status = "standby"
            detail = api_error[:50] or "Waiting for first poll"

        snap = ProviderSnapshot(
            provider="agy",
            display_name="Antigravity (AGY)",
            status=status,
            status_detail=detail,
            plan="Google Antigravity",
            installed=installed,
            authenticated=bool(quotas) or installed,
            auth_detail="CLI authenticated" if quotas else "CLI local",
            data_dir=str(primary_brain),
            quotas=quotas,
            token_events=all_events,
            sessions=sessions,
            logs=all_logs[:250],
            active_sessions=sum(1 for s in sessions if s.status == "active"),
            last_local_sync=now,
            last_api_sync=last_api_sync,
            api_latency_ms=api_latency_ms,
            api_error=api_error,
            extra_meta={
                "binary": binary or "not found",
                "conversations": str(len(sessions)),
                "quota_groups": str(len({q.group for q in quotas})),
            },
        )
        aggregate_token_stats(snap, all_events)
        return snap
