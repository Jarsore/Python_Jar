from __future__ import annotations

import csv
import io
import json
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from watch_health.config import AppConfig
from watch_health.ingest.mi_crypto import MiCloudAuthError
from watch_health.ingest.mi_fitness_cloud import MiFitnessCloudConnector
from watch_health.ingest.xiaomi_export import XiaomiExportConnector
from watch_health.models import MetricType


def _to_csv(headers: list[str], rows: list[list[object]]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    writer.writerows(rows)
    return buf.getvalue()


class TestXiaomiExportConnector(unittest.TestCase):
    def test_parse_zip_export_all_categories(self) -> None:
        base_ts = int(datetime(2026, 12, 25, 8, 0, tzinfo=timezone.utc).timestamp())
        sleep_payload = json.dumps(
            {
                "bedtime": base_ts - 8 * 3600,
                "wake_up_time": base_ts - 3600,
                "duration": 420,
                "sleep_deep_duration": 100,
                "sleep_light_duration": 230,
                "sleep_rem_duration": 90,
                "sleep_awake_duration": 10,
                "sleep_score": 86,
            }
        )
        sport_payload = json.dumps(
            {
                "start_time": base_ts + 3600,
                "duration": 1800,
                "distance": 5000,
                "calories": 350,
                "avg_hrm": 148,
                "max_hrm": 172,
                "category": "outdoor_running",
            }
        )

        fitness_csv = _to_csv(
            ["Uid", "Sid", "Key", "Time", "Value"],
            [
                [1001, "watch6", "heart_rate", base_ts, json.dumps({"bpm": 72})],
                [1001, "watch6", "spo2", base_ts, json.dumps({"spo2": 98})],
                [1001, "watch6", "stress", base_ts, json.dumps({"stress": 45})],
                [1001, "watch6", "steps", base_ts, 1200],
                [1001, "watch6", "sleep", base_ts, sleep_payload],
            ],
        )
        sport_csv = _to_csv(
            ["Uid", "Sid", "Key", "Time", "Value"],
            [[1001, "watch6", "outdoor_running", base_ts + 3600, sport_payload]],
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            zip_path = Path(tmpdir) / "xiaomi_export.zip"
            with zipfile.ZipFile(zip_path, "w") as zf:
                zf.writestr("hlth_center_fitness_data.csv", fitness_csv)
                zf.writestr("hlth_center_sport_record.csv", sport_csv)

            connector = XiaomiExportConnector(zip_path)
            batch = connector.fetch()

            metric_types = {m.metric_type for m in batch.metrics}
            self.assertEqual(
                metric_types,
                {MetricType.HEART_RATE, MetricType.SPO2, MetricType.STRESS, MetricType.STEPS},
            )
            self.assertEqual(len(batch.sleep_sessions), 1)
            self.assertEqual(batch.sleep_sessions[0].sleep_score, 86)
            self.assertEqual(len(batch.workouts), 1)
            self.assertEqual(batch.workouts[0].workout_type, "outdoor_running")
            self.assertAlmostEqual(batch.workouts[0].avg_pace_sec_per_km or 0.0, 360.0)

    def test_cloud_connector_reports_missing_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = AppConfig(
                db_path=Path(tmpdir) / "health.db",
                mi_account=None,
                mi_user_id=None,
                mi_pass_token=None,
                mi_token_path=Path(tmpdir) / "missing_token.json",
            )
            connector = MiFitnessCloudConnector(cfg)
            issues = connector.validate_config()
            self.assertEqual(len(issues), 1)
            with self.assertRaises(MiCloudAuthError):
                connector.fetch()


if __name__ == "__main__":
    unittest.main()
