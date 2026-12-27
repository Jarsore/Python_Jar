from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import mean

from watch_health.models import MetricType
from watch_health.storage.repository import HealthRepository


@dataclass(frozen=True, slots=True)
class SleepSummary:
    nights: int
    avg_total_hours: float | None
    avg_deep_ratio: float | None
    avg_rem_ratio: float | None
    avg_score: float | None
    short_sleep_nights: int


@dataclass(frozen=True, slots=True)
class HeartRateSummary:
    sample_count: int
    avg_bpm: float | None
    min_bpm: float | None
    max_bpm: float | None
    avg_resting_bpm: float | None


@dataclass(frozen=True, slots=True)
class Spo2Summary:
    sample_count: int
    avg_percent: float | None
    min_percent: float | None
    low_spo2_count: int


@dataclass(frozen=True, slots=True)
class StressSummary:
    sample_count: int
    avg_score: float | None
    max_score: float | None
    high_stress_ratio: float | None


@dataclass(frozen=True, slots=True)
class WorkoutSummary:
    session_count: int
    total_duration_minutes: float
    total_distance_km: float
    total_calories_kcal: float
    by_type: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ActivityBodySummary:
    avg_daily_steps: float | None
    avg_daily_stand_hours: float | None
    latest_vitality: float | None
    latest_weight_kg: float | None
    latest_bmi: float | None


@dataclass(frozen=True, slots=True)
class HealthReport:
    start_time: datetime
    end_time: datetime
    days: int
    sleep: SleepSummary
    heart_rate: HeartRateSummary
    spo2: Spo2Summary
    stress: StressSummary
    workouts: WorkoutSummary
    activity_body: ActivityBodySummary
    alerts: tuple[str, ...]


class HealthAnalyzer:
    """基于本地 SQLite 数据计算睡眠、心率、血氧、压力、运动汇总与健康提醒。"""

    def __init__(
        self,
        repository: HealthRepository,
        tz: timezone = timezone(timedelta(hours=8)),
    ) -> None:
        self.repository = repository
        self.tz = tz

    def build_report(
        self,
        days: int = 7,
        end_time: datetime | None = None,
        source: str | None = None,
        device_id: str | None = None,
        person_id: int | None = None,
    ) -> HealthReport:
        end_dt = (end_time or datetime.now(tz=self.tz)).astimezone(self.tz)
        start_dt = end_dt - timedelta(days=days)

        sleep_sessions = self.repository.query_sleep_sessions(
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        hr_samples = self.repository.query_metrics(
            MetricType.HEART_RATE,
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        rhr_samples = self.repository.query_metrics(
            MetricType.RESTING_HEART_RATE,
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        spo2_samples = self.repository.query_metrics(
            MetricType.SPO2,
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        stress_samples = self.repository.query_metrics(
            MetricType.STRESS,
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        workouts = self.repository.query_workouts(
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        steps_samples = self.repository.query_metrics(
            MetricType.STEPS,
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        stand_samples = self.repository.query_metrics(
            MetricType.VALID_STAND,
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        vitality_samples = self.repository.query_metrics(
            MetricType.VITALITY,
            start=start_dt,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )
        weight_samples = self.repository.query_metrics(
            MetricType.WEIGHT,
            end=end_dt,
            tz=self.tz,
            source=source,
            device_id=device_id,
            person_id=person_id,
        )

        sleep_summary = self._summarize_sleep(sleep_sessions)
        hr_summary = self._summarize_hr(hr_samples, rhr_samples)
        spo2_summary = self._summarize_spo2(spo2_samples)
        stress_summary = self._summarize_stress(stress_samples)
        workout_summary = self._summarize_workouts(workouts)
        activity_body = self._summarize_activity_body(
            steps_samples, stand_samples, vitality_samples, weight_samples
        )
        alerts = self._detect_alerts(sleep_summary, hr_summary, spo2_summary, stress_summary)

        return HealthReport(
            start_time=start_dt,
            end_time=end_dt,
            days=days,
            sleep=sleep_summary,
            heart_rate=hr_summary,
            spo2=spo2_summary,
            stress=stress_summary,
            workouts=workout_summary,
            activity_body=activity_body,
            alerts=alerts,
        )

    @staticmethod
    def _summarize_sleep(sessions: list) -> SleepSummary:
        if not sessions:
            return SleepSummary(0, None, None, None, None, 0)
        avg_hours = round(mean(s.total_minutes for s in sessions) / 60.0, 2)
        deep_ratios = [s.deep_minutes / s.total_minutes for s in sessions if s.total_minutes > 0]
        rem_ratios = [s.rem_minutes / s.total_minutes for s in sessions if s.total_minutes > 0]
        scores = [s.sleep_score for s in sessions if s.sleep_score is not None]
        short_nights = sum(1 for s in sessions if s.total_minutes < 360)
        return SleepSummary(
            nights=len(sessions),
            avg_total_hours=avg_hours,
            avg_deep_ratio=round(mean(deep_ratios) * 100, 1) if deep_ratios else None,
            avg_rem_ratio=round(mean(rem_ratios) * 100, 1) if rem_ratios else None,
            avg_score=round(mean(scores), 1) if scores else None,
            short_sleep_nights=short_nights,
        )

    @staticmethod
    def _summarize_hr(hr_samples: list, rhr_samples: list) -> HeartRateSummary:
        hr_vals = [s.value for s in hr_samples]
        rhr_vals = [s.value for s in rhr_samples]
        return HeartRateSummary(
            sample_count=len(hr_vals),
            avg_bpm=round(mean(hr_vals), 1) if hr_vals else None,
            min_bpm=round(min(hr_vals), 1) if hr_vals else None,
            max_bpm=round(max(hr_vals), 1) if hr_vals else None,
            avg_resting_bpm=round(mean(rhr_vals), 1) if rhr_vals else None,
        )

    @staticmethod
    def _summarize_spo2(spo2_samples: list) -> Spo2Summary:
        vals = [s.value for s in spo2_samples]
        return Spo2Summary(
            sample_count=len(vals),
            avg_percent=round(mean(vals), 1) if vals else None,
            min_percent=round(min(vals), 1) if vals else None,
            low_spo2_count=sum(1 for v in vals if v < 95.0),
        )

    @staticmethod
    def _summarize_stress(stress_samples: list) -> StressSummary:
        vals = [s.value for s in stress_samples]
        high_cnt = sum(1 for v in vals if v >= 70.0)
        return StressSummary(
            sample_count=len(vals),
            avg_score=round(mean(vals), 1) if vals else None,
            max_score=round(max(vals), 1) if vals else None,
            high_stress_ratio=round((high_cnt / len(vals)) * 100, 1) if vals else None,
        )

    @staticmethod
    def _summarize_workouts(workouts: list) -> WorkoutSummary:
        by_type: dict[str, int] = defaultdict(int)
        for w in workouts:
            by_type[w.workout_type] += 1
        return WorkoutSummary(
            session_count=len(workouts),
            total_duration_minutes=round(sum(w.duration_seconds for w in workouts) / 60.0, 1),
            total_distance_km=round(
                sum((w.distance_meters or 0.0) for w in workouts) / 1000.0, 2
            ),
            total_calories_kcal=round(sum((w.calories_kcal or 0.0) for w in workouts), 1),
            by_type=dict(by_type),
        )

    @staticmethod
    def _summarize_activity_body(
        steps_samples: list,
        stand_samples: list,
        vitality_samples: list,
        weight_samples: list,
    ) -> ActivityBodySummary:
        daily_steps: dict[str, float] = defaultdict(float)
        for s in steps_samples:
            daily_steps[s.timestamp.strftime("%Y-%m-%d")] += s.value
        avg_steps = round(mean(daily_steps.values()), 0) if daily_steps else None

        daily_stand: dict[str, float] = defaultdict(float)
        for s in stand_samples:
            daily_stand[s.timestamp.strftime("%Y-%m-%d")] += s.value
        avg_stand = round(mean(daily_stand.values()), 1) if daily_stand else None

        latest_vitality = round(vitality_samples[-1].value, 1) if vitality_samples else None

        latest_weight: float | None = None
        latest_bmi: float | None = None
        if weight_samples:
            last_w = weight_samples[-1]
            latest_weight = round(last_w.value, 1)
            if last_w.raw_json:
                try:
                    raw = json.loads(last_w.raw_json)
                    if isinstance(raw, dict) and isinstance(raw.get("bmi"), (int, float)):
                        latest_bmi = round(float(raw["bmi"]), 1)
                except json.JSONDecodeError:
                    pass

        return ActivityBodySummary(
            avg_daily_steps=avg_steps,
            avg_daily_stand_hours=avg_stand,
            latest_vitality=latest_vitality,
            latest_weight_kg=latest_weight,
            latest_bmi=latest_bmi,
        )

    @staticmethod
    def _detect_alerts(
        sleep: SleepSummary,
        hr: HeartRateSummary,
        spo2: Spo2Summary,
        stress: StressSummary,
    ) -> tuple[str, ...]:
        alerts: list[str] = []
        if sleep.short_sleep_nights > 0:
            alerts.append(f"近周期有 {sleep.short_sleep_nights} 晚睡眠不足 6 小时，注意作息规律。")
        if spo2.low_spo2_count > 0:
            alerts.append(
                f"检测到 {spo2.low_spo2_count} 次血氧低于 95%（最低 {spo2.min_percent}%），建议关注夜间血氧趋势。"
            )
        if stress.high_stress_ratio is not None and stress.high_stress_ratio >= 20.0:
            alerts.append(f"高压力（>=70）占比达到 {stress.high_stress_ratio}%，建议增加休息或放松训练。")
        if hr.avg_resting_bpm is not None and hr.avg_resting_bpm >= 75.0:
            alerts.append(f"平均静息心率偏高（{hr.avg_resting_bpm} bpm），建议留意恢复与疲劳状态。")
        return tuple(alerts)


def _fmt_opt(value: float | int | None) -> str:
    return "-" if value is None else str(value)


def format_report_text(report: HealthReport, person_name: str | None = None) -> str:
    """将 HealthReport 格式化为便于终端查看的文本摘要。"""
    title = f"最近 {report.days} 天：{report.start_time:%Y-%m-%d} ~ {report.end_time:%Y-%m-%d}"
    if person_name:
        title = f"{person_name} | {title}"
    lines = [
        f"=== 健康分析摘要（{title}）===",
        (
            f"[睡眠] 记录 {report.sleep.nights} 晚 | 日均 {_fmt_opt(report.sleep.avg_total_hours)} 小时 | "
            f"深睡占比 {_fmt_opt(report.sleep.avg_deep_ratio)}% | 平均评分 {_fmt_opt(report.sleep.avg_score)}"
        ),
        (
            f"[心率] 采样 {report.heart_rate.sample_count} 条 | 均值 {_fmt_opt(report.heart_rate.avg_bpm)} bpm | "
            f"静息均值 {_fmt_opt(report.heart_rate.avg_resting_bpm)} bpm | "
            f"范围 {_fmt_opt(report.heart_rate.min_bpm)}~{_fmt_opt(report.heart_rate.max_bpm)} bpm"
        ),
        (
            f"[血氧] 采样 {report.spo2.sample_count} 条 | 均值 {_fmt_opt(report.spo2.avg_percent)}% | "
            f"最低 {_fmt_opt(report.spo2.min_percent)}% | 低于95%次数 {report.spo2.low_spo2_count}"
        ),
        (
            f"[压力] 采样 {report.stress.sample_count} 条 | 均值 {_fmt_opt(report.stress.avg_score)} | "
            f"峰值 {_fmt_opt(report.stress.max_score)} | 高压力占比 {_fmt_opt(report.stress.high_stress_ratio)}%"
        ),
        (
            f"[运动] {report.workouts.session_count} 次 | 总时长 {report.workouts.total_duration_minutes} 分钟 | "
            f"总距离 {report.workouts.total_distance_km} km | 总消耗 {report.workouts.total_calories_kcal} kcal"
        ),
        (
            f"[活力与体征] 最新活力值 {_fmt_opt(report.activity_body.latest_vitality)} | "
            f"日均有效站立 {_fmt_opt(report.activity_body.avg_daily_stand_hours)} 小时 | "
            f"日均步数 {_fmt_opt(int(report.activity_body.avg_daily_steps) if report.activity_body.avg_daily_steps is not None else None)} | "
            f"最新体重 {_fmt_opt(report.activity_body.latest_weight_kg)} kg (BMI {_fmt_opt(report.activity_body.latest_bmi)})"
        ),
    ]
    if report.alerts:
        lines.append("[健康提醒]")
        lines.extend(f"  - {alert}" for alert in report.alerts)
    else:
        lines.append("[健康提醒] 当前周期未触发异常阈值提醒。")
    return "\n".join(lines)
