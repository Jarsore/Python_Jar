from __future__ import annotations

import csv
import io
import json
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from watch_health.ingest.base import BaseConnector
from watch_health.models import (
    HealthBatch,
    MetricSample,
    MetricType,
    SleepSession,
    WorkoutRecord,
)

# 小米隐私中心导出常见指标键映射
_METRIC_KEY_MAP: dict[str, MetricType] = {
    "heart_rate": MetricType.HEART_RATE,
    "single_heart_rate": MetricType.HEART_RATE,
    "hr": MetricType.HEART_RATE,
    "resting_heart_rate": MetricType.RESTING_HEART_RATE,
    "rhr": MetricType.RESTING_HEART_RATE,
    "spo2": MetricType.SPO2,
    "single_spo2": MetricType.SPO2,
    "blood_oxygen": MetricType.SPO2,
    "stress": MetricType.STRESS,
    "single_stress": MetricType.STRESS,
    "steps": MetricType.STEPS,
    "calories": MetricType.CALORIES,
    "vitality": MetricType.VITALITY,
    "valid_stand": MetricType.VALID_STAND,
    "weight": MetricType.WEIGHT,
    # 预留扩展指标
    # "blood_pressure": ...,
    # "vascular_health": ...,
    # "ecg": ...,
    # "hrv": ...,
}

_SLEEP_KEYS: frozenset[str] = frozenset(
    {"sleep", "watch_night_sleep", "night_sleep", "sleep_segment"}
)


def _parse_timestamp(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        if val > 10_000_000_000:
            val /= 1000.0
        return datetime.fromtimestamp(val, tz=timezone.utc)
    text = str(raw).strip()
    if not text:
        return None
    try:
        val = float(text)
        if val > 10_000_000_000:
            val /= 1000.0
        return datetime.fromtimestamp(val, tz=timezone.utc)
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _parse_json_or_number(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return None
    if text[0] in "{[":
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return None
    try:
        return float(text)
    except ValueError:
        return None


def _extract_numeric_value(parsed: Any, metric_type: MetricType) -> float | None:
    if metric_type == MetricType.VALID_STAND:
        return 1.0
    if isinstance(parsed, (int, float)):
        return float(parsed)
    if isinstance(parsed, dict):
        preferred_keys = {
            MetricType.HEART_RATE: ("bpm", "heart_rate", "avg_hr", "value"),
            MetricType.RESTING_HEART_RATE: ("bpm", "avg_rhr", "rhr", "value"),
            MetricType.SPO2: ("spo2", "avg_spo2", "value"),
            MetricType.STRESS: ("stress", "avg_stress", "value"),
            MetricType.STEPS: ("steps", "step", "value"),
            MetricType.CALORIES: ("calories", "cal", "value"),
            MetricType.VITALITY: ("latest_accumulated_vitality", "vitality", "value"),
            MetricType.WEIGHT: ("weight", "value"),
        }.get(metric_type, ("value",))
        for key in preferred_keys:
            val = parsed.get(key)
            if isinstance(val, (int, float)):
                return float(val)
    return None


class XiaomiExportConnector(BaseConnector):
    """解析小米账号隐私中心导出的官方数据目录或 ZIP 压缩包。

    支持文件：
    - ``hlth_center_fitness_data.csv``（原始心率、血氧、压力、步数、睡眠等）
    - ``hlth_center_aggregated_fitness_data.csv``（聚合睡眠/活动摘要）
    - ``hlth_center_sport_record.csv``（单次运动记录）
    """

    source_name = "xiaomi_privacy_export"

    def __init__(self, path: Path | str, device_id: str = "xiaomi_watch_6") -> None:
        self.path = Path(path)
        self.device_id = device_id

    def fetch(
        self,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> HealthBatch:
        if not self.path.exists():
            raise FileNotFoundError(f"找不到小米导出路径: {self.path}")

        batch = HealthBatch()
        for filename, text_stream in self._iter_csv_files():
            lower_name = filename.lower()
            if "sport_record" in lower_name:
                self._parse_sport_records(text_stream, batch, since, until)
            elif "fitness_data" in lower_name:
                self._parse_fitness_data(text_stream, batch, since, until)
        return batch

    def _iter_csv_files(self) -> list[tuple[str, io.StringIO]]:
        streams: list[tuple[str, io.StringIO]] = []
        if self.path.is_file() and self.path.suffix.lower() == ".zip":
            with zipfile.ZipFile(self.path, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir() or not info.filename.lower().endswith(".csv"):
                        continue
                    data = zf.read(info).decode("utf-8-sig", errors="replace")
                    streams.append((Path(info.filename).name, io.StringIO(data)))
        elif self.path.is_file() and self.path.suffix.lower() == ".csv":
            data = self.path.read_text(encoding="utf-8-sig", errors="replace")
            streams.append((self.path.name, io.StringIO(data)))
        elif self.path.is_dir():
            for csv_file in sorted(self.path.rglob("*.csv")):
                data = csv_file.read_text(encoding="utf-8-sig", errors="replace")
                streams.append((csv_file.name, io.StringIO(data)))
        return streams

    def _parse_fitness_data(
        self,
        stream: io.StringIO,
        batch: HealthBatch,
        since: datetime | None,
        until: datetime | None,
    ) -> None:
        reader = csv.DictReader(stream)
        for raw_row in reader:
            row = {k.strip().lower(): (v or "").strip() for k, v in raw_row.items() if k}
            key = row.get("key", "").lower()
            ts = _parse_timestamp(row.get("time"))
            raw_value = row.get("value", "")
            device_id = row.get("sid") or self.device_id
            if not key or not raw_value:
                continue

            parsed = _parse_json_or_number(raw_value)
            if parsed is None:
                continue

            if key in _SLEEP_KEYS and isinstance(parsed, dict):
                session = self._build_sleep_session(parsed, ts, device_id)
                if session and self._in_range(session.end_time, since, until):
                    batch.sleep_sessions.append(session)
                continue

            metric_type = _METRIC_KEY_MAP.get(key)
            if metric_type is None or ts is None:
                continue
            if not self._in_range(ts, since, until):
                continue

            num = _extract_numeric_value(parsed, metric_type)
            if num is None:
                continue
            batch.metrics.append(
                MetricSample(
                    metric_type=metric_type,
                    timestamp=ts,
                    value=num,
                    source=self.source_name,
                    device_id=device_id,
                    raw_json=raw_value if raw_value.startswith("{") else None,
                )
            )

    def _parse_sport_records(
        self,
        stream: io.StringIO,
        batch: HealthBatch,
        since: datetime | None,
        until: datetime | None,
    ) -> None:
        reader = csv.DictReader(stream)
        for raw_row in reader:
            row = {k.strip().lower(): (v or "").strip() for k, v in raw_row.items() if k}
            raw_value = row.get("value", "")
            parsed = _parse_json_or_number(raw_value)
            data = parsed if isinstance(parsed, dict) else {}

            start_dt = _parse_timestamp(
                data.get("start_time") or row.get("time") or row.get("start_time")
            )
            if start_dt is None or not self._in_range(start_dt, since, until):
                continue

            duration_s = int(data.get("duration") or row.get("duration") or 0)
            end_dt = _parse_timestamp(data.get("end_time")) or (
                datetime.fromtimestamp(start_dt.timestamp() + duration_s, tz=timezone.utc)
            )
            if duration_s <= 0:
                duration_s = max(0, int((end_dt - start_dt).total_seconds()))

            workout_type = str(
                data.get("category")
                or data.get("sport_type")
                or row.get("key")
                or row.get("category")
                or "unknown"
            )
            distance_m = _opt_float(data.get("distance") or row.get("distance"))
            calories = _opt_float(data.get("calories") or row.get("calories"))
            avg_hr = _opt_float(data.get("avg_hrm") or data.get("avg_heart_rate"))
            max_hr = _opt_float(data.get("max_hrm") or data.get("max_heart_rate"))
            pace = (
                round(duration_s / (distance_m / 1000.0), 1)
                if distance_m and distance_m > 0 and duration_s > 0
                else None
            )

            batch.workouts.append(
                WorkoutRecord(
                    start_time=start_dt,
                    end_time=end_dt,
                    workout_type=workout_type,
                    duration_seconds=duration_s,
                    distance_meters=distance_m,
                    calories_kcal=calories,
                    avg_heart_rate=avg_hr,
                    max_heart_rate=max_hr,
                    avg_pace_sec_per_km=pace,
                    source=self.source_name,
                    device_id=row.get("sid") or self.device_id,
                )
            )

    def _build_sleep_session(
        self,
        payload: dict[str, Any],
        fallback_ts: datetime | None,
        device_id: str,
    ) -> SleepSession | None:
        start_dt = _parse_timestamp(payload.get("bedtime") or payload.get("start_time"))
        end_dt = _parse_timestamp(payload.get("wake_up_time") or payload.get("end_time")) or fallback_ts
        if start_dt is None or end_dt is None:
            return None

        deep_min = int(payload.get("sleep_deep_duration") or payload.get("deep_minutes") or 0)
        light_min = int(payload.get("sleep_light_duration") or payload.get("light_minutes") or 0)
        rem_min = int(payload.get("sleep_rem_duration") or payload.get("rem_minutes") or 0)
        awake_min = int(payload.get("sleep_awake_duration") or payload.get("awake_minutes") or 0)
        total_min = int(
            payload.get("duration")
            or payload.get("total_duration")
            or (deep_min + light_min + rem_min)
            or max(0, int((end_dt - start_dt).total_seconds() // 60))
        )
        score = payload.get("sleep_score")
        return SleepSession(
            start_time=start_dt,
            end_time=end_dt,
            total_minutes=total_min,
            deep_minutes=deep_min,
            light_minutes=light_min,
            rem_minutes=rem_min,
            awake_minutes=awake_min,
            sleep_score=int(score) if isinstance(score, (int, float)) else None,
            source=self.source_name,
            device_id=device_id,
        )

    @staticmethod
    def _in_range(dt: datetime, since: datetime | None, until: datetime | None) -> bool:
        if since is not None and dt < since:
            return False
        if until is not None and dt > until:
            return False
        return True


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None
