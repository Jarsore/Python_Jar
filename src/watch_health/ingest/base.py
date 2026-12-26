from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from watch_health.models import HealthBatch


class BaseConnector(ABC):
    """所有数据源采集器（云端同步、官方导出、手机备份、演示数据）的统一接口。"""

    source_name: str

    @abstractmethod
    def fetch(
        self,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> HealthBatch:
        """按时间区间拉取健康数据批次。"""
