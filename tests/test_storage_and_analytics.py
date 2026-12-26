from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from watch_health.analytics.summary import HealthAnalyzer, format_report_text
from watch_health.ingest.demo import DemoDataConnector
from watch_health.ingest.sync_service import SyncService
from watch_health.storage.repository import HealthRepository


class TestStorageAndAnalytics(unittest.TestCase):
    def test_demo_sync_idempotent_and_report(self) -> None:
        tz = timezone(timedelta(hours=8))
        anchor = datetime(2026, 12, 26, 20, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "health.db"
            repo = HealthRepository(db_path)
            repo.init_db()

            service = SyncService(repo)
            connector = DemoDataConnector(days=7, seed=123, tz=tz)

            first = service.run_once(connector, until=anchor, full_refresh=True)
            self.assertEqual(first.status, "success")
            self.assertGreater(first.records_ingested, 0)
            counts_first = repo.get_table_counts()

            # 重复导入相同数据时应幂等去重，数据库行数不膨胀
            second = service.run_once(connector, until=anchor, full_refresh=True)
            self.assertEqual(second.status, "success")
            counts_second = repo.get_table_counts()
            self.assertEqual(counts_first["metric_samples"], counts_second["metric_samples"])
            self.assertEqual(counts_first["sleep_sessions"], counts_second["sleep_sessions"])
            self.assertEqual(counts_first["workouts"], counts_second["workouts"])
            self.assertEqual(counts_second["sync_runs"], 2)

            analyzer = HealthAnalyzer(repo, tz=tz)
            report = analyzer.build_report(days=7, end_time=anchor)
            self.assertEqual(report.sleep.nights, 7)
            self.assertIsNotNone(report.heart_rate.avg_bpm)
            self.assertIsNotNone(report.heart_rate.avg_resting_bpm)
            self.assertIsNotNone(report.spo2.avg_percent)
            self.assertIsNotNone(report.stress.avg_score)
            self.assertGreater(report.workouts.session_count, 0)

            text = format_report_text(report)
            self.assertIn("健康分析摘要", text)
            self.assertIn("[睡眠]", text)
            self.assertIn("[血氧]", text)


if __name__ == "__main__":
    unittest.main()
