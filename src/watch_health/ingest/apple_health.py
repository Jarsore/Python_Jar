from __future__ import annotations

from datetime import datetime
from pathlib import Path

from watch_health.ingest.base import BaseConnector
from watch_health.models import HealthBatch


class AppleHealthConnector(BaseConnector):
    """Apple Watch / Apple Health（HealthKit）数据采集器预留占位。

    未来接入 Apple Watch 时，只需实现以下任一通道并映射到统一的 HealthBatch，
    无需改动 SQLite 存储层、分析引擎与本地网页看板：

    1. 官方导出包通道（``source_name = "apple_health_export"``）：
       流式解析 iPhone「健康」App 导出的 ``export.xml`` / ``export.zip``，映射：
       - ``HKQuantityTypeIdentifierHeartRate`` -> ``MetricType.HEART_RATE``
       - ``HKQuantityTypeIdentifierRestingHeartRate`` -> ``MetricType.RESTING_HEART_RATE``
       - ``HKQuantityTypeIdentifierOxygenSaturation`` -> ``MetricType.SPO2``
       - ``HKQuantityTypeIdentifierStepCount`` -> ``MetricType.STEPS``
       - ``HKQuantityTypeIdentifierActiveEnergyBurned`` -> ``MetricType.CALORIES``
       - ``HKCategoryTypeIdentifierAppleStandHour`` -> ``MetricType.VALID_STAND``
       - ``HKQuantityTypeIdentifierBodyMass`` -> ``MetricType.WEIGHT``
       - ``HKCategoryTypeIdentifierSleepAnalysis`` -> ``SleepSession``（Core->light, Deep->deep, REM->rem）
       - ``<Workout>`` -> ``WorkoutRecord``（经 ``normalize_workout_type`` 归一）
       - 扩展指标：HRV(SDNN)、呼吸频率、睡眠腕温、VO2Max、锻炼分钟数

    2. 自动推送通道（``source_name = "apple_health_push"``）：
       接收 iPhone「Health Auto Export」或 iOS 快捷指令定时 POST 的增量 JSON。
    """

    source_name = "apple_health_export"

    def __init__(self, export_path: Path | str | None = None, device_id: str = "apple_watch") -> None:
        self.export_path = Path(export_path) if export_path is not None else None
        self.device_id = device_id

    def fetch(
        self,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> HealthBatch:
        raise NotImplementedError(
            "AppleHealthConnector 当前为多品牌扩展预留接口。"
            "待接入 Apple Watch 时，实现 export.xml 流式解析或 Health Auto Export JSON 映射即可。"
        )
