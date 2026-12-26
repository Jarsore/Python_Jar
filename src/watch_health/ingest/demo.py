from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from watch_health.ingest.base import BaseConnector
from watch_health.models import (
    HealthBatch,
    MetricSample,
    MetricType,
    SleepSession,
    SleepStage,
    SleepStageType,
    WorkoutRecord,
)


class DemoDataConnector(BaseConnector):
    """生成贴近小米 Watch 6 真实分布的演示健康数据，用于验证入库、分析与看板。"""

    source_name = "demo_watch6"

    def __init__(
        self,
        days: int = 14,
        device_id: str = "xiaomi_watch_6_demo",
        seed: int = 42,
        tz: timezone = timezone(timedelta(hours=8)),
    ) -> None:
        self.days = days
        self.device_id = device_id
        self.seed = seed
        self.tz = tz

    def fetch(
        self,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> HealthBatch:
        rng = random.Random(self.seed)
        end_dt = (until or datetime.now(tz=self.tz)).astimezone(self.tz)
        anchor_day = end_dt.replace(hour=0, minute=0, second=0, microsecond=0)

        batch = HealthBatch()
        workout_types = [
            ("outdoor_running", 35 * 60, 5600.0, 410.0, 152.0, 174.0),
            ("indoor_cycling", 45 * 60, 16500.0, 380.0, 136.0, 158.0),
            ("strength_training", 40 * 60, None, 260.0, 118.0, 146.0),
            ("brisk_walking", 30 * 60, 3200.0, 185.0, 108.0, 124.0),
        ]

        for offset in range(self.days - 1, -1, -1):
            day_start = anchor_day - timedelta(days=offset)

            # 1. 夜间睡眠（前一日 23:00 左右入睡，当日 06:30~07:30 起床）
            bed_shift_min = rng.randint(-35, 55)
            sleep_start = day_start - timedelta(hours=1) + timedelta(minutes=bed_shift_min)
            deep_min = rng.randint(75, 125)
            rem_min = rng.randint(70, 115)
            light_min = rng.randint(200, 275)
            awake_min = rng.randint(8, 28)
            total_min = deep_min + rem_min + light_min
            sleep_end = sleep_start + timedelta(minutes=total_min + awake_min)
            sleep_score = max(62, min(96, int(70 + (total_min - 390) * 0.12 + deep_min * 0.08)))

            stages = self._build_sleep_stages(
                sleep_start, deep_min, light_min, rem_min, awake_min
            )
            if since is None or sleep_end >= since:
                batch.sleep_sessions.append(
                    SleepSession(
                        start_time=sleep_start,
                        end_time=sleep_end,
                        total_minutes=total_min,
                        deep_minutes=deep_min,
                        light_minutes=light_min,
                        rem_minutes=rem_min,
                        awake_minutes=awake_min,
                        sleep_score=sleep_score,
                        source=self.source_name,
                        device_id=self.device_id,
                        stages=stages,
                    )
                )

            # 2. 每日静息心率
            resting_hr = round(rng.uniform(54.0, 64.0), 1)
            rhr_time = day_start + timedelta(hours=7, minutes=30)
            if (since is None or rhr_time >= since) and rhr_time <= end_dt:
                batch.metrics.append(
                    MetricSample(
                        metric_type=MetricType.RESTING_HEART_RATE,
                        timestamp=rhr_time,
                        value=resting_hr,
                        source=self.source_name,
                        device_id=self.device_id,
                    )
                )

            # 3. 逐小时心率、血氧、压力与步数采样
            for hour in range(24):
                sample_dt = day_start + timedelta(hours=hour)
                if sample_dt > end_dt or (since is not None and sample_dt < since):
                    continue

                is_night = hour < 7 or hour >= 23
                base_hr = resting_hr + (rng.uniform(-4, 6) if is_night else rng.uniform(10, 34))
                spo2_val = round(
                    rng.uniform(94.0, 99.0) if is_night else rng.uniform(96.0, 99.5), 1
                )
                stress_val = round(
                    rng.uniform(18.0, 36.0) if is_night else rng.uniform(28.0, 78.0), 1
                )
                steps_val = 0 if is_night else rng.randint(120, 1450)

                batch.metrics.extend(
                    [
                        MetricSample(
                            metric_type=MetricType.HEART_RATE,
                            timestamp=sample_dt,
                            value=round(base_hr, 1),
                            source=self.source_name,
                            device_id=self.device_id,
                        ),
                        MetricSample(
                            metric_type=MetricType.SPO2,
                            timestamp=sample_dt,
                            value=spo2_val,
                            source=self.source_name,
                            device_id=self.device_id,
                        ),
                        MetricSample(
                            metric_type=MetricType.STRESS,
                            timestamp=sample_dt,
                            value=stress_val,
                            source=self.source_name,
                            device_id=self.device_id,
                        ),
                        MetricSample(
                            metric_type=MetricType.STEPS,
                            timestamp=sample_dt,
                            value=float(steps_val),
                            source=self.source_name,
                            device_id=self.device_id,
                        ),
                    ]
                )

            # 4. 每隔 1~2 天生成一条运动记录
            if offset % 2 == 0:
                w_type, dur_s, dist_m, kcal, avg_hr, max_hr = workout_types[
                    (offset // 2) % len(workout_types)
                ]
                w_start = day_start + timedelta(hours=18, minutes=rng.randint(15, 50))
                w_end = w_start + timedelta(seconds=dur_s)
                if w_end <= end_dt and (since is None or w_start >= since):
                    pace = (dur_s / (dist_m / 1000.0)) if dist_m and dist_m > 0 else None
                    batch.workouts.append(
                        WorkoutRecord(
                            start_time=w_start,
                            end_time=w_end,
                            workout_type=w_type,
                            duration_seconds=dur_s,
                            distance_meters=dist_m,
                            calories_kcal=round(kcal + rng.uniform(-25, 35), 1),
                            avg_heart_rate=round(avg_hr + rng.uniform(-5, 5), 1),
                            max_heart_rate=round(max_hr + rng.uniform(-4, 6), 1),
                            avg_pace_sec_per_km=round(pace, 1) if pace else None,
                            source=self.source_name,
                            device_id=self.device_id,
                            notes="演示运动数据",
                        )
                    )

        return batch

    @staticmethod
    def _build_sleep_stages(
        start: datetime,
        deep_min: int,
        light_min: int,
        rem_min: int,
        awake_min: int,
    ) -> tuple[SleepStage, ...]:
        segments = [
            (SleepStageType.LIGHT, light_min // 3),
            (SleepStageType.DEEP, deep_min // 2),
            (SleepStageType.LIGHT, light_min // 3),
            (SleepStageType.REM, rem_min // 2),
            (SleepStageType.AWAKE, awake_min),
            (SleepStageType.DEEP, deep_min - deep_min // 2),
            (SleepStageType.REM, rem_min - rem_min // 2),
            (SleepStageType.LIGHT, light_min - 2 * (light_min // 3)),
        ]
        cursor = start
        stages: list[SleepStage] = []
        for stage_type, minutes in segments:
            if minutes <= 0:
                continue
            nxt = cursor + timedelta(minutes=minutes)
            stages.append(SleepStage(start_time=cursor, end_time=nxt, stage=stage_type))
            cursor = nxt
        return tuple(stages)
