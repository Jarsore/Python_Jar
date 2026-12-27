from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from watch_health.models import (
    HealthBatch,
    MetricSample,
    MetricType,
    SleepSession,
    SleepStage,
    SleepStageType,
    SyncRun,
    WorkoutRecord,
    from_utc_ts,
    to_utc_ts,
)
from watch_health.storage.schema import SCHEMA_STATEMENTS


class HealthRepository:
    """本地 SQLite 健康数据仓储，所有写入均支持幂等去重（Upsert）。"""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        with self.connect() as conn:
            for stmt in SCHEMA_STATEMENTS:
                conn.execute(stmt)

    def upsert_batch(self, batch: HealthBatch) -> int:
        if batch.total_records == 0:
            return 0
        with self.connect() as conn:
            self._upsert_metrics(conn, batch.metrics)
            self._upsert_sleep_sessions(conn, batch.sleep_sessions)
            self._upsert_workouts(conn, batch.workouts)
        return batch.total_records

    def _upsert_metrics(self, conn: sqlite3.Connection, metrics: list[MetricSample]) -> None:
        if not metrics:
            return
        conn.executemany(
            """
            INSERT INTO metric_samples (
                metric_type, ts, value, unit, source, device_id, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(metric_type, ts, source, device_id) DO UPDATE SET
                value = excluded.value,
                unit = excluded.unit,
                raw_json = COALESCE(excluded.raw_json, metric_samples.raw_json)
            """,
            [
                (
                    item.metric_type.value,
                    to_utc_ts(item.timestamp),
                    float(item.value),
                    item.unit,
                    item.source,
                    item.device_id,
                    item.raw_json,
                )
                for item in metrics
            ],
        )

    def _upsert_sleep_sessions(
        self, conn: sqlite3.Connection, sessions: list[SleepSession]
    ) -> None:
        for session in sessions:
            start_ts = to_utc_ts(session.start_time)
            end_ts = to_utc_ts(session.end_time)
            conn.execute(
                """
                INSERT INTO sleep_sessions (
                    start_ts, end_ts, total_minutes, deep_minutes, light_minutes,
                    rem_minutes, awake_minutes, sleep_score, source, device_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(start_ts, end_ts, source, device_id) DO UPDATE SET
                    total_minutes = excluded.total_minutes,
                    deep_minutes = excluded.deep_minutes,
                    light_minutes = excluded.light_minutes,
                    rem_minutes = excluded.rem_minutes,
                    awake_minutes = excluded.awake_minutes,
                    sleep_score = excluded.sleep_score
                """,
                (
                    start_ts,
                    end_ts,
                    session.total_minutes,
                    session.deep_minutes,
                    session.light_minutes,
                    session.rem_minutes,
                    session.awake_minutes,
                    session.sleep_score,
                    session.source,
                    session.device_id,
                ),
            )
            row = conn.execute(
                """
                SELECT id FROM sleep_sessions
                WHERE start_ts = ? AND end_ts = ? AND source = ? AND device_id = ?
                """,
                (start_ts, end_ts, session.source, session.device_id),
            ).fetchone()
            if row and session.stages:
                session_id = int(row["id"])
                conn.executemany(
                    """
                    INSERT INTO sleep_stages (session_id, start_ts, end_ts, stage)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(session_id, start_ts, end_ts) DO UPDATE SET
                        stage = excluded.stage
                    """,
                    [
                        (
                            session_id,
                            to_utc_ts(stage.start_time),
                            to_utc_ts(stage.end_time),
                            stage.stage.value,
                        )
                        for stage in session.stages
                    ],
                )

    def _upsert_workouts(self, conn: sqlite3.Connection, workouts: list[WorkoutRecord]) -> None:
        if not workouts:
            return
        conn.executemany(
            """
            INSERT INTO workouts (
                start_ts, end_ts, workout_type, duration_seconds, distance_meters,
                calories_kcal, avg_heart_rate, max_heart_rate, avg_pace_sec_per_km,
                source, device_id, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(start_ts, workout_type, source, device_id) DO UPDATE SET
                end_ts = excluded.end_ts,
                duration_seconds = excluded.duration_seconds,
                distance_meters = excluded.distance_meters,
                calories_kcal = excluded.calories_kcal,
                avg_heart_rate = excluded.avg_heart_rate,
                max_heart_rate = excluded.max_heart_rate,
                avg_pace_sec_per_km = excluded.avg_pace_sec_per_km,
                notes = excluded.notes
            """,
            [
                (
                    to_utc_ts(item.start_time),
                    to_utc_ts(item.end_time),
                    item.workout_type,
                    item.duration_seconds,
                    item.distance_meters,
                    item.calories_kcal,
                    item.avg_heart_rate,
                    item.max_heart_rate,
                    item.avg_pace_sec_per_km,
                    item.source,
                    item.device_id,
                    item.notes,
                )
                for item in workouts
            ],
        )

    def query_metrics(
        self,
        metric_type: MetricType | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        tz: timezone = timezone.utc,
        source: str | None = None,
        device_id: str | None = None,
    ) -> list[MetricSample]:
        clauses: list[str] = []
        params: list[object] = []
        if metric_type is not None:
            clauses.append("metric_type = ?")
            params.append(metric_type.value)
        if start is not None:
            clauses.append("ts >= ?")
            params.append(to_utc_ts(start))
        if end is not None:
            clauses.append("ts <= ?")
            params.append(to_utc_ts(end))
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        if device_id is not None:
            clauses.append("device_id = ?")
            params.append(device_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT metric_type, ts, value, unit, source, device_id, raw_json
            FROM metric_samples
            {where_sql}
            ORDER BY ts ASC
        """
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            MetricSample(
                metric_type=MetricType(row["metric_type"]),
                timestamp=from_utc_ts(int(row["ts"]), tz),
                value=float(row["value"]),
                unit=str(row["unit"]),
                source=str(row["source"]),
                device_id=str(row["device_id"]),
                raw_json=row["raw_json"],
            )
            for row in rows
        ]

    def query_sleep_sessions(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        tz: timezone = timezone.utc,
        include_stages: bool = False,
        source: str | None = None,
        device_id: str | None = None,
    ) -> list[SleepSession]:
        clauses: list[str] = []
        params: list[object] = []
        if start is not None:
            clauses.append("end_ts >= ?")
            params.append(to_utc_ts(start))
        if end is not None:
            clauses.append("end_ts <= ?")
            params.append(to_utc_ts(end))
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        if device_id is not None:
            clauses.append("device_id = ?")
            params.append(device_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT id, start_ts, end_ts, total_minutes, deep_minutes, light_minutes,
                   rem_minutes, awake_minutes, sleep_score, source, device_id
            FROM sleep_sessions
            {where_sql}
            ORDER BY end_ts ASC
        """
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            stages_by_session: dict[int, list[SleepStage]] = {}
            if include_stages and rows:
                ids = [int(r["id"]) for r in rows]
                placeholders = ",".join("?" for _ in ids)
                stage_rows = conn.execute(
                    f"""
                    SELECT session_id, start_ts, end_ts, stage
                    FROM sleep_stages
                    WHERE session_id IN ({placeholders})
                    ORDER BY start_ts ASC
                    """,
                    ids,
                ).fetchall()
                for srow in stage_rows:
                    stages_by_session.setdefault(int(srow["session_id"]), []).append(
                        SleepStage(
                            start_time=from_utc_ts(int(srow["start_ts"]), tz),
                            end_time=from_utc_ts(int(srow["end_ts"]), tz),
                            stage=SleepStageType(srow["stage"]),
                        )
                    )

        return [
            SleepSession(
                start_time=from_utc_ts(int(row["start_ts"]), tz),
                end_time=from_utc_ts(int(row["end_ts"]), tz),
                total_minutes=int(row["total_minutes"]),
                deep_minutes=int(row["deep_minutes"]),
                light_minutes=int(row["light_minutes"]),
                rem_minutes=int(row["rem_minutes"]),
                awake_minutes=int(row["awake_minutes"]),
                sleep_score=int(row["sleep_score"]) if row["sleep_score"] is not None else None,
                source=str(row["source"]),
                device_id=str(row["device_id"]),
                stages=tuple(stages_by_session.get(int(row["id"]), [])),
            )
            for row in rows
        ]

    def query_workouts(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        tz: timezone = timezone.utc,
        source: str | None = None,
        device_id: str | None = None,
    ) -> list[WorkoutRecord]:
        clauses: list[str] = []
        params: list[object] = []
        if start is not None:
            clauses.append("start_ts >= ?")
            params.append(to_utc_ts(start))
        if end is not None:
            clauses.append("start_ts <= ?")
            params.append(to_utc_ts(end))
        if source is not None:
            clauses.append("source = ?")
            params.append(source)
        if device_id is not None:
            clauses.append("device_id = ?")
            params.append(device_id)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT start_ts, end_ts, workout_type, duration_seconds, distance_meters,
                   calories_kcal, avg_heart_rate, max_heart_rate, avg_pace_sec_per_km,
                   source, device_id, notes
            FROM workouts
            {where_sql}
            ORDER BY start_ts DESC
        """
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [
            WorkoutRecord(
                start_time=from_utc_ts(int(row["start_ts"]), tz),
                end_time=from_utc_ts(int(row["end_ts"]), tz),
                workout_type=str(row["workout_type"]),
                duration_seconds=int(row["duration_seconds"]),
                distance_meters=row["distance_meters"],
                calories_kcal=row["calories_kcal"],
                avg_heart_rate=row["avg_heart_rate"],
                max_heart_rate=row["max_heart_rate"],
                avg_pace_sec_per_km=row["avg_pace_sec_per_km"],
                source=str(row["source"]),
                device_id=str(row["device_id"]),
                notes=str(row["notes"] or ""),
            )
            for row in rows
        ]

    def record_sync_run(
        self,
        source: str,
        started_at: datetime,
        finished_at: datetime | None,
        status: str,
        records_ingested: int,
        cursor_at: datetime | None,
        message: str = "",
    ) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO sync_runs (
                    source, started_ts, finished_ts, status,
                    records_ingested, cursor_ts, message
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source,
                    to_utc_ts(started_at),
                    to_utc_ts(finished_at) if finished_at else None,
                    status,
                    records_ingested,
                    to_utc_ts(cursor_at) if cursor_at else None,
                    message,
                ),
            )
            return int(cur.lastrowid)

    def get_last_cursor(self, source: str) -> datetime | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT cursor_ts FROM sync_runs
                WHERE source = ? AND status = 'success' AND cursor_ts IS NOT NULL
                ORDER BY started_ts DESC
                LIMIT 1
                """,
                (source,),
            ).fetchone()
        if not row or row["cursor_ts"] is None:
            return None
        return from_utc_ts(int(row["cursor_ts"]))

    def query_sync_runs(self, limit: int = 20, tz: timezone = timezone.utc) -> list[SyncRun]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, source, started_ts, finished_ts, status,
                       records_ingested, cursor_ts, message
                FROM sync_runs
                ORDER BY started_ts DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [
            SyncRun(
                id=int(row["id"]),
                source=str(row["source"]),
                started_at=from_utc_ts(int(row["started_ts"]), tz),
                finished_at=(
                    from_utc_ts(int(row["finished_ts"]), tz)
                    if row["finished_ts"] is not None
                    else None
                ),
                status=str(row["status"]),
                records_ingested=int(row["records_ingested"]),
                cursor_at=(
                    from_utc_ts(int(row["cursor_ts"]), tz)
                    if row["cursor_ts"] is not None
                    else None
                ),
                message=str(row["message"] or ""),
            )
            for row in rows
        ]

    def get_table_counts(self) -> dict[str, int]:
        tables = ("metric_samples", "sleep_sessions", "sleep_stages", "workouts", "sync_runs")
        counts: dict[str, int] = {}
        with self.connect() as conn:
            for table in tables:
                row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
                counts[table] = int(row["cnt"]) if row else 0
        return counts

    def list_sources(self) -> list[str]:
        """返回本地库中已存在的所有数据来源标识（如 mi_fitness_cloud、ble_hr_broadcast、apple_health_export）。"""
        sources: set[str] = set()
        with self.connect() as conn:
            for table in ("metric_samples", "sleep_sessions", "workouts"):
                rows = conn.execute(f"SELECT DISTINCT source FROM {table}").fetchall()
                sources.update(str(row["source"]) for row in rows if row["source"])
        return sorted(sources)

    def delete_by_source(self, source: str) -> int:
        """按数据来源清理记录（例如清除 demo_watch6 演示数据）。"""
        total_deleted = 0
        with self.connect() as conn:
            for table in ("metric_samples", "sleep_sessions", "workouts", "sync_runs"):
                cur = conn.execute(f"DELETE FROM {table} WHERE source = ?", (source,))
                total_deleted += int(cur.rowcount or 0)
        return total_deleted
