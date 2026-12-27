from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from watch_health.analytics.summary import HealthAnalyzer
from watch_health.ingest.apple_health import AppleHealthConnector
from watch_health.models import (
    HealthBatch,
    MetricSample,
    MetricType,
    WorkoutRecord,
    format_source_label_zh,
    format_workout_type_zh,
    normalize_workout_type,
)
from watch_health.storage.repository import HealthRepository


class TestMultiDeviceCompat(unittest.TestCase):
    def test_workout_normalization_across_xiaomi_and_apple(self) -> None:
        self.assertEqual(normalize_workout_type("outdoor_running"), "outdoor_running")
        self.assertEqual(normalize_workout_type("HKWorkoutActivityTypeRunning"), "outdoor_running")
        self.assertEqual(format_workout_type_zh("HKWorkoutActivityTypeRunning"), "户外跑步")
        self.assertEqual(format_workout_type_zh("HKWorkoutActivityTypeSwimming"), "游泳")
        self.assertEqual(format_source_label_zh("mi_fitness_cloud"), "小米运动健康云端")
        self.assertEqual(format_source_label_zh("apple_health_export"), "Apple 健康导出")

    def test_repository_and_analyzer_filter_by_source(self) -> None:
        ts = datetime(2026, 12, 26, 8, 0, tzinfo=timezone.utc)
        end_dt = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)

        with tempfile.TemporaryDirectory() as tmpdir:
            repo = HealthRepository(Path(tmpdir) / "health.db")
            repo.init_db()

            repo.upsert_batch(
                HealthBatch(
                    metrics=[
                        MetricSample(
                            metric_type=MetricType.HEART_RATE,
                            timestamp=ts,
                            value=70.0,
                            source="mi_fitness_cloud",
                            device_id="xiaomi_watch_6",
                        ),
                        MetricSample(
                            metric_type=MetricType.HEART_RATE,
                            timestamp=ts,
                            value=82.0,
                            source="apple_health_export",
                            device_id="apple_watch",
                        ),
                    ],
                    workouts=[
                        WorkoutRecord(
                            start_time=ts,
                            end_time=end_dt,
                            workout_type="HKWorkoutActivityTypeRunning",
                            duration_seconds=1800,
                            source="apple_health_export",
                            device_id="apple_watch",
                        )
                    ],
                )
            )

            self.assertEqual(repo.list_sources(), ["apple_health_export", "mi_fitness_cloud"])

            analyzer = HealthAnalyzer(repo, tz=timezone.utc)
            mi_report = analyzer.build_report(days=7, end_time=end_dt, source="mi_fitness_cloud")
            apple_report = analyzer.build_report(
                days=7, end_time=end_dt, source="apple_health_export"
            )
            all_report = analyzer.build_report(days=7, end_time=end_dt)

            self.assertEqual(mi_report.heart_rate.avg_bpm, 70.0)
            self.assertEqual(mi_report.workouts.session_count, 0)
            self.assertEqual(apple_report.heart_rate.avg_bpm, 82.0)
            self.assertEqual(apple_report.workouts.session_count, 1)
            self.assertEqual(all_report.heart_rate.avg_bpm, 76.0)

    def test_apple_connector_placeholder(self) -> None:
        connector = AppleHealthConnector()
        self.assertEqual(connector.source_name, "apple_health_export")
        with self.assertRaises(NotImplementedError):
            connector.fetch()


if __name__ == "__main__":
    unittest.main()
