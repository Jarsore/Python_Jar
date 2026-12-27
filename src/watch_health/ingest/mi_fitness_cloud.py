from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from watch_health.config import AppConfig
from watch_health.ingest.base import BaseConnector
from watch_health.ingest.mi_crypto import (
    MiCloudAuthError,
    MiCloudError,
    MiHealthCloudClient,
    MiSessionToken,
)
from watch_health.models import (
    HealthBatch,
    MetricSample,
    MetricType,
    SleepSession,
    SleepStage,
    SleepStageType,
    WorkoutRecord,
)

FITNESS_DATA_URI = "/app/v1/data/get_fitness_data_by_time"
SPORT_RECORDS_URI = "/app/v1/data/get_sport_records_by_time"
SPORT_RECORDS_FALLBACK_URI = "/app/v1/data/get_sport_record"

# 默认从小米健康云端拉取的指标键（已实测小米 Watch 6 有数据）
DEFAULT_FITNESS_KEYS: tuple[str, ...] = (
    "heart_rate",
    "single_heart_rate",
    "resting_heart_rate",
    "spo2",
    "single_spo2",
    "stress",
    "single_stress",
    "steps",
    "calories",
    "sleep",
    "vitality",
    "valid_stand",
    "weight",
    # --- 预留扩展指标（当前账号常规接口近 30 天未探测到数据，确认具体接口或硬件记录后取消注释）---
    # "blood_pressure",       # 血压（需手动记录或绑定米家电子血压计）
    # "vascular_health",      # 血管健康 / 脉搏波传导速度（可能位于独立研究接口）
    # "arterial_elasticity",  # 动脉弹性
    # "ecg",                  # ECG 心电图（可能位于独立医疗接口）
    # "hrv",                  # 睡眠 HRV 心率变异性
    # "abnormal_heart_beat",  # 异常心率事件
    # "sleep_breathing",      # 睡眠呼吸质量
    # "temperature",          # 体温 / 皮肤温度
)

_OPTIONAL_FITNESS_KEYS: frozenset[str] = frozenset(
    {
        "resting_heart_rate",
        "single_heart_rate",
        "single_spo2",
        "single_stress",
        "vitality",
        "valid_stand",
        "weight",
    }
)

_CLOUD_METRIC_KEY_MAP: dict[str, MetricType] = {
    "heart_rate": MetricType.HEART_RATE,
    "single_heart_rate": MetricType.HEART_RATE,
    "resting_heart_rate": MetricType.RESTING_HEART_RATE,
    "spo2": MetricType.SPO2,
    "single_spo2": MetricType.SPO2,
    "stress": MetricType.STRESS,
    "single_stress": MetricType.STRESS,
    "steps": MetricType.STEPS,
    "calories": MetricType.CALORIES,
    "vitality": MetricType.VITALITY,
    "valid_stand": MetricType.VALID_STAND,
    "weight": MetricType.WEIGHT,
}

# 小米睡眠分期常见状态码映射（2=浅睡, 3=深睡, 4=REM, 5=清醒）
_SLEEP_STATE_MAP: dict[int, SleepStageType] = {
    2: SleepStageType.LIGHT,
    3: SleepStageType.DEEP,
    4: SleepStageType.REM,
    5: SleepStageType.AWAKE,
}


@dataclass(frozen=True, slots=True)
class CloudDoctorResult:
    ok: bool
    region: str
    host: str
    user_id_masked: str
    auth_ok: bool
    probe_samples: int
    message: str


def _parse_ts(raw: Any) -> datetime | None:
    if raw is None or raw == "":
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val > 10_000_000_000:
        val /= 1000.0
    if val <= 0:
        return None
    return datetime.fromtimestamp(val, tz=timezone.utc)


def _decode_item_value(raw: Any) -> Any:
    if isinstance(raw, (dict, list, int, float)):
        return raw
    if isinstance(raw, str):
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
    return None


def _extract_metric_number(parsed: Any, metric_type: MetricType) -> float | None:
    if metric_type == MetricType.VALID_STAND:
        return 1.0
    if isinstance(parsed, (int, float)):
        return float(parsed)
    if isinstance(parsed, dict):
        if metric_type == MetricType.VITALITY:
            acc = parsed.get("latest_accumulated_vitality")
            if isinstance(acc, (int, float)):
                return float(acc)
            daily_sum = sum(
                float(parsed.get(k) or 0)
                for k in (
                    "daily_low_intensity_vitality",
                    "daily_medium_intensity_vitality",
                    "daily_high_intensity_vitality",
                )
            )
            return daily_sum if daily_sum > 0 else None
        candidates = {
            MetricType.HEART_RATE: ("bpm", "heart_rate", "avg_hr", "value"),
            MetricType.RESTING_HEART_RATE: ("bpm", "avg_rhr", "rhr", "value"),
            MetricType.SPO2: ("spo2", "avg_spo2", "value"),
            MetricType.STRESS: ("stress", "avg_stress", "value"),
            MetricType.STEPS: ("steps", "step", "value"),
            MetricType.CALORIES: ("calories", "cal", "value"),
            MetricType.WEIGHT: ("weight", "value"),
        }.get(metric_type, ("value",))
        for key in candidates:
            val = parsed.get(key)
            if isinstance(val, (int, float)):
                return float(val)
    return None


def _opt_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _mask_user_id(uid: str) -> str:
    if len(uid) <= 4:
        return "***"
    return f"{uid[:2]}***{uid[-2:]}"


class MiFitnessCloudConnector(BaseConnector):
    """纯 Python 自研小米运动健康（hlth.io.mi.com）云端增量同步连接器。

    凭据解析顺序：
    1. 本地令牌缓存文件（config.mi_token_path，如 data/.mi_token.json，已忽略不入库）；
    2. 本地环境变量 / .env（MI_FITNESS_USER_ID 或 MI_FITNESS_ACCOUNT + MI_FITNESS_PASS_TOKEN）。
    """

    source_name = "mi_fitness_cloud"

    def __init__(
        self,
        config: AppConfig,
        default_lookback_days: int = 14,
        keys: tuple[str, ...] = DEFAULT_FITNESS_KEYS,
        client: MiHealthCloudClient | None = None,
    ) -> None:
        self.config = config
        self.default_lookback_days = default_lookback_days
        self.keys = keys
        self._injected_client = client

    def resolve_session(self) -> MiSessionToken | None:
        cached = MiSessionToken.load(self.config.mi_token_path)
        env_uid = self.config.mi_user_id or self.config.mi_account or ""
        env_pass = self.config.mi_pass_token or ""
        region = self.config.mi_region or "cn"

        if cached is not None:
            # 若 .env 中更新了 userId / passToken，优先采用 .env 的最新值
            user_id = env_uid or cached.user_id
            pass_token = env_pass or cached.pass_token
            same_creds = (user_id == cached.user_id) and (pass_token == cached.pass_token)
            return MiSessionToken(
                user_id=user_id,
                pass_token=pass_token,
                region=region or cached.region,
                c_user_id=cached.c_user_id if same_creds else "",
                ssecurity=cached.ssecurity if same_creds else "",
                service_token=cached.service_token if same_creds else "",
                updated_at=cached.updated_at if same_creds else "",
            )

        if env_uid and env_pass:
            return MiSessionToken(
                user_id=env_uid,
                pass_token=env_pass,
                region=region,
            )
        return None

    def validate_config(self) -> list[str]:
        issues: list[str] = []
        session = self.resolve_session()
        if session is None:
            issues.append(
                "未配置小米账号凭据（请运行 `watch-health mi-login`，"
                "或在本地 .env 中设置 MI_FITNESS_USER_ID 与 MI_FITNESS_PASS_TOKEN）"
            )
            return issues
        if not session.user_id:
            issues.append("缺少小米账号 userId")
        if not session.pass_token and not session.has_service_session():
            issues.append("缺少 passToken 且无有效本地 serviceToken 缓存")
        return issues

    def _build_client(self) -> MiHealthCloudClient:
        if self._injected_client is not None:
            return self._injected_client
        session = self.resolve_session()
        if session is None:
            raise MiCloudAuthError("；".join(self.validate_config()))
        return MiHealthCloudClient(session=session, token_path=self.config.mi_token_path)

    def doctor(self) -> CloudDoctorResult:
        """诊断小米云端凭据、RC4 签名与数据接口连通性。"""
        issues = self.validate_config()
        if issues:
            return CloudDoctorResult(
                ok=False,
                region=self.config.mi_region,
                host="",
                user_id_masked="-",
                auth_ok=False,
                probe_samples=0,
                message="；".join(issues),
            )

        client = self._build_client()
        try:
            session = client.authenticate()
            end_ts = int(datetime.now(tz=timezone.utc).timestamp())
            start_ts = end_ts - 86400
            resp = client.post_encrypted(
                FITNESS_DATA_URI,
                {"start_time": start_ts, "end_time": end_ts, "key": "heart_rate"},
            )
            data_list = (resp.get("result") or {}).get("data_list") or []
            return CloudDoctorResult(
                ok=True,
                region=session.region,
                host=client.host,
                user_id_masked=_mask_user_id(session.user_id),
                auth_ok=True,
                probe_samples=len(data_list),
                message=f"鉴权与 RC4 接口连通正常，近 24 小时探测到 {len(data_list)} 条心率记录。",
            )
        except MiCloudError as exc:
            return CloudDoctorResult(
                ok=False,
                region=client.session.region,
                host=client.host,
                user_id_masked=_mask_user_id(client.session.user_id),
                auth_ok=client.session.has_service_session(),
                probe_samples=0,
                message=str(exc),
            )

    def fetch(
        self,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> HealthBatch:
        client = self._build_client()
        end_dt = (until or datetime.now(tz=timezone.utc)).astimezone(timezone.utc)
        if since is not None:
            # 向前重叠 2 小时以覆盖跨午夜睡眠会话，写入时由 SQLite Upsert 自动去重
            start_dt = since.astimezone(timezone.utc) - timedelta(hours=2)
        else:
            start_dt = end_dt - timedelta(days=self.default_lookback_days)

        start_ts = int(start_dt.timestamp())
        end_ts = int(end_dt.timestamp())
        if start_ts >= end_ts:
            return HealthBatch()

        batch = HealthBatch()
        for key in self.keys:
            try:
                items = self._fetch_fitness_pages(client, key, start_ts, end_ts)
            except MiCloudAuthError:
                raise
            except MiCloudError:
                # 部分可选指标在不同固件/区域或未手动测量时可能不可用，跳过不中断主同步
                if key in _OPTIONAL_FITNESS_KEYS:
                    continue
                raise
            self._parse_fitness_items(key, items, batch)

        sport_items = self._fetch_sport_pages(client, start_ts, end_ts)
        self._parse_sport_items(sport_items, batch)
        return batch

    def _fetch_fitness_pages(
        self,
        client: MiHealthCloudClient,
        key: str,
        start_ts: int,
        end_ts: int,
        max_pages: int = 50,
    ) -> list[dict[str, Any]]:
        collected: list[dict[str, Any]] = []
        next_key: str | None = None
        for _ in range(max_pages):
            payload: dict[str, Any] = {
                "start_time": start_ts,
                "end_time": end_ts,
                "key": key,
            }
            if next_key:
                payload["next_key"] = next_key
            resp = client.post_encrypted(FITNESS_DATA_URI, payload)
            result = resp.get("result") or {}
            chunk = result.get("data_list") or []
            if isinstance(chunk, list):
                collected.extend(item for item in chunk if isinstance(item, dict))
            has_more = bool(result.get("has_more"))
            next_key = result.get("next_key")
            if not has_more or not next_key:
                break
        return collected

    def _fetch_sport_pages(
        self,
        client: MiHealthCloudClient,
        start_ts: int,
        end_ts: int,
        max_pages: int = 20,
    ) -> list[dict[str, Any]]:
        for uri in (SPORT_RECORDS_URI, SPORT_RECORDS_FALLBACK_URI):
            try:
                collected: list[dict[str, Any]] = []
                next_key: str | None = None
                for _ in range(max_pages):
                    payload: dict[str, Any] = {
                        "start_time": start_ts,
                        "end_time": end_ts,
                    }
                    if next_key:
                        payload["next_key"] = next_key
                    resp = client.post_encrypted(uri, payload)
                    result = resp.get("result") or {}
                    chunk = result.get("sport_records") or result.get("data_list") or []
                    if isinstance(chunk, list):
                        collected.extend(item for item in chunk if isinstance(item, dict))
                    has_more = bool(result.get("has_more"))
                    next_key = result.get("next_key")
                    if not has_more or not next_key:
                        break
                return collected
            except MiCloudAuthError:
                raise
            except MiCloudError:
                if uri == SPORT_RECORDS_FALLBACK_URI:
                    return []
        return []

    def _parse_fitness_items(
        self,
        requested_key: str,
        items: list[dict[str, Any]],
        batch: HealthBatch,
    ) -> None:
        for item in items:
            item_key = str(item.get("key") or requested_key).lower()
            ts = _parse_ts(item.get("time"))
            device_id = str(item.get("sid") or self.config.device_name)
            parsed = _decode_item_value(item.get("value"))
            if parsed is None:
                continue

            if item_key in ("sleep", "watch_night_sleep", "night_sleep") and isinstance(parsed, dict):
                session = self._parse_sleep_payload(parsed, ts, device_id)
                if session is not None:
                    batch.sleep_sessions.append(session)
                continue

            metric_type = _CLOUD_METRIC_KEY_MAP.get(item_key)
            if metric_type is None:
                continue

            if ts is None and isinstance(parsed, dict):
                ts = _parse_ts(
                    parsed.get("start_time")
                    or parsed.get("time")
                    or parsed.get("date_time")
                )
            elif metric_type == MetricType.VALID_STAND and isinstance(parsed, dict):
                ts = _parse_ts(parsed.get("start_time")) or ts
            if ts is None:
                continue

            num = _extract_metric_number(parsed, metric_type)
            if num is None:
                continue
            raw_obj: dict[str, Any] | None = None
            if isinstance(parsed, dict):
                raw_obj = dict(parsed)
                if item_key.startswith("single_"):
                    raw_obj.setdefault("measurement_mode", "single")
            raw_json = json.dumps(raw_obj, ensure_ascii=False) if raw_obj is not None else None
            batch.metrics.append(
                MetricSample(
                    metric_type=metric_type,
                    timestamp=ts,
                    value=num,
                    source=self.source_name,
                    device_id=device_id,
                    raw_json=raw_json,
                )
            )

    def _parse_sleep_payload(
        self,
        payload: dict[str, Any],
        fallback_ts: datetime | None,
        device_id: str,
    ) -> SleepSession | None:
        start_dt = _parse_ts(payload.get("bedtime") or payload.get("start_time"))
        end_dt = _parse_ts(payload.get("wake_up_time") or payload.get("end_time")) or fallback_ts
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
        score_raw = payload.get("sleep_score")

        stages: list[SleepStage] = []
        raw_items = payload.get("items") or payload.get("stages") or []
        if isinstance(raw_items, list):
            for seg in raw_items:
                if not isinstance(seg, dict):
                    continue
                s_start = _parse_ts(seg.get("start_time"))
                s_end = _parse_ts(seg.get("end_time"))
                state = seg.get("state")
                stage_type = _SLEEP_STATE_MAP.get(int(state)) if isinstance(state, (int, float)) else None
                if s_start and s_end and stage_type is not None:
                    stages.append(SleepStage(start_time=s_start, end_time=s_end, stage=stage_type))

        return SleepSession(
            start_time=start_dt,
            end_time=end_dt,
            total_minutes=total_min,
            deep_minutes=deep_min,
            light_minutes=light_min,
            rem_minutes=rem_min,
            awake_minutes=awake_min,
            sleep_score=int(score_raw) if isinstance(score_raw, (int, float)) else None,
            source=self.source_name,
            device_id=device_id,
            stages=tuple(stages),
        )

    def _parse_sport_items(
        self,
        items: list[dict[str, Any]],
        batch: HealthBatch,
    ) -> None:
        for item in items:
            raw_val = _decode_item_value(item.get("value"))
            data = raw_val if isinstance(raw_val, dict) else item

            start_dt = _parse_ts(data.get("start_time") or item.get("time"))
            if start_dt is None:
                continue
            duration_s = int(data.get("duration") or 0)
            end_dt = _parse_ts(data.get("end_time")) or datetime.fromtimestamp(
                start_dt.timestamp() + duration_s, tz=timezone.utc
            )
            if duration_s <= 0:
                duration_s = max(0, int((end_dt - start_dt).total_seconds()))

            workout_type = str(
                data.get("category")
                or data.get("sport_type")
                or item.get("key")
                or "unknown"
            )
            distance_m = _opt_float(data.get("distance"))
            calories = _opt_float(data.get("calories"))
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
                    device_id=str(item.get("sid") or self.config.device_name),
                )
            )
