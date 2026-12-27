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
    # 以下为预留指标（暂未在当前手表常规云端接口探测到数据，后续确认接口或接入 Apple Watch 后启用）
    # BLOOD_PRESSURE = "blood_pressure"            # 血压（需手动录入或米家血压计）
    # VASCULAR_HEALTH = "vascular_health"          # 血管健康 / 脉搏波传导速度
    # ECG = "ecg"                                  # 心电图（Xiaomi Watch 6 / Apple Watch）
    # HRV = "hrv"                                  # 心率变异性（睡眠 HRV / Apple Watch SDNN）
    # ABNORMAL_HEART_BEAT = "abnormal_heart_beat"  # 异常心率事件
    # SLEEP_BREATHING = "sleep_breathing"          # 睡眠呼吸质量
    # RESPIRATORY_RATE = "respiratory_rate"        # 呼吸频率（Apple Watch 夜间自动监测）
    # TEMPERATURE = "temperature"                  # 体温 / 皮肤温度
    # WRIST_TEMPERATURE = "wrist_temperature"      # 睡眠腕温（Apple Watch）
    # VO2_MAX = "vo2_max"                          # 最大摄氧量（Apple Watch / 运动评估）
    # EXERCISE_MINUTES = "exercise_minutes"        # 锻炼分钟数（Apple Watch 绿环）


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

SOURCE_LABELS_ZH: dict[str, str] = {
    "mi_fitness_cloud": "小米运动健康云端",
    "ble_hr_broadcast": "蓝牙实时心率广播",
    "xiaomi_privacy_export": "小米隐私中心导出",
    "apple_health_export": "Apple 健康导出",
    "apple_health_push": "Apple 健康推送",
    "demo_watch6": "演示数据",
}

# 多品牌（小米 / Apple HealthKit）常见运动类型标准化映射
_WORKOUT_TYPE_ALIASES: dict[str, str] = {
    "outdoor_running": "outdoor_running",
    "running": "outdoor_running",
    "hkworkoutactivitytyperunning": "outdoor_running",
    "indoor_running": "indoor_running",
    "treadmill": "indoor_running",
    "outdoor_cycling": "outdoor_cycling",
    "cycling": "outdoor_cycling",
    "hkworkoutactivitytypecycling": "outdoor_cycling",
    "indoor_cycling": "indoor_cycling",
    "walking": "walking",
    "brisk_walking": "walking",
    "outdoor_walking": "walking",
    "hkworkoutactivitytypewalking": "walking",
    "strength_training": "strength_training",
    "free_training": "strength_training",
    "hkworkoutactivitytypetraditionalstrengthtraining": "strength_training",
    "hkworkoutactivitytypefunctionalstrengthtraining": "strength_training",
    "swimming": "swimming",
    "pool_swimming": "swimming",
    "open_water_swimming": "swimming",
    "hkworkoutactivitytypeswimming": "swimming",
    "hiking": "hiking",
    "mountaineering": "hiking",
    "hkworkoutactivitytypehiking": "hiking",
    "yoga": "yoga",
    "hkworkoutactivitytypeyoga": "yoga",
    "badminton": "badminton",
    "hkworkoutactivitytypebadminton": "badminton",
    "basketball": "basketball",
    "hkworkoutactivitytypebasketball": "basketball",
    "jump_rope": "jump_rope",
    "hkworkoutactivitytypejumprope": "jump_rope",
}

WORKOUT_LABELS_ZH: dict[str, str] = {
    "outdoor_running": "户外跑步",
    "indoor_running": "室内跑步",
    "outdoor_cycling": "户外骑行",
    "indoor_cycling": "室内骑行",
    "walking": "健走 / 步行",
    "strength_training": "力量 / 自由训练",
    "swimming": "游泳",
    "hiking": "徒步 / 登山",
    "yoga": "瑜伽",
    "badminton": "羽毛球",
    "basketball": "篮球",
    "jump_rope": "跳绳",
    "unknown": "其他运动",
}


def normalize_workout_type(raw_type: str) -> str:
    """将小米或 Apple HealthKit 运动类型名归一化为标准内部标识。"""
    key = (raw_type or "").strip().lower()
    if not key:
        return "unknown"
    return _WORKOUT_TYPE_ALIASES.get(key, key)


def format_workout_type_zh(raw_type: str) -> str:
    """将运动类型转换为易读中文标签，未知类型保留原始标识。"""
    canonical = normalize_workout_type(raw_type)
    return WORKOUT_LABELS_ZH.get(canonical, raw_type or "其他运动")


def format_source_label_zh(source: str) -> str:
    """将数据来源标识格式化为中文展示名。"""
    return SOURCE_LABELS_ZH.get(source, source)


RELATION_LABELS_ZH: dict[str, str] = {
    "self": "本人",
    "spouse": "配偶",
    "child": "子女",
    "parent": "父母",
    "sibling": "兄弟姐妹",
    "other": "其他家人",
}

SEX_LABELS_ZH: dict[str, str] = {
    "": "未填写",
    "male": "男",
    "female": "女",
    "other": "其他",
}

MEDICAL_TYPE_LABELS_ZH: dict[str, str] = {
    "visit": "门诊 / 就诊",
    "illness": "疾病 / 病程",
    "checkup": "体检",
    "medication": "用药",
    "other": "其他",
}

MEDICAL_STATUS_LABELS_ZH: dict[str, str] = {
    "ongoing": "进行中",
    "follow_up": "随访观察",
    "recovered": "已康复",
}

DEFAULT_PERSON_NAME = "本人"
DEFAULT_PERSON_RELATION = "self"


def format_relation_zh(relation: str) -> str:
    return RELATION_LABELS_ZH.get(relation, relation or "其他家人")


def format_sex_zh(sex: str) -> str:
    return SEX_LABELS_ZH.get(sex, sex or "未填写")


def format_medical_type_zh(record_type: str) -> str:
    return MEDICAL_TYPE_LABELS_ZH.get(record_type, record_type or "其他")


def format_medical_status_zh(status: str) -> str:
    return MEDICAL_STATUS_LABELS_ZH.get(status, status or "进行中")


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
    person_id: int = 0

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
    person_id: int = 0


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
    person_id: int = 0


@dataclass(slots=True)
class HealthBatch:
    """一次导入或同步产出的健康数据批次。"""

    metrics: list[MetricSample] = field(default_factory=list)
    sleep_sessions: list[SleepSession] = field(default_factory=list)
    workouts: list[WorkoutRecord] = field(default_factory=list)
    person_id: int | None = None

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
    person_id: int = 0


@dataclass(frozen=True, slots=True)
class Person:
    """家庭成员档案，用于区分健康数据与病例归属。"""

    id: int
    name: str
    relation: str = DEFAULT_PERSON_RELATION
    sex: str = ""
    birth_year: int | None = None
    notes: str = ""
    is_default: bool = False
    created_at: datetime | None = None

    @property
    def display_name(self) -> str:
        relation = format_relation_zh(self.relation)
        if self.relation == "self" or self.name == relation:
            return self.name
        return f"{self.name}（{relation}）"


@dataclass(frozen=True, slots=True)
class MedicalRecord:
    """家庭成员的病例 / 就诊 / 用药记录。"""

    id: int
    person_id: int
    occurred_at: datetime
    record_type: str
    title: str
    hospital: str = ""
    department: str = ""
    doctor: str = ""
    chief_complaint: str = ""
    diagnosis: str = ""
    treatment: str = ""
    medications: str = ""
    status: str = "ongoing"
    notes: str = ""
    created_at: datetime | None = None
    updated_at: datetime | None = None
