"""Unit tests for AGY, Claude, Codex, and System collectors."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from aitop.collectors.agy import AgyCollector, _extract_json_from_output
from aitop.collectors.claude import ClaudeCollector
from aitop.collectors.codex import CodexCollector
from aitop.history import HistoryStore
from aitop.models import QuotaBucket

try:
    from aitop.collectors.system import match_ai_process
except ImportError:  # psutil may be absent in minimal stdlib-only envs
    match_ai_process = None  # type: ignore[assignment]


class TestAgyCollector(unittest.TestCase):
    def test_extract_json_with_leading_logs(self) -> None:
        raw = 'INFO starting\n{"status": "SUCCESS", "command": {}}\n'
        parsed = _extract_json_from_output(raw)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertEqual(parsed["status"], "SUCCESS")

    def test_parse_usage_json_locks_5h_when_weekly_exhausted(self) -> None:
        collector = AgyCollector()
        payload = {
            "status": "SUCCESS",
            "command": {
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {"id": "gemini-5h", "window": "5h", "remaining_fraction": 0.8},
                                {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.0},
                            ],
                        }
                    ]
                }
            },
        }
        buckets, _ = collector._parse_usage_json(payload)
        self.assertEqual(len(buckets), 2)
        b5h = next(b for b in buckets if b.window == "5h")
        self.assertTrue(b5h.disabled)
        self.assertEqual(b5h.used_percent, 100.0)
        self.assertEqual(b5h.remaining_percent, 0.0)
        self.assertEqual(b5h.disabled_reason, "Weekly limit hit")

    def test_scans_both_cli_and_desktop_brain_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            tpath = (
                home
                / ".gemini"
                / "antigravity"
                / "brain"
                / "conv-123"
                / ".system_generated"
                / "logs"
                / "transcript.jsonl"
            )
            tpath.parent.mkdir(parents=True)
            tpath.write_text(
                json.dumps(
                    {
                        "type": "PLANNER_RESPONSE",
                        "created_at": "2026-06-01T12:00:00Z",
                        "model": "gemini-2.5-pro",
                        "input_tokens": 100,
                        "output_tokens": 50,
                        "cache_read_tokens": 20,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            with (
                mock.patch("aitop.collectors.agy.safe_home", return_value=home),
                mock.patch("aitop.collectors.agy.shutil.which", return_value=None),
            ):
                collector = AgyCollector()
                snap = collector.collect_local()
                self.assertTrue(snap.installed)
                self.assertEqual(len(snap.sessions), 1)
                self.assertEqual(snap.total_tokens, 170)


class TestClaudeCollector(unittest.TestCase):
    def test_parse_usage_response_locks_5h_on_weekly_exhaustion(self) -> None:
        collector = ClaudeCollector()
        payload = {
            "five_hour": {"utilization": 12.0, "resets_at": "2026-06-01T15:00:00Z"},
            "seven_day": {"utilization": 100.0, "resets_at": "2026-06-05T00:00:00Z"},
            "seven_day_breakdown": {"rows": [{"display_name": "Claude Code", "percent": 90.0}]},
            "extra_usage": {"is_enabled": False},
            "spend": {"used": {"amount_minor": 1250, "exponent": 2}},
        }
        buckets, breakdown, extra = collector._parse_usage_response(payload)
        b5h = next(b for b in buckets if b.bucket_id == "claude-5h")
        self.assertTrue(b5h.disabled)
        self.assertEqual(b5h.disabled_reason, "Weekly limit hit")
        self.assertEqual(breakdown[0].label, "Claude Code")
        self.assertEqual(extra["spend_used"], "$12.50")

    def test_parse_project_jsonl_deduplicates_and_uses_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "-Users-dev-my-cool-app" / "sess-abc.jsonl"
            p.parent.mkdir(parents=True)
            lines = [
                {
                    "type": "user",
                    "cwd": "/Users/dev/my-cool-app",
                    "timestamp": "2026-06-01T12:00:00Z",
                    "message": {"content": "Fix my bug"},
                },
                {
                    "type": "assistant",
                    "requestId": "req-1",
                    "timestamp": "2026-06-01T12:00:05Z",
                    "message": {
                        "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 100, "output_tokens": 20},
                    },
                },
                {
                    "type": "assistant",
                    "requestId": "req-1",
                    "timestamp": "2026-06-01T12:00:06Z",
                    "message": {
                        "model": "claude-sonnet-4-5",
                        "usage": {"input_tokens": 100, "output_tokens": 80},
                    },
                },
            ]
            p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

            collector = ClaudeCollector()
            events, _, sess = collector._parse_project_jsonl(p)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].output_tokens, 80)
            self.assertEqual(sess.project, "/Users/dev/my-cool-app")

    def test_429_rate_limit_backoff_honors_retry_after(self) -> None:
        collector = ClaudeCollector()
        with (
            mock.patch.object(collector, "_read_oauth_meta", return_value={"accessToken": "tok"}),
            mock.patch(
                "aitop.collectors.claude.http_get_json",
                return_value=(None, 429, 50.0, "HTTP 429", {"retry-after": "240"}),
            ) as m_http,
        ):
            collector.refresh_remote(force=True)
            self.assertIn("240s", collector._api_error)
            # Immediate non-forced call should be skipped due to backoff
            collector.refresh_remote(force=False)
            self.assertEqual(m_http.call_count, 1)

    def test_macos_keychain_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            fake_proc = mock.MagicMock(
                returncode=0,
                stdout=json.dumps({"claudeAiOauth": {"accessToken": "kc-tok", "subscriptionType": "pro"}}),
            )
            with (
                mock.patch("aitop.collectors.claude.safe_home", return_value=home),
                mock.patch("aitop.collectors.claude.sys.platform", "darwin"),
                mock.patch("aitop.collectors.claude.subprocess.run", return_value=fake_proc) as m_run,
            ):
                collector = ClaudeCollector()
                meta1 = collector._read_oauth_meta()
                meta2 = collector._read_oauth_meta()
                self.assertEqual(meta1.get("accessToken"), "kc-tok")
                self.assertEqual(meta2.get("subscriptionType"), "pro")
                # Cached within TTL so subprocess is only called once
                self.assertEqual(m_run.call_count, 1)


class TestCodexCollector(unittest.TestCase):
    def test_parse_session_jsonl_does_not_double_count_cached_or_reasoning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "sess-1.jsonl"
            lines = [
                {"type": "session_meta", "payload": {"id": "s1", "cwd": "/tmp/proj"}},
                {"type": "turn_context", "payload": {"model": "o3"}},
                {
                    "type": "event_msg",
                    "timestamp": "2026-06-01T12:00:00Z",
                    "payload": {
                        "type": "token_count",
                        "info": {
                            "last_token_usage": {
                                "input_tokens": 1000,
                                "cached_input_tokens": 400,
                                "output_tokens": 500,
                                "reasoning_output_tokens": 300,
                            }
                        },
                    },
                },
            ]
            p.write_text("\n".join(json.dumps(x) for x in lines) + "\n", encoding="utf-8")

            collector = CodexCollector()
            events, _, sess, _ = collector._parse_session_jsonl(p)
            self.assertEqual(len(events), 1)
            ev = events[0]
            self.assertEqual(ev.input_tokens, 600)
            self.assertEqual(ev.cache_read_tokens, 400)
            self.assertEqual(ev.output_tokens, 200)
            self.assertEqual(ev.reasoning_tokens, 300)
            # Total must equal raw input (1000) + raw output (500) = 1500, NOT 1800
            self.assertEqual(ev.total_tokens, 1500)
            self.assertEqual(sess.output_tokens, 500)

    def test_startup_cache_freshness_guard_skips_immediate_poll(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(db_path=Path(tmp) / "history.db")
            recent = datetime.now(timezone.utc) - timedelta(seconds=30)
            store.save_quota_cache(
                "codex",
                [
                    QuotaBucket(
                        provider="codex",
                        bucket_id="codex-5h",
                        group="Codex Rate Limit",
                        label="5h Limit",
                        window="5h",
                        used_percent=25.0,
                        remaining_percent=75.0,
                    )
                ],
                recent,
            )
            collector = CodexCollector(store=store)
            with (
                mock.patch.object(collector, "_read_auth", return_value={"access_token": "tok"}),
                mock.patch("aitop.collectors.codex.http_get_json") as m_http,
            ):
                collector.refresh_remote(force=False)
                m_http.assert_not_called()


class TestSystemProcessMatcher(unittest.TestCase):
    @unittest.skipIf(match_ai_process is None, "psutil not installed")
    def test_match_ai_process_avoids_false_positives(self) -> None:
        assert match_ai_process is not None
        # Unrelated LSPs & personal tools must not match
        self.assertEqual(match_ai_process("language_server", "/usr/bin/typescript-language-server --stdio"), "")
        self.assertEqual(match_ai_process("pyright-langserver", "node pyright-langserver"), "")
        self.assertEqual(match_ai_process("pedagogy-app", "/usr/bin/pedagogy-app"), "")
        self.assertEqual(match_ai_process("tokenatlas", "/usr/local/bin/tokenatlas"), "")
        self.assertEqual(match_ai_process("herdr", "/usr/local/bin/herdr"), "")
        self.assertEqual(match_ai_process("python3", "python3 -m aitop"), "")

        # Real AI processes must match
        self.assertEqual(
            match_ai_process("language_server_macos", "/Applications/Antigravity/language_server_macos"),
            "agy",
        )
        self.assertEqual(match_ai_process("agy", "/usr/local/bin/agy chat"), "agy")
        self.assertEqual(match_ai_process("claude", "/usr/local/bin/claude"), "claude")
        self.assertEqual(match_ai_process("codex", "node /opt/bin/codex"), "codex")


if __name__ == "__main__":
    unittest.main()
