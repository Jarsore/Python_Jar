from __future__ import annotations

import base64
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from watch_health.config import AppConfig
from watch_health.ingest.demo import DemoDataConnector
from watch_health.ingest.mi_crypto import (
    MiSessionToken,
    build_encrypted_form,
    decrypt_rc4,
    encrypt_rc4,
    normalize_sign_uri,
    sign_nonce,
)
from watch_health.ingest.mi_fitness_cloud import (
    FITNESS_DATA_URI,
    SPORT_RECORDS_URI,
    MiFitnessCloudConnector,
)
from watch_health.ingest.sync_service import SyncService
from watch_health.models import MetricType, SleepStageType
from watch_health.storage.repository import HealthRepository


class _FakeMiCloudClient:
    """离线模拟小米运动健康云端分页响应，验证解析与落库链路。"""

    def __init__(self, base_ts: int) -> None:
        self.base_ts = base_ts
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def post_encrypted(self, uri: str, payload: dict[str, Any], retry_auth: bool = True) -> dict[str, Any]:
        self.calls.append((uri, dict(payload)))
        if uri == FITNESS_DATA_URI:
            key = payload.get("key")
            if key == "heart_rate":
                if not payload.get("next_key"):
                    return {
                        "code": 0,
                        "result": {
                            "data_list": [
                                {
                                    "sid": "watch6",
                                    "key": "heart_rate",
                                    "time": self.base_ts,
                                    "value": json.dumps({"bpm": 68}),
                                }
                            ],
                            "has_more": True,
                            "next_key": "page_2",
                        },
                    }
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "watch6",
                                "key": "heart_rate",
                                "time": self.base_ts + 60,
                                "value": json.dumps({"bpm": 74}),
                            }
                        ],
                        "has_more": False,
                    },
                }
            if key == "spo2":
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "watch6",
                                "key": "spo2",
                                "time": self.base_ts,
                                "value": json.dumps({"spo2": 98}),
                            }
                        ],
                        "has_more": False,
                    },
                }
            if key == "stress":
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "watch6",
                                "key": "stress",
                                "time": self.base_ts,
                                "value": json.dumps({"stress": 39}),
                            }
                        ],
                        "has_more": False,
                    },
                }
            if key == "single_spo2":
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "watch6",
                                "key": "single_spo2",
                                "time": self.base_ts + 120,
                                "value": json.dumps({"spo2": 99}),
                            }
                        ],
                        "has_more": False,
                    },
                }
            if key == "vitality":
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "watch6",
                                "key": "vitality",
                                "time": self.base_ts,
                                "value": json.dumps(
                                    {
                                        "latest_accumulated_vitality": 112,
                                        "daily_low_intensity_vitality": 10,
                                        "daily_medium_intensity_vitality": 15,
                                        "daily_high_intensity_vitality": 8,
                                    }
                                ),
                            }
                        ],
                        "has_more": False,
                    },
                }
            if key == "valid_stand":
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "watch6",
                                "key": "valid_stand",
                                "time": self.base_ts,
                                "value": json.dumps(
                                    {"start_time": self.base_ts, "end_time": self.base_ts + 3600}
                                ),
                            }
                        ],
                        "has_more": False,
                    },
                }
            if key == "weight":
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "scale",
                                "key": "weight",
                                "time": self.base_ts,
                                "value": json.dumps({"weight": 68.5, "bmi": 22.1}),
                            }
                        ],
                        "has_more": False,
                    },
                }
            if key == "sleep":
                sleep_val = {
                    "bedtime": self.base_ts - 7 * 3600,
                    "wake_up_time": self.base_ts,
                    "duration": 410,
                    "sleep_deep_duration": 105,
                    "sleep_light_duration": 215,
                    "sleep_rem_duration": 90,
                    "sleep_awake_duration": 10,
                    "sleep_score": 88,
                    "items": [
                        {
                            "start_time": self.base_ts - 7 * 3600,
                            "end_time": self.base_ts - 5 * 3600,
                            "state": 3,
                        },
                        {
                            "start_time": self.base_ts - 5 * 3600,
                            "end_time": self.base_ts,
                            "state": 2,
                        },
                    ],
                }
                return {
                    "code": 0,
                    "result": {
                        "data_list": [
                            {
                                "sid": "watch6",
                                "key": "sleep",
                                "time": self.base_ts,
                                "value": json.dumps(sleep_val),
                            }
                        ],
                        "has_more": False,
                    },
                }
            return {"code": 0, "result": {"data_list": [], "has_more": False}}

        if uri == SPORT_RECORDS_URI:
            sport_val = {
                "start_time": self.base_ts + 3600,
                "duration": 1800,
                "distance": 5000,
                "calories": 360,
                "avg_hrm": 150,
                "max_hrm": 175,
                "category": "outdoor_running",
            }
            return {
                "code": 0,
                "result": {
                    "sport_records": [
                        {
                            "sid": "watch6",
                            "time": self.base_ts + 3600,
                            "value": json.dumps(sport_val),
                        }
                    ],
                    "has_more": False,
                },
            }

        return {"code": 0, "result": {}}


class TestMiCloudProtocolAndSync(unittest.TestCase):
    def test_rc4_drop1024_roundtrip_and_signing(self) -> None:
        ssecurity = base64.b64encode(b"0123456789abcdef").decode("ascii")
        nonce = base64.b64encode(b"abcdefgh\x01\x02\x03\x04").decode("ascii")
        s_nonce = sign_nonce(ssecurity, nonce)

        original = '{"key":"heart_rate","note":"小米手表6"}'
        encrypted = encrypt_rc4(s_nonce, original)
        self.assertNotEqual(encrypted, original)
        self.assertEqual(decrypt_rc4(s_nonce, encrypted), original)

        self.assertEqual(
            normalize_sign_uri("/app/v1/data/get_fitness_data_by_time"),
            "/app/v1/data/get_fitness_data_by_time",
        )

        form, used_sn = build_encrypted_form(
            uri=FITNESS_DATA_URI,
            method="POST",
            ssecurity=ssecurity,
            payload={"key": "heart_rate", "start_time": 100, "end_time": 200},
            nonce=nonce,
        )
        self.assertEqual(used_sn, s_nonce)
        self.assertIn("data", form)
        self.assertIn("rc4_hash__", form)
        self.assertIn("signature", form)
        self.assertNotIn("ssecurity", form)
        self.assertEqual(form["_nonce"], nonce)
        decrypted_data = json.loads(decrypt_rc4(s_nonce, form["data"]))
        self.assertEqual(decrypted_data["key"], "heart_rate")

    def test_session_token_save_and_load(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / ".mi_token.json"
            token = MiSessionToken(
                user_id="123456",
                pass_token="fake_pass",
                region="cn",
                ssecurity="c2Vj",
                service_token="svc_tok",
            )
            token.save(path)
            loaded = MiSessionToken.load(path)
            self.assertIsNotNone(loaded)
            assert loaded is not None
            self.assertEqual(loaded.user_id, "123456")
            self.assertTrue(loaded.has_service_session())

    def test_cloud_connector_pagination_and_clear_demo(self) -> None:
        base_ts = int(datetime(2026, 12, 26, 8, 0, tzinfo=timezone.utc).timestamp())
        anchor = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "health.db"
            repo = HealthRepository(db_path)
            repo.init_db()
            sync = SyncService(repo)

            # 先写入演示数据，再写入云端数据，最后验证 clear_demo 只删除演示数据
            sync.run_once(DemoDataConnector(days=2), until=anchor, full_refresh=True)

            cfg = AppConfig(db_path=db_path, mi_token_path=Path(tmpdir) / ".mi_token.json")
            fake_client = _FakeMiCloudClient(base_ts)
            connector = MiFitnessCloudConnector(cfg, client=fake_client)  # type: ignore[arg-type]

            res = sync.run_once(connector, until=anchor, full_refresh=True)
            self.assertEqual(res.status, "success")
            # 2 HR + 2 SpO2 (1 auto + 1 single) + 1 Stress + 1 Vitality + 1 Stand + 1 Weight + 1 Sleep + 1 Workout
            self.assertEqual(res.records_ingested, 10)

            removed = repo.delete_by_source(DemoDataConnector.source_name)
            self.assertGreater(removed, 0)

            hr = repo.query_metrics(MetricType.HEART_RATE)
            self.assertEqual([int(s.value) for s in hr], [68, 74])
            spo2 = repo.query_metrics(MetricType.SPO2)
            self.assertEqual([int(s.value) for s in spo2], [98, 99])
            stress = repo.query_metrics(MetricType.STRESS)
            self.assertEqual(len(stress), 1)
            vitality = repo.query_metrics(MetricType.VITALITY)
            self.assertEqual([int(s.value) for s in vitality], [112])
            stands = repo.query_metrics(MetricType.VALID_STAND)
            self.assertEqual(len(stands), 1)
            weights = repo.query_metrics(MetricType.WEIGHT)
            self.assertEqual([s.value for s in weights], [68.5])

            sleeps = repo.query_sleep_sessions(include_stages=True)
            self.assertEqual(len(sleeps), 1)
            self.assertEqual(sleeps[0].sleep_score, 88)
            self.assertEqual(
                [st.stage for st in sleeps[0].stages],
                [SleepStageType.DEEP, SleepStageType.LIGHT],
            )

            workouts = repo.query_workouts()
            self.assertEqual(len(workouts), 1)
            self.assertEqual(workouts[0].workout_type, "outdoor_running")


if __name__ == "__main__":
    unittest.main()
