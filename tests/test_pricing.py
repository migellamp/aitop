"""Unit tests for token pricing estimates and formatting helpers."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from aitop.pricing import (
    estimate_cost_usd,
    fmt_age,
    fmt_bytes,
    fmt_cost,
    fmt_countdown,
    fmt_tokens,
    fmt_uptime,
    parse_iso_dt,
    short_model_name,
)


class TestPricingAndFormatting(unittest.TestCase):
    def test_estimate_cost_usd_claude_sonnet(self) -> None:
        # 1M input ($3) + 1M output ($15) + 1M cache_read ($0.3) + 1M cache_write ($3.75) = $22.05
        cost = estimate_cost_usd(
            "claude-sonnet-4-5",
            input_tokens=1_000_000,
            output_tokens=1_000_000,
            cache_read_tokens=1_000_000,
            cache_write_tokens=1_000_000,
        )
        self.assertAlmostEqual(cost, 22.05, places=4)

    def test_fmt_tokens(self) -> None:
        self.assertEqual(fmt_tokens(512), "512")
        self.assertEqual(fmt_tokens(1_250), "1.25K")
        self.assertEqual(fmt_tokens(45_200), "45.2K")
        self.assertEqual(fmt_tokens(1_240_000), "1.24M")
        self.assertEqual(fmt_tokens(2_500_000_000), "2.50B")

    def test_fmt_cost(self) -> None:
        self.assertEqual(fmt_cost(0.0), "$0.00")
        self.assertEqual(fmt_cost(0.0042), "$0.0042")
        self.assertEqual(fmt_cost(12.345), "$12.35")
        self.assertEqual(fmt_cost(1234.5), "$1,234.5")

    def test_fmt_bytes(self) -> None:
        self.assertEqual(fmt_bytes(500), "500 B")
        self.assertEqual(fmt_bytes(2048), "2.0 KB")
        self.assertEqual(fmt_bytes(3 * 1048576), "3.0 MB")

    def test_fmt_countdown_and_age(self) -> None:
        now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.assertEqual(fmt_countdown(None, now), "—")
        self.assertEqual(fmt_countdown(now - timedelta(seconds=5), now), "resetting")
        self.assertEqual(fmt_countdown(now + timedelta(hours=3, minutes=5), now), "3h 05m")
        self.assertEqual(fmt_countdown(now + timedelta(days=2, hours=4), now), "2d 4h")

        self.assertEqual(fmt_age(now - timedelta(seconds=45), now), "45s ago")
        self.assertEqual(fmt_age(now - timedelta(minutes=12), now), "12m ago")
        self.assertEqual(fmt_age(now - timedelta(hours=5), now), "5h ago")

    def test_fmt_uptime(self) -> None:
        self.assertEqual(fmt_uptime(45), "45s")
        self.assertEqual(fmt_uptime(125), "2m 05s")
        self.assertEqual(fmt_uptime(3660), "1h 01m")
        self.assertEqual(fmt_uptime(90000), "1d 1h")

    def test_parse_iso_dt_variants(self) -> None:
        self.assertIsNone(parse_iso_dt(None))
        self.assertIsNone(parse_iso_dt(""))
        self.assertIsNone(parse_iso_dt("not-a-date"))

        dt_iso = parse_iso_dt("2026-06-01T12:30:00Z")
        self.assertEqual(dt_iso, datetime(2026, 6, 1, 12, 30, 0, tzinfo=timezone.utc))

        dt_sec = parse_iso_dt(1780317000)
        self.assertEqual(dt_sec, datetime.fromtimestamp(1780317000, tz=timezone.utc))

        dt_ms = parse_iso_dt(1780317000000)
        self.assertEqual(dt_ms, datetime.fromtimestamp(1780317000, tz=timezone.utc))

    def test_short_model_name(self) -> None:
        self.assertEqual(short_model_name(""), "—")
        self.assertEqual(short_model_name("claude-sonnet-4-5"), "sonnet-4-5")
        self.assertEqual(short_model_name("gemini-2.5-pro"), "gem2.5-pro")
        self.assertTrue(short_model_name("a" * 40).endswith("…"))


if __name__ == "__main__":
    unittest.main()
