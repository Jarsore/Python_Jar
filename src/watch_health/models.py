from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum


def to_utc_ts(dt: datetime) -> int:
    """将 datetime 转换为整数 UTC Unix 时间戳（秒）。"""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.astimezone(timezone.utc).timestamp())


def from_utc_ts(ts: int, tz: timezone = timezone.utc) -> datetime:
    """将整数 UTC 时间戳还原为带时区的 datetime。"""
    return datetime.fromtimestamp(ts, tz=timezone.utc).astimezone(tz)


class MetricType(StrEnum):
    HEART_RATE = "heart_rate"
    RESTING_HEART_RATE = "resting_heart_rate"
    SPO2 = "spo2"
    STRESS = "stress"
    STEPS = "steps"
    CALORIES = "calories"
    VITALITY = "vitality"
    VALID_STAND = "valid_stand"
    WEIGHT = "weight"
    # 以下为预留指标（暂未在当前手表常规云端接口探测到数据，后续确认接口/字段后启用）
    # BLOOD_PRESSURE = "blood_pressure"        # 血压（需手动录入或米家血压计）
    # VASCULAR_HEALTH = "vascular_health"      # 血管健康 / 脉搏波传导速度
    # ECG = "ecg"                              # 心电图
    # HRV = "hrv"                              # 睡眠 HRV 心率变异性
    # ABNORMAL_HEART_BEAT = "abnormal_heart_beat"  # 异常心率事件
    # SLEEP_BREATHING = "sleep_breathing"      # 睡眠呼吸质量
    # TEMPERATURE = "temperature"              # 体温 / 皮肤温度


class SleepStageType(StrEnum):
    DEEP = "deep"
    LIGHT = "light"
    REM = "rem"
    AWAKE = "awake"


METRIC_UNITS: dict[MetricType, str] = {
    MetricType.HEART_RATE: "bpm",
    MetricType.RESTING_HEART_RATE: "bpm",
    MetricType.SPO2: "%",
    MetricType.STRESS: "score",
    MetricType.STEPS: "steps",
    MetricType.CALORIES: "kcal",
    MetricType.VITALITY: "score",
    MetricType.VALID_STAND: "hours",
    MetricType.WEIGHT: "kg",
}


@dataclass(frozen=True, slots=True)
class MetricSample:
    """单点时序健康采样（心率、血氧、压力、步数等）。"""

    metric_type: MetricType
    timestamp: datetime
    value: float
    unit: str = ""
    source: str = "xiaomi_watch_6"
    device_id: str = "xiaomi_watch_6"
    raw_json: str | None = None

    def __post_init__(self) -> None:
        if not self.unit:
            object.__setattr__(self, "unit", METRIC_UNITS.get(self.metric_type, ""))


@dataclass(frozen=True, slots=True)
class SleepStage:
    """睡眠分期片段。"""

    start_time: datetime
    end_time: datetime
    stage: SleepStageType


@dataclass(frozen=True, slots=True)
class SleepSession:
    """单次睡眠记录（含总时长、各阶段时长及可选分期明细）。"""

    start_time: datetime
    end_time: datetime
    total_minutes: int
    deep_minutes: int = 0
    light_minutes: int = 0
    rem_minutes: int = 0
    awake_minutes: int = 0
    sleep_score: int | None = None
    source: str = "xiaomi_watch_6"
    device_id: str = "xiaomi_watch_6"
    stages: tuple[SleepStage, ...] = ()


@dataclass(frozen=True, slots=True)
class WorkoutRecord:
    """单次运动记录。"""

    start_time: datetime
    end_time: datetime
    workout_type: str
    duration_seconds: int
    distance_meters: float | None = None
    calories_kcal: float | None = None
    avg_heart_rate: float | None = None
    max_heart_rate: float | None = None
    avg_pace_sec_per_km: float | None = None
    source: str = "xiaomi_watch_6"
    device_id: str = "xiaomi_watch_6"
    notes: str = ""


@dataclass(slots=True)
class HealthBatch:
    """一次导入或同步产出的健康数据批次。"""

    metrics: list[MetricSample] = field(default_factory=list)
    sleep_sessions: list[SleepSession] = field(default_factory=list)
    workouts: list[WorkoutRecord] = field(default_factory=list)

    @property
    def total_records(self) -> int:
        return len(self.metrics) + len(self.sleep_sessions) + len(self.workouts)

    def max_timestamp(self) -> datetime | None:
        candidates: list[datetime] = []
        if self.metrics:
            candidates.append(max(item.timestamp for item in self.metrics))
        if self.sleep_sessions:
            candidates.append(max(item.end_time for item in self.sleep_sessions))
        if self.workouts:
            candidates.append(max(item.end_time for item in self.workouts))
        return max(candidates) if candidates else None


@dataclass(frozen=True, slots=True)
class SyncRun:
    """同步任务执行日志。"""

    id: int
    source: str
    started_at: datetime
    finished_at: datetime | None
    status: str
    records_ingested: int
    cursor_at: datetime | None
    message: str = ""
