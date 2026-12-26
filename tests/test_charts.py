"""Unit tests for terminal chart renderers."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from aitop.models import TokenEvent

try:
    from aitop.charts import (
        bucket_token_events,
        quota_color,
        render_braille_line_chart,
        render_horizontal_bars,
        render_quota_bar,
        render_sparkline,
        render_stacked_bar_chart,
    )

    HAS_RICH = True
except ImportError:
    HAS_RICH = False


@unittest.skipUnless(HAS_RICH, "rich not installed")
class TestCharts(unittest.TestCase):
    def test_quota_color_and_disabled_bar(self) -> None:
        self.assertEqual(quota_color(20.0), "#22c55e")
        self.assertEqual(quota_color(60.0), "#facc15")
        self.assertEqual(quota_color(80.0), "#fb923c")
        self.assertEqual(quota_color(95.0), "#f43f5e")
        self.assertEqual(quota_color(10.0, disabled=True), "#f43f5e")

        bar = render_quota_bar(100.0, 0.0, width=10, disabled=True)
        self.assertEqual(bar.plain, "╳" * 10)

    def test_bucket_token_events_and_stacked_bar(self) -> None:
        now = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        events = [
            TokenEvent(timestamp=now - timedelta(minutes=10), provider="agy", model="gemini", session_id="s1", input_tokens=1000),
            TokenEvent(timestamp=now - timedelta(hours=2), provider="claude", model="sonnet", session_id="s2", input_tokens=2000),
            TokenEvent(timestamp=now - timedelta(hours=3), provider="codex", model="o3", session_id="s3", input_tokens=3000),
        ]
        labels, series = bucket_token_events(events, timeframe="24h", now=now)
        self.assertEqual(len(labels), 24)
        self.assertEqual(sum(series["agy"]), 1000.0)
        self.assertEqual(sum(series["claude"]), 2000.0)
        self.assertEqual(sum(series["codex"]), 3000.0)

        chart = render_stacked_bar_chart(labels, series, width=50, height=6)
        self.assertIn("│", chart.plain)
        self.assertIn("└", chart.plain)

    def test_braille_line_chart_timestamped_and_legend_wrapping(self) -> None:
        t0 = 1780000000
        series = [
            ("Gem5h", [(t0, 10.0), (t0 + 3600, 40.0)], "#38bdf8"),
            ("Gem7d", [(t0, 20.0), (t0 + 3600, 35.0)], "#0ea5e9"),
            ("3P5h", [(t0, 5.0), (t0 + 3600, 15.0)], "#c084fc"),
            ("Cld5h", [(t0, 30.0), (t0 + 3600, 60.0)], "#fb923c"),
            ("Cld7d", [(t0, 50.0), (t0 + 3600, 75.0)], "#f97316"),
            ("Cdx5h", [(t0, 15.0), (t0 + 3600, 25.0)], "#34d399"),
        ]
        txt = render_braille_line_chart(
            series,
            width=44,
            height=6,
            x_start_label="10:00",
            x_end_label="now",
            x_min=float(t0),
            x_max=float(t0 + 3600),
        ).plain
        # All 6 series labels appear (none dropped) and legend wraps within width
        for label in ("Gem5h:40%", "Cld7d:75%", "Cdx5h:25%"):
            self.assertIn(label, txt)
        legend_lines = txt.splitlines()[8:]
        self.assertGreaterEqual(len(legend_lines), 2)

    def test_sparkline_and_horizontal_bars(self) -> None:
        sp = render_sparkline([10, 50, 100], width=10, fixed_max=100.0)
        self.assertEqual(len(sp.plain), 10)
        hb = render_horizontal_bars([("sonnet-4-5", 1000.0, "1.00K", "#fb923c")], width=40)
        self.assertIn("sonnet-4-5", hb.plain)


if __name__ == "__main__":
    unittest.main()
