from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import datetime, timezone

from watch_health.ingest.base import BaseConnector
from watch_health.storage.repository import HealthRepository


@dataclass(frozen=True, slots=True)
class SyncResult:
    source: str
    status: str
    records_ingested: int
    cursor_at: datetime | None
    message: str


class SyncService:
    """编排单次增量同步与定期同步循环。"""

    def __init__(self, repository: HealthRepository) -> None:
        self.repository = repository

    def run_once(
        self,
        connector: BaseConnector,
        since: datetime | None = None,
        until: datetime | None = None,
        full_refresh: bool = False,
        person_id: int | None = None,
    ) -> SyncResult:
        person = self.repository.resolve_person(person_id)
        started_at = datetime.now(tz=timezone.utc)
        effective_since = None if full_refresh else (
            since or self.repository.get_last_cursor(connector.source_name, person_id=person.id)
        )

        try:
            batch = connector.fetch(since=effective_since, until=until)
            batch.person_id = person.id
            ingested = self.repository.upsert_batch(batch)
            cursor_at = batch.max_timestamp() or effective_since
            finished_at = datetime.now(tz=timezone.utc)
            msg = f"同步完成，写入/更新 {ingested} 条记录（{person.display_name}）"
            self.repository.record_sync_run(
                source=connector.source_name,
                started_at=started_at,
                finished_at=finished_at,
                status="success",
                records_ingested=ingested,
                cursor_at=cursor_at,
                message=msg,
                person_id=person.id,
            )
            return SyncResult(
                source=connector.source_name,
                status="success",
                records_ingested=ingested,
                cursor_at=cursor_at,
                message=msg,
            )
        except Exception as exc:
            finished_at = datetime.now(tz=timezone.utc)
            msg = str(exc)
            self.repository.record_sync_run(
                source=connector.source_name,
                started_at=started_at,
                finished_at=finished_at,
                status="failed",
                records_ingested=0,
                cursor_at=effective_since,
                message=msg,
                person_id=person.id,
            )
            return SyncResult(
                source=connector.source_name,
                status="failed",
                records_ingested=0,
                cursor_at=effective_since,
                message=msg,
            )

    def run_periodic(
        self,
        connector: BaseConnector,
        interval_minutes: int,
        max_runs: int | None = None,
        person_id: int | None = None,
    ) -> list[SyncResult]:
        """按固定间隔循环执行增量同步（可用 Ctrl+C 停止，或指定 max_runs）。"""
        if interval_minutes <= 0:
            raise ValueError("interval_minutes 必须大于 0")
        results: list[SyncResult] = []
        run_count = 0
        while max_runs is None or run_count < max_runs:
            results.append(self.run_once(connector, person_id=person_id))
            run_count += 1
            if max_runs is not None and run_count >= max_runs:
                break
            time.sleep(interval_minutes * 60)
        return results
