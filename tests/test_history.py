"""Unit tests for HistoryStore SQLite persistence and connection handling."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from aitop.history import HistoryStore
from aitop.models import BreakdownItem, ProviderSnapshot, QuotaBucket


class TestHistoryStore(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self._tmp.name) / "history.db"
        self.store = HistoryStore(db_path=self.db_path)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_quota_cache_roundtrip_preserves_disabled_fields(self) -> None:
        synced_at = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        resets_at = datetime(2026, 6, 1, 17, 0, 0, tzinfo=timezone.utc)
        quotas = [
            QuotaBucket(
                provider="claude",
                bucket_id="claude-5h",
                group="Claude Plan",
                label="5h Session",
                window="5h",
                used_percent=100.0,
                remaining_percent=0.0,
                resets_at=resets_at,
                severity="critical",
                disabled=True,
                disabled_reason="Weekly limit hit",
            ),
            QuotaBucket(
                provider="claude",
                bucket_id="claude-weekly",
                group="Claude Plan",
                label="Weekly All",
                window="weekly",
                used_percent=100.0,
                remaining_percent=0.0,
                resets_at=resets_at,
            ),
        ]
        breakdown = [BreakdownItem(label="Claude Code", percent=82.0)]

        self.store.save_quota_cache(
            "claude",
            quotas,
            synced_at,
            breakdown=breakdown,
            extra={"extra_usage": "disabled", "spend_used": "$0.00"},
        )
        loaded = self.store.load_quota_cache("claude")
        self.assertIsNotNone(loaded)
        assert loaded is not None
        l_synced, l_quotas, l_bd, l_extra = loaded

        self.assertEqual(l_synced, synced_at)
        self.assertEqual(len(l_quotas), 2)
        self.assertTrue(l_quotas[0].disabled)
        self.assertEqual(l_quotas[0].disabled_reason, "Weekly limit hit")
        self.assertEqual(l_quotas[0].resets_at, resets_at)
        self.assertEqual(l_bd[0].label, "Claude Code")
        self.assertEqual(l_extra["spend_used"], "$0.00")

    def test_record_snapshots_and_query_series(self) -> None:
        snap = ProviderSnapshot(
            provider="codex",
            display_name="OpenAI Codex",
            status="live",
            quotas=[
                QuotaBucket(
                    provider="codex",
                    bucket_id="codex-5h",
                    group="Codex Rate Limit",
                    label="5h Limit",
                    window="5h",
                    used_percent=42.5,
                    remaining_percent=57.5,
                )
            ],
            tokens_today=1000,
            tokens_5h=500,
            total_cost_usd=0.25,
        )
        self.store.record_snapshots({"codex": snap}, min_interval_sec=60)
        # Second call within throttle interval should not insert a duplicate row
        self.store.record_snapshots({"codex": snap}, min_interval_sec=60)

        series = self.store.get_quota_series(hours=24, bucket_ids=["codex-5h"])
        self.assertIn("codex-5h", series)
        self.assertEqual(len(series["codex-5h"]), 1)
        self.assertAlmostEqual(series["codex-5h"][0][1], 42.5)

    def test_connections_are_closed_after_each_operation(self) -> None:
        created: list[mock.MagicMock] = []
        real_connect = sqlite3.connect

        def tracked_connect(*args, **kwargs):
            conn = real_connect(*args, **kwargs)
            wrapper = mock.MagicMock(wraps=conn)
            created.append(wrapper)
            return wrapper

        with mock.patch("aitop.history.sqlite3.connect", side_effect=tracked_connect):
            self.store.get_quota_series(hours=1)
            self.store.load_quota_cache("agy")

        self.assertEqual(len(created), 2)
        for conn in created:
            conn.close.assert_called_once()

    def test_db_file_permissions_restricted(self) -> None:
        if os.name == "posix":
            mode = self.db_path.stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)


if __name__ == "__main__":
    unittest.main()
