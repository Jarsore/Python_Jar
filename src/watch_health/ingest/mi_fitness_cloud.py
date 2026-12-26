from __future__ import annotations

from datetime import datetime

from watch_health.config import AppConfig
from watch_health.ingest.base import BaseConnector
from watch_health.models import HealthBatch


class MiFitnessCloudConnector(BaseConnector):
    """小米运动健康（Mi Fitness）云端定期同步适配器（第二阶段接入点）。

    架构说明：
    - 手表（Xiaomi Watch 6）与 Xiaomi / Android Phone 的小米运动健康 App 自动同步至小米云端；
    - 本连接器负责按增量游标（since -> until）定期拉取睡眠、心率、血氧、压力、运动数据；
    - 凭据仅保存在本地 .env 与 MI_FITNESS_TOKEN_PATH（已加入 .gitignore）。
    """

    source_name = "mi_fitness_cloud"

    def __init__(self, config: AppConfig) -> None:
        self.config = config

    def validate_config(self) -> list[str]:
        issues: list[str] = []
        if not self.config.mi_account:
            issues.append("未配置 MI_FITNESS_ACCOUNT（请在本地 .env 中设置）")
        if not self.config.mi_token_path.exists():
            issues.append(f"未找到本地登录令牌文件: {self.config.mi_token_path}")
        return issues

    def fetch(
        self,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> HealthBatch:
        issues = self.validate_config()
        detail = "；".join(issues) if issues else "待接入小米运动健康云端认证与数据映射实现"
        raise NotImplementedError(
            "MiFitnessCloudConnector 同步通道尚未启用（"
            f"{detail}）。\n"
            "当前可先使用 `watch-health seed-demo` 或 `watch-health import-export <路径>` "
            "跑通完整存储、分析与本地看板，第二阶段再接入云端自动拉取。"
        )
