from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from watch_health.models import (
    DEFAULT_PERSON_NAME,
    DEFAULT_PERSON_RELATION,
    MEDICAL_STATUS_LABELS_ZH,
    MEDICAL_TYPE_LABELS_ZH,
    RELATION_LABELS_ZH,
    SEX_LABELS_ZH,
    HealthBatch,
    MedicalRecord,
    MetricSample,
    MetricType,
    Person,
    SleepSession,
    SleepStage,
    SleepStageType,
    SyncRun,
    WorkoutRecord,
    from_utc_ts,
    to_utc_ts,
)
from watch_health.storage.schema import PERSON_SCHEMA_STATEMENTS, REGISTRY_SCHEMA_STATEMENTS

VALID_DATA_ENVS = ("real", "demo")
_HEALTH_TABLES = ("metric_samples", "sleep_sessions", "workouts", "sync_runs")
_MIN_BIRTH_YEAR = 1900
_UNSET: Any = object()


class PersonLookupError(ValueError):
    """无法根据名称或 ID 定位家庭成员。"""


class HealthRepository:
    """本地 SQLite 健康数据仓储：按环境（real/demo）与家庭成员分库存储，无外键约束。"""

    def __init__(self, db_path: Path | str, *, env: str = "real") -> None:
        clean_env = (env or "real").strip().lower()
        if clean_env not in VALID_DATA_ENVS:
            raise ValueError(f"不支持的数据环境：{env}（可选：{', '.join(VALID_DATA_ENVS)}）")
        raw_path = Path(db_path)
        self.env = clean_env
        if raw_path.suffix == ".db":
            self.legacy_db_path: Path | None = raw_path
            self.data_dir = raw_path.parent
        else:
            self.data_dir = raw_path
            self.legacy_db_path = raw_path / "health.db"
        self.env_dir = self.data_dir / self.env
        self.registry_db_path = self.env_dir / "family.db"
        self.persons_dir = self.env_dir / "persons"
        self.db_path = self.registry_db_path

    def person_db_path(self, person_id: int) -> Path:
        return self.persons_dir / f"person_{person_id}.db"

    def list_all_db_paths(self) -> list[Path]:
        paths: list[Path] = []
        if self.registry_db_path.is_file():
            paths.append(self.registry_db_path)
        for person in self.list_persons():
            p_path = self.person_db_path(person.id)
            if p_path.is_file():
                paths.append(p_path)
        return paths

    @staticmethod
    @contextmanager
    def _connect_file(path: Path) -> Iterator[sqlite3.Connection]:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._connect_file(self.registry_db_path) as conn:
            yield conn

    @contextmanager
    def connect_registry(self) -> Iterator[sqlite3.Connection]:
        with self._connect_file(self.registry_db_path) as conn:
            yield conn

    @contextmanager
    def connect_person(
        self, person_id: int, *, ensure_schema: bool = True
    ) -> Iterator[sqlite3.Connection]:
        path = self.person_db_path(person_id)
        if ensure_schema and not path.is_file():
            self._init_person_db(person_id)
        with self._connect_file(path) as conn:
            yield conn

    @staticmethod
    def _exec_schema_atomic(path: Path, statements: tuple[str, ...]) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("BEGIN IMMEDIATE")
            try:
                for stmt in statements:
                    conn.execute(stmt)
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

    def _init_person_db(self, person_id: int) -> None:
        self._exec_schema_atomic(self.person_db_path(person_id), PERSON_SCHEMA_STATEMENTS)

    def init_db(self) -> None:
        self.registry_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.persons_dir.mkdir(parents=True, exist_ok=True)

        should_migrate = False
        conn = sqlite3.connect(self.registry_db_path, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode = WAL;")
            conn.execute("BEGIN IMMEDIATE")
            try:
                for stmt in REGISTRY_SCHEMA_STATEMENTS:
                    conn.execute(stmt)
                existing_cnt = int(
                    conn.execute("SELECT COUNT(*) AS cnt FROM persons").fetchone()["cnt"]
                )
                if (
                    existing_cnt == 0
                    and self.env == "real"
                    and self.legacy_db_path is not None
                    and self.legacy_db_path.is_file()
                    and self.legacy_db_path.stat().st_size > 0
                    and self.legacy_db_path.resolve() != self.registry_db_path.resolve()
                ):
                    should_migrate = True
                else:
                    self._ensure_default_person(conn)
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        finally:
            conn.close()

        if should_migrate and self.legacy_db_path is not None:
            self._migrate_from_legacy_single_db(self.legacy_db_path)

        for person in self.list_persons():
            self._init_person_db(person.id)

    def _ensure_default_person(self, conn: sqlite3.Connection) -> int:
        row = conn.execute(
            "SELECT id FROM persons WHERE is_default = 1 ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if row:
            return int(row["id"])
        existing = conn.execute("SELECT id FROM persons ORDER BY id ASC LIMIT 1").fetchone()
        if existing:
            conn.execute("UPDATE persons SET is_default = 1 WHERE id = ?", (int(existing["id"]),))
            return int(existing["id"])
        now_ts = to_utc_ts(datetime.now(tz=timezone.utc))
        cur = conn.execute(
            """
            INSERT INTO persons (name, relation, sex, birth_year, notes, is_default, created_ts)
            VALUES (?, ?, '', NULL, '', 1, ?)
            """,
            (DEFAULT_PERSON_NAME, DEFAULT_PERSON_RELATION, now_ts),
        )
        return int(cur.lastrowid)

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table,),
        ).fetchone()
        return row is not None

    @staticmethod
    def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
        return {str(row["name"]) for row in conn.execute(f"PRAGMA table_info({table})")}

    def _migrate_from_legacy_single_db(self, legacy_path: Path) -> None:
        """从旧版单文件 health.db 无损拆分迁移至 real/family.db 与 real/persons/person_<id>.db。"""
        src = sqlite3.connect(legacy_path)
        src.row_factory = sqlite3.Row
        try:
            has_persons = self._table_exists(src, "persons")
            legacy_persons = (
                src.execute(
                    """
                    SELECT id, name, relation, sex, birth_year, notes, is_default, created_ts
                    FROM persons
                    ORDER BY id ASC
                    """
                ).fetchall()
                if has_persons
                else []
            )

            with self.connect_registry() as reg:
                if legacy_persons:
                    for row in legacy_persons:
                        reg.execute(
                            """
                            INSERT OR IGNORE INTO persons (
                                id, name, relation, sex, birth_year, notes, is_default, created_ts
                            )
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                int(row["id"]),
                                str(row["name"]),
                                str(row["relation"] or "other"),
                                str(row["sex"] or ""),
                                int(row["birth_year"]) if row["birth_year"] is not None else None,
                                str(row["notes"] or ""),
                                int(row["is_default"] or 0),
                                int(row["created_ts"]),
                            ),
                        )
                    default_person_id = self._ensure_default_person(reg)
                    person_ids = [int(row["id"]) for row in legacy_persons]
                else:
                    default_person_id = self._ensure_default_person(reg)
                    person_ids = [default_person_id]

            for pid in person_ids:
                self._init_person_db(pid)
                self._copy_legacy_person_data(src, pid, fallback_person_id=default_person_id)
        finally:
            src.close()

    def _copy_legacy_person_data(
        self, src: sqlite3.Connection, person_id: int, *, fallback_person_id: int
    ) -> None:
        with self.connect_person(person_id) as dst:
            # 1. metric_samples
            if self._table_exists(src, "metric_samples"):
                cols = self._table_columns(src, "metric_samples")
                if "person_id" in cols:
                    rows = src.execute(
                        """
                        SELECT metric_type, ts, value, unit, source, device_id, raw_json
                        FROM metric_samples WHERE person_id = ?
                        """,
                        (person_id,),
                    ).fetchall()
                elif person_id == fallback_person_id:
                    rows = src.execute(
                        """
                        SELECT metric_type, ts, value, unit, source, device_id, raw_json
                        FROM metric_samples
                        """
                    ).fetchall()
                else:
                    rows = []
                if rows:
                    dst.executemany(
                        """
                        INSERT OR IGNORE INTO metric_samples (
                            person_id, metric_type, ts, value, unit, source, device_id, raw_json
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                person_id,
                                row["metric_type"],
                                row["ts"],
                                row["value"],
                                row["unit"],
                                row["source"],
                                row["device_id"],
                                row["raw_json"],
                            )
                            for row in rows
                        ],
                    )

            # 2. sleep_sessions & sleep_stages (preserve session id for stage association)
            if self._table_exists(src, "sleep_sessions"):
                cols = self._table_columns(src, "sleep_sessions")
                if "person_id" in cols:
                    s_rows = src.execute(
                        """
                        SELECT id, start_ts, end_ts, total_minutes, deep_minutes, light_minutes,
                               rem_minutes, awake_minutes, sleep_score, source, device_id
                        FROM sleep_sessions WHERE person_id = ?
                        """,
                        (person_id,),
                    ).fetchall()
                elif person_id == fallback_person_id:
                    s_rows = src.execute(
                        """
                        SELECT id, start_ts, end_ts, total_minutes, deep_minutes, light_minutes,
                               rem_minutes, awake_minutes, sleep_score, source, device_id
                        FROM sleep_sessions
                        """
                    ).fetchall()
                else:
                    s_rows = []
                session_ids: list[int] = []
                if s_rows:
                    dst.executemany(
                        """
                        INSERT OR IGNORE INTO sleep_sessions (
                            id, person_id, start_ts, end_ts, total_minutes, deep_minutes,
                            light_minutes, rem_minutes, awake_minutes, sleep_score, source, device_id
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                row["id"],
                                person_id,
                                row["start_ts"],
                                row["end_ts"],
                                row["total_minutes"],
                                row["deep_minutes"],
                                row["light_minutes"],
                                row["rem_minutes"],
                                row["awake_minutes"],
                                row["sleep_score"],
                                row["source"],
                                row["device_id"],
                            )
                            for row in s_rows
                        ],
                    )
                    session_ids = [int(row["id"]) for row in s_rows]

                if session_ids and self._table_exists(src, "sleep_stages"):
                    placeholders = ",".join("?" for _ in session_ids)
                    st_rows = src.execute(
                        f"""
                        SELECT session_id, start_ts, end_ts, stage
                        FROM sleep_stages
                        WHERE session_id IN ({placeholders})
                        """,
                        session_ids,
                    ).fetchall()
                    if st_rows:
                        dst.executemany(
                            """
                            INSERT OR IGNORE INTO sleep_stages (session_id, start_ts, end_ts, stage)
                            VALUES (?, ?, ?, ?)
                            """,
                            [
                                (row["session_id"], row["start_ts"], row["end_ts"], row["stage"])
                                for row in st_rows
                            ],
                        )

            # 3. workouts
            if self._table_exists(src, "workouts"):
                cols = self._table_columns(src, "workouts")
                if "person_id" in cols:
                    w_rows = src.execute(
                        """
                        SELECT start_ts, end_ts, workout_type, duration_seconds, distance_meters,
                               calories_kcal, avg_heart_rate, max_heart_rate, avg_pace_sec_per_km,
                               source, device_id, notes
                        FROM workouts WHERE person_id = ?
                        """,
                        (person_id,),
                    ).fetchall()
                elif person_id == fallback_person_id:
                    w_rows = src.execute(
                        """
                        SELECT start_ts, end_ts, workout_type, duration_seconds, distance_meters,
                               calories_kcal, avg_heart_rate, max_heart_rate, avg_pace_sec_per_km,
                               source, device_id, notes
                        FROM workouts
                        """
                    ).fetchall()
                else:
                    w_rows = []
                if w_rows:
                    dst.executemany(
                        """
                        INSERT OR IGNORE INTO workouts (
                            person_id, start_ts, end_ts, workout_type, duration_seconds,
                            distance_meters, calories_kcal, avg_heart_rate, max_heart_rate,
                            avg_pace_sec_per_km, source, device_id, notes
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                person_id,
                                row["start_ts"],
                                row["end_ts"],
                                row["workout_type"],
                                row["duration_seconds"],
                                row["distance_meters"],
                                row["calories_kcal"],
                                row["avg_heart_rate"],
                                row["max_heart_rate"],
                                row["avg_pace_sec_per_km"],
                                row["source"],
                                row["device_id"],
                                row["notes"],
                            )
                            for row in w_rows
                        ],
                    )

            # 4. sync_runs
            if self._table_exists(src, "sync_runs"):
                cols = self._table_columns(src, "sync_runs")
                if "person_id" in cols:
                    r_rows = src.execute(
                        """
                        SELECT source, started_ts, finished_ts, status, records_ingested, cursor_ts, message
                        FROM sync_runs WHERE person_id = ?
                        """,
                        (person_id,),
                    ).fetchall()
                elif person_id == fallback_person_id:
                    r_rows = src.execute(
                        """
                        SELECT source, started_ts, finished_ts, status, records_ingested, cursor_ts, message
                        FROM sync_runs
                        """
                    ).fetchall()
                else:
                    r_rows = []
                if r_rows:
                    dst.executemany(
                        """
                        INSERT INTO sync_runs (
                            person_id, source, started_ts, finished_ts, status,
                            records_ingested, cursor_ts, message
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                person_id,
                                row["source"],
                                row["started_ts"],
                                row["finished_ts"],
                                row["status"],
                                row["records_ingested"],
                                row["cursor_ts"],
                                row["message"],
                            )
                            for row in r_rows
                        ],
                    )

            # 5. medical_records
            if self._table_exists(src, "medical_records"):
                m_rows = src.execute(
                    """
                    SELECT occurred_ts, record_type, title, hospital, department, doctor,
                           chief_complaint, diagnosis, treatment, medications, status, notes,
                           created_ts, updated_ts
                    FROM medical_records WHERE person_id = ?
                    """,
                    (person_id,),
                ).fetchall()
                if m_rows:
                    dst.executemany(
                        """
                        INSERT INTO medical_records (
                            person_id, occurred_ts, record_type, title, hospital, department,
                            doctor, chief_complaint, diagnosis, treatment, medications, status,
                            notes, created_ts, updated_ts
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (
                                person_id,
                                row["occurred_ts"],
                                row["record_type"],
                                row["title"],
                                row["hospital"],
                                row["department"],
                                row["doctor"],
                                row["chief_complaint"],
                                row["diagnosis"],
                                row["treatment"],
                                row["medications"],
                                row["status"],
                                row["notes"],
                                row["created_ts"],
                                row["updated_ts"],
                            )
                            for row in m_rows
                        ],
                    )

    @staticmethod
    def _validate_person_fields(
        relation: str, sex: str, birth_year: int | None
    ) -> tuple[str, str, int | None]:
        clean_relation = relation or "other"
        if clean_relation not in RELATION_LABELS_ZH:
            raise ValueError(f"不支持的关系类型：{clean_relation}")
        clean_sex = sex or ""
        if clean_sex not in SEX_LABELS_ZH:
            raise ValueError(f"不支持的性别取值：{clean_sex}")
        if birth_year is not None:
            if isinstance(birth_year, bool) or not isinstance(birth_year, int):
                raise ValueError("出生年份必须是整数。")
            max_year = datetime.now().year
            if birth_year < _MIN_BIRTH_YEAR or birth_year > max_year:
                raise ValueError(f"出生年份需在 {_MIN_BIRTH_YEAR} 到 {max_year} 之间。")
        return clean_relation, clean_sex, birth_year

    @staticmethod
    def _validate_medical_fields(record_type: str, status: str) -> tuple[str, str]:
        clean_type = record_type or "visit"
        if clean_type not in MEDICAL_TYPE_LABELS_ZH:
            raise ValueError(f"不支持的病例类型：{clean_type}")
        clean_status = status or "ongoing"
        if clean_status not in MEDICAL_STATUS_LABELS_ZH:
            raise ValueError(f"不支持的病程状态：{clean_status}")
        return clean_type, clean_status

    def _resolve_write_person_id(self, person_id: int | None) -> int:
        if person_id is None:
            return self.get_default_person().id
        if isinstance(person_id, bool) or not isinstance(person_id, int):
            raise PersonLookupError(f"无效的家庭成员 ID：{person_id}")
        if self.get_person(person_id) is None:
            raise PersonLookupError(f"找不到家庭成员 ID：{person_id}")
        return person_id

    def _target_person_ids(self, person_id: int | None) -> list[int]:
        if person_id is not None:
            return [person_id]
        return [p.id for p in self.list_persons()]

    def list_persons(self) -> list[Person]:
        if not self.registry_db_path.is_file():
            return []
        try:
            with self.connect_registry() as conn:
                rows = conn.execute(
                    """
                    SELECT id, name, relation, sex, birth_year, notes, is_default, created_ts
                    FROM persons
                    ORDER BY is_default DESC, id ASC
                    """
                ).fetchall()
        except sqlite3.OperationalError:
            return []
        return [self._row_to_person(row) for row in rows]

    def get_person(self, person_id: int) -> Person | None:
        if not self.registry_db_path.is_file():
            return None
        try:
            with self.connect_registry() as conn:
                row = conn.execute(
                    """
                    SELECT id, name, relation, sex, birth_year, notes, is_default, created_ts
                    FROM persons WHERE id = ?
                    """,
                    (person_id,),
                ).fetchone()
        except sqlite3.OperationalError:
            return None
        return self._row_to_person(row) if row else None

    def get_default_person(self) -> Person:
        sql = """
            SELECT id, name, relation, sex, birth_year, notes, is_default, created_ts
            FROM persons
            ORDER BY is_default DESC, id ASC
            LIMIT 1
        """
        row: sqlite3.Row | None = None
        if self.registry_db_path.is_file():
            try:
                with self.connect_registry() as conn:
                    row = conn.execute(sql).fetchone()
            except sqlite3.OperationalError:
                row = None
        if not row:
            self.init_db()
            with self.connect_registry() as conn:
                row = conn.execute(sql).fetchone()
        if not row:
            raise PersonLookupError("尚未创建任何家庭成员。")
        return self._row_to_person(row)

    def resolve_person(self, person: str | int | None = None) -> Person:
        if person is None or person == "":
            return self.get_default_person()
        if isinstance(person, bool):
            raise PersonLookupError(f"找不到家庭成员：{person}")
        if isinstance(person, int):
            found = self.get_person(person)
            if found is None:
                raise PersonLookupError(f"找不到家庭成员 ID：{person}")
            return found
        text = str(person).strip()
        if not text:
            return self.get_default_person()
        if self.registry_db_path.is_file():
            with self.connect_registry() as conn:
                row = conn.execute(
                    """
                    SELECT id, name, relation, sex, birth_year, notes, is_default, created_ts
                    FROM persons WHERE name = ?
                    """,
                    (text,),
                ).fetchone()
            if row:
                return self._row_to_person(row)
        if text.isdigit():
            found = self.get_person(int(text))
            if found is not None:
                return found
            raise PersonLookupError(f"找不到家庭成员 ID 或姓名：{text}")
        raise PersonLookupError(f"找不到家庭成员：{text}")

    def add_person(
        self,
        name: str,
        relation: str = "other",
        sex: str = "",
        birth_year: int | None = None,
        notes: str = "",
        make_default: bool = False,
    ) -> Person:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("家庭成员姓名不能为空。")
        clean_relation, clean_sex, clean_birth = self._validate_person_fields(
            relation, sex, birth_year
        )
        if not self.registry_db_path.is_file():
            self.init_db()
        now_ts = to_utc_ts(datetime.now(tz=timezone.utc))
        with self.connect_registry() as conn:
            try:
                cur = conn.execute(
                    """
                    INSERT INTO persons (name, relation, sex, birth_year, notes, is_default, created_ts)
                    VALUES (?, ?, ?, ?, ?, 0, ?)
                    """,
                    (
                        clean_name,
                        clean_relation,
                        clean_sex,
                        clean_birth,
                        (notes or "").strip(),
                        now_ts,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"家庭成员姓名已存在：{clean_name}") from exc
            person_id = int(cur.lastrowid)
            if make_default:
                conn.execute("UPDATE persons SET is_default = 0")
                conn.execute("UPDATE persons SET is_default = 1 WHERE id = ?", (person_id,))
        self._init_person_db(person_id)
        person = self.get_person(person_id)
        assert person is not None
        return person

    def update_person(
        self,
        person_id: int,
        *,
        name: str | None = None,
        relation: str | None = None,
        sex: str | None = None,
        birth_year: int | None | Any = _UNSET,
        notes: str | None = None,
        make_default: bool = False,
    ) -> Person:
        current = self.get_person(person_id)
        if current is None:
            raise PersonLookupError(f"找不到家庭成员 ID：{person_id}")
        new_name = current.name if name is None else name.strip()
        if not new_name:
            raise ValueError("家庭成员姓名不能为空。")
        next_birth = current.birth_year if birth_year is _UNSET else birth_year
        clean_relation, clean_sex, clean_birth = self._validate_person_fields(
            current.relation if relation is None else relation,
            current.sex if sex is None else sex,
            next_birth,
        )
        new_notes = current.notes if notes is None else notes.strip()
        with self.connect_registry() as conn:
            try:
                conn.execute(
                    """
                    UPDATE persons
                    SET name = ?, relation = ?, sex = ?, birth_year = ?, notes = ?
                    WHERE id = ?
                    """,
                    (
                        new_name,
                        clean_relation,
                        clean_sex,
                        clean_birth,
                        new_notes,
                        person_id,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError(f"家庭成员姓名已存在：{new_name}") from exc
            if make_default:
                conn.execute("UPDATE persons SET is_default = 0")
                conn.execute("UPDATE persons SET is_default = 1 WHERE id = ?", (person_id,))
        updated = self.get_person(person_id)
        assert updated is not None
        return updated

    def delete_person(self, person_id: int) -> None:
        with self.connect_registry() as conn:
            target = conn.execute(
                "SELECT id, is_default FROM persons WHERE id = ?", (person_id,)
            ).fetchone()
            if target is None:
                raise PersonLookupError(f"找不到家庭成员 ID：{person_id}")
            count_row = conn.execute("SELECT COUNT(*) AS cnt FROM persons").fetchone()
            if not count_row or int(count_row["cnt"]) <= 1:
                raise ValueError("至少需要保留一位家庭成员。")
            conn.execute("DELETE FROM persons WHERE id = ?", (person_id,))
            if bool(target["is_default"]):
                fallback = conn.execute(
                    "SELECT id FROM persons ORDER BY id ASC LIMIT 1"
                ).fetchone()
                if fallback:
                    conn.execute(
                        "UPDATE persons SET is_default = 1 WHERE id = ?",
                        (int(fallback["id"]),),
                    )
        p_db = self.person_db_path(person_id)
        for suffix in ("", "-wal", "-shm"):
            Path(f"{p_db}{suffix}").unlink(missing_ok=True)

    def add_medical_record(
        self,
        person_id: int,
        occurred_at: datetime,
        title: str,
        record_type: str = "visit",
        hospital: str = "",
        department: str = "",
        doctor: str = "",
        chief_complaint: str = "",
        diagnosis: str = "",
        treatment: str = "",
        medications: str = "",
        status: str = "ongoing",
        notes: str = "",
    ) -> MedicalRecord:
        if self.get_person(person_id) is None:
            raise PersonLookupError(f"找不到家庭成员 ID：{person_id}")
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("病例标题不能为空。")
        clean_type, clean_status = self._validate_medical_fields(record_type, status)
        now_ts = to_utc_ts(datetime.now(tz=timezone.utc))
        with self.connect_person(person_id) as conn:
            cur = conn.execute(
                """
                INSERT INTO medical_records (
                    person_id, occurred_ts, record_type, title, hospital, department, doctor,
                    chief_complaint, diagnosis, treatment, medications, status, notes,
                    created_ts, updated_ts
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    person_id,
                    to_utc_ts(occurred_at),
                    clean_type,
                    clean_title,
                    (hospital or "").strip(),
                    (department or "").strip(),
                    (doctor or "").strip(),
                    (chief_complaint or "").strip(),
                    (diagnosis or "").strip(),
                    (treatment or "").strip(),
                    (medications or "").strip(),
                    clean_status,
                    (notes or "").strip(),
                    now_ts,
                    now_ts,
                ),
            )
            record_id = int(cur.lastrowid)
        record = self.get_medical_record(record_id, person_id=person_id)
        assert record is not None
        return record

    def _locate_medical_record_owner(self, record_id: int, person_id: int | None) -> int | None:
        if person_id is not None:
            p_db = self.person_db_path(person_id)
            if not p_db.is_file():
                return None
            with self.connect_person(person_id, ensure_schema=False) as conn:
                row = conn.execute(
                    "SELECT 1 FROM medical_records WHERE id = ?", (record_id,)
                ).fetchone()
            return person_id if row else None

        matched_owners: list[int] = []
        for pid in self._target_person_ids(None):
            p_db = self.person_db_path(pid)
            if not p_db.is_file():
                continue
            with self.connect_person(pid, ensure_schema=False) as conn:
                row = conn.execute(
                    "SELECT 1 FROM medical_records WHERE id = ?", (record_id,)
                ).fetchone()
            if row:
                matched_owners.append(pid)
        if len(matched_owners) > 1:
            raise ValueError(f"存在多位家庭成员拥有相同病例 ID（{record_id}），请指定家庭成员。")
        return matched_owners[0] if matched_owners else None

    def update_medical_record(
        self, record_id: int, *, person_id: int | None = None, **fields: object
    ) -> MedicalRecord:
        owner_id = self._locate_medical_record_owner(record_id, person_id)
        if owner_id is None:
            raise ValueError(f"找不到病例记录 ID：{record_id}")
        current = self.get_medical_record(record_id, person_id=owner_id)
        if current is None:
            raise ValueError(f"找不到病例记录 ID：{record_id}")
        allowed = {
            "occurred_at",
            "record_type",
            "title",
            "hospital",
            "department",
            "doctor",
            "chief_complaint",
            "diagnosis",
            "treatment",
            "medications",
            "status",
            "notes",
        }
        unknown = set(fields) - allowed
        if unknown:
            raise ValueError(f"不支持更新字段：{', '.join(sorted(unknown))}")
        occurred_at = fields.get("occurred_at", current.occurred_at)
        if not isinstance(occurred_at, datetime):
            raise ValueError("occurred_at 必须是 datetime。")
        raw_title = fields["title"] if "title" in fields else current.title
        title = "" if raw_title is None else str(raw_title).strip()
        if not title:
            raise ValueError("病例标题不能为空。")

        def _clean_text(key: str, fallback: str) -> str:
            if key not in fields:
                return fallback
            val = fields[key]
            return "" if val is None else str(val).strip()

        clean_type, clean_status = self._validate_medical_fields(
            _clean_text("record_type", current.record_type),
            _clean_text("status", current.status),
        )
        now_ts = to_utc_ts(datetime.now(tz=timezone.utc))
        with self.connect_person(owner_id) as conn:
            conn.execute(
                """
                UPDATE medical_records
                SET occurred_ts = ?, record_type = ?, title = ?, hospital = ?, department = ?,
                    doctor = ?, chief_complaint = ?, diagnosis = ?, treatment = ?,
                    medications = ?, status = ?, notes = ?, updated_ts = ?
                WHERE id = ?
                """,
                (
                    to_utc_ts(occurred_at),
                    clean_type,
                    title,
                    _clean_text("hospital", current.hospital),
                    _clean_text("department", current.department),
                    _clean_text("doctor", current.doctor),
                    _clean_text("chief_complaint", current.chief_complaint),
                    _clean_text("diagnosis", current.diagnosis),
                    _clean_text("treatment", current.treatment),
                    _clean_text("medications", current.medications),
                    clean_status,
                    _clean_text("notes", current.notes),
                    now_ts,
                    record_id,
                ),
            )
        updated = self.get_medical_record(record_id, person_id=owner_id)
        assert updated is not None
        return updated

    def delete_medical_record(self, record_id: int, *, person_id: int | None = None) -> None:
        owner_id = self._locate_medical_record_owner(record_id, person_id)
        if owner_id is None:
            return
        with self.connect_person(owner_id, ensure_schema=False) as conn:
            conn.execute("DELETE FROM medical_records WHERE id = ?", (record_id,))

    def get_medical_record(
        self,
        record_id: int,
        tz: timezone = timezone.utc,
        *,
        person_id: int | None = None,
    ) -> MedicalRecord | None:
        owner_id = self._locate_medical_record_owner(record_id, person_id)
        if owner_id is None:
            return None
        with self.connect_person(owner_id, ensure_schema=False) as conn:
            row = conn.execute(
                """
                SELECT id, person_id, occurred_ts, record_type, title, hospital, department,
                       doctor, chief_complaint, diagnosis, treatment, medications, status,
                       notes, created_ts, updated_ts
                FROM medical_records WHERE id = ?
                """,
                (record_id,),
            ).fetchone()
        return self._row_to_medical_record(row, tz) if row else None

    def query_medical_records(
        self,
        person_id: int | None = None,
        status: str | None = None,
        tz: timezone = timezone.utc,
    ) -> list[MedicalRecord]:
        results: list[MedicalRecord] = []
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            clauses = ["person_id = ?"]
            params: list[object] = [pid]
            if status is not None:
                clauses.append("status = ?")
                params.append(status)
            sql = f"""
                SELECT id, person_id, occurred_ts, record_type, title, hospital, department,
                       doctor, chief_complaint, diagnosis, treatment, medications, status,
                       notes, created_ts, updated_ts
                FROM medical_records
                WHERE {' AND '.join(clauses)}
                ORDER BY occurred_ts DESC, id DESC
            """
            with self.connect_person(pid, ensure_schema=False) as conn:
                rows = conn.execute(sql, params).fetchall()
            results.extend(self._row_to_medical_record(row, tz) for row in rows)
        results.sort(key=lambda r: (r.occurred_at, r.id), reverse=True)
        return results

    def upsert_batch(self, batch: HealthBatch) -> int:
        if batch.total_records == 0:
            return 0
        person_id = self._resolve_write_person_id(batch.person_id)
        with self.connect_person(person_id) as conn:
            self._upsert_metrics(conn, batch.metrics, person_id)
            self._upsert_sleep_sessions(conn, batch.sleep_sessions, person_id)
            self._upsert_workouts(conn, batch.workouts, person_id)
        return batch.total_records

    def _upsert_metrics(
        self, conn: sqlite3.Connection, metrics: list[MetricSample], person_id: int
    ) -> None:
        if not metrics:
            return
        conn.executemany(
            """
            INSERT INTO metric_samples (
                person_id, metric_type, ts, value, unit, source, device_id, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(person_id, metric_type, ts, source, device_id) DO UPDATE SET
                value = excluded.value,
                unit = excluded.unit,
                raw_json = COALESCE(excluded.raw_json, metric_samples.raw_json)
            """,
            [
                (
                    person_id,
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
        self, conn: sqlite3.Connection, sessions: list[SleepSession], person_id: int
    ) -> None:
        for session in sessions:
            start_ts = to_utc_ts(session.start_time)
            end_ts = to_utc_ts(session.end_time)
            conn.execute(
                """
                INSERT INTO sleep_sessions (
                    person_id, start_ts, end_ts, total_minutes, deep_minutes, light_minutes,
                    rem_minutes, awake_minutes, sleep_score, source, device_id
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(person_id, start_ts, end_ts, source, device_id) DO UPDATE SET
                    total_minutes = excluded.total_minutes,
                    deep_minutes = excluded.deep_minutes,
                    light_minutes = excluded.light_minutes,
                    rem_minutes = excluded.rem_minutes,
                    awake_minutes = excluded.awake_minutes,
                    sleep_score = excluded.sleep_score
                """,
                (
                    person_id,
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
                WHERE person_id = ? AND start_ts = ? AND end_ts = ? AND source = ? AND device_id = ?
                """,
                (person_id, start_ts, end_ts, session.source, session.device_id),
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

    def _upsert_workouts(
        self, conn: sqlite3.Connection, workouts: list[WorkoutRecord], person_id: int
    ) -> None:
        if not workouts:
            return
        conn.executemany(
            """
            INSERT INTO workouts (
                person_id, start_ts, end_ts, workout_type, duration_seconds, distance_meters,
                calories_kcal, avg_heart_rate, max_heart_rate, avg_pace_sec_per_km,
                source, device_id, notes
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(person_id, start_ts, workout_type, source, device_id) DO UPDATE SET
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
                    person_id,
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
        person_id: int | None = None,
    ) -> list[MetricSample]:
        results: list[MetricSample] = []
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            clauses: list[str] = ["person_id = ?"]
            params: list[object] = [pid]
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

            sql = f"""
                SELECT person_id, metric_type, ts, value, unit, source, device_id, raw_json
                FROM metric_samples
                WHERE {' AND '.join(clauses)}
                ORDER BY ts ASC
            """
            with self.connect_person(pid, ensure_schema=False) as conn:
                rows = conn.execute(sql, params).fetchall()
            results.extend(
                MetricSample(
                    metric_type=MetricType(row["metric_type"]),
                    timestamp=from_utc_ts(int(row["ts"]), tz),
                    value=float(row["value"]),
                    unit=str(row["unit"]),
                    source=str(row["source"]),
                    device_id=str(row["device_id"]),
                    raw_json=row["raw_json"],
                    person_id=int(row["person_id"]),
                )
                for row in rows
            )
        if person_id is None and len(results) > 1:
            results.sort(key=lambda s: s.timestamp)
        return results

    def query_sleep_sessions(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        tz: timezone = timezone.utc,
        include_stages: bool = False,
        source: str | None = None,
        device_id: str | None = None,
        person_id: int | None = None,
    ) -> list[SleepSession]:
        results: list[SleepSession] = []
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            clauses: list[str] = ["person_id = ?"]
            params: list[object] = [pid]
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

            sql = f"""
                SELECT id, person_id, start_ts, end_ts, total_minutes, deep_minutes, light_minutes,
                       rem_minutes, awake_minutes, sleep_score, source, device_id
                FROM sleep_sessions
                WHERE {' AND '.join(clauses)}
                ORDER BY end_ts ASC
            """
            with self.connect_person(pid, ensure_schema=False) as conn:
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
            results.extend(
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
                    person_id=int(row["person_id"]),
                )
                for row in rows
            )
        if person_id is None and len(results) > 1:
            results.sort(key=lambda s: s.end_time)
        return results

    def query_workouts(
        self,
        start: datetime | None = None,
        end: datetime | None = None,
        tz: timezone = timezone.utc,
        source: str | None = None,
        device_id: str | None = None,
        person_id: int | None = None,
    ) -> list[WorkoutRecord]:
        results: list[WorkoutRecord] = []
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            clauses: list[str] = ["person_id = ?"]
            params: list[object] = [pid]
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

            sql = f"""
                SELECT person_id, start_ts, end_ts, workout_type, duration_seconds, distance_meters,
                       calories_kcal, avg_heart_rate, max_heart_rate, avg_pace_sec_per_km,
                       source, device_id, notes
                FROM workouts
                WHERE {' AND '.join(clauses)}
                ORDER BY start_ts DESC
            """
            with self.connect_person(pid, ensure_schema=False) as conn:
                rows = conn.execute(sql, params).fetchall()
            results.extend(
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
                    person_id=int(row["person_id"]),
                )
                for row in rows
            )
        if person_id is None and len(results) > 1:
            results.sort(key=lambda w: w.start_time, reverse=True)
        return results

    def record_sync_run(
        self,
        source: str,
        started_at: datetime,
        finished_at: datetime | None,
        status: str,
        records_ingested: int,
        cursor_at: datetime | None,
        message: str = "",
        person_id: int | None = None,
    ) -> int:
        resolved_person_id = self._resolve_write_person_id(person_id)
        with self.connect_person(resolved_person_id) as conn:
            cur = conn.execute(
                """
                INSERT INTO sync_runs (
                    person_id, source, started_ts, finished_ts, status,
                    records_ingested, cursor_ts, message
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_person_id,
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

    def get_last_cursor(self, source: str, person_id: int | None = None) -> datetime | None:
        resolved_person_id = self._resolve_write_person_id(person_id)
        if not self.person_db_path(resolved_person_id).is_file():
            return None
        with self.connect_person(resolved_person_id, ensure_schema=False) as conn:
            row = conn.execute(
                """
                SELECT cursor_ts FROM sync_runs
                WHERE person_id = ? AND source = ? AND status = 'success' AND cursor_ts IS NOT NULL
                ORDER BY started_ts DESC
                LIMIT 1
                """,
                (resolved_person_id, source),
            ).fetchone()
        if not row or row["cursor_ts"] is None:
            return None
        return from_utc_ts(int(row["cursor_ts"]))

    def query_sync_runs(
        self,
        limit: int = 20,
        tz: timezone = timezone.utc,
        person_id: int | None = None,
    ) -> list[SyncRun]:
        results: list[SyncRun] = []
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            with self.connect_person(pid, ensure_schema=False) as conn:
                rows = conn.execute(
                    """
                    SELECT id, person_id, source, started_ts, finished_ts, status,
                           records_ingested, cursor_ts, message
                    FROM sync_runs
                    WHERE person_id = ?
                    ORDER BY started_ts DESC
                    LIMIT ?
                    """,
                    (pid, limit),
                ).fetchall()
            results.extend(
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
                    person_id=int(row["person_id"]),
                )
                for row in rows
            )
        if person_id is None and len(results) > 1:
            results.sort(key=lambda r: r.started_at, reverse=True)
        return results[:limit]

    def get_table_counts(self, person_id: int | None = None) -> dict[str, int]:
        person_tables = (
            "metric_samples",
            "sleep_sessions",
            "sleep_stages",
            "workouts",
            "sync_runs",
            "medical_records",
        )
        counts: dict[str, int] = {table: 0 for table in person_tables}
        counts["persons"] = len(self.list_persons())
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            with self.connect_person(pid, ensure_schema=False) as conn:
                for table in person_tables:
                    row = conn.execute(f"SELECT COUNT(*) AS cnt FROM {table}").fetchone()
                    counts[table] += int(row["cnt"]) if row else 0
        return counts

    def list_sources(self, person_id: int | None = None) -> list[str]:
        """返回本地库中已存在的所有数据来源标识。"""
        sources: set[str] = set()
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            with self.connect_person(pid, ensure_schema=False) as conn:
                for table in ("metric_samples", "sleep_sessions", "workouts"):
                    rows = conn.execute(f"SELECT DISTINCT source FROM {table}").fetchall()
                    sources.update(str(row["source"]) for row in rows if row["source"])
        return sorted(sources)

    def delete_by_source(self, source: str, person_id: int | None = None) -> int:
        """按数据来源清理记录（例如清除 demo_watch6 演示数据）。"""
        total_deleted = 0
        for pid in self._target_person_ids(person_id):
            if not self.person_db_path(pid).is_file():
                continue
            with self.connect_person(pid, ensure_schema=False) as conn:
                conn.execute(
                    """
                    DELETE FROM sleep_stages
                    WHERE session_id IN (SELECT id FROM sleep_sessions WHERE source = ?)
                    """,
                    (source,),
                )
                for table in _HEALTH_TABLES:
                    cur = conn.execute(f"DELETE FROM {table} WHERE source = ?", (source,))
                    total_deleted += int(cur.rowcount or 0)
        return total_deleted

    @staticmethod
    def _row_to_person(row: sqlite3.Row) -> Person:
        return Person(
            id=int(row["id"]),
            name=str(row["name"]),
            relation=str(row["relation"] or "other"),
            sex=str(row["sex"] or ""),
            birth_year=int(row["birth_year"]) if row["birth_year"] is not None else None,
            notes=str(row["notes"] or ""),
            is_default=bool(row["is_default"]),
            created_at=from_utc_ts(int(row["created_ts"])),
        )

    @staticmethod
    def _row_to_medical_record(row: sqlite3.Row, tz: timezone) -> MedicalRecord:
        return MedicalRecord(
            id=int(row["id"]),
            person_id=int(row["person_id"]),
            occurred_at=from_utc_ts(int(row["occurred_ts"]), tz),
            record_type=str(row["record_type"]),
            title=str(row["title"]),
            hospital=str(row["hospital"] or ""),
            department=str(row["department"] or ""),
            doctor=str(row["doctor"] or ""),
            chief_complaint=str(row["chief_complaint"] or ""),
            diagnosis=str(row["diagnosis"] or ""),
            treatment=str(row["treatment"] or ""),
            medications=str(row["medications"] or ""),
            status=str(row["status"] or "ongoing"),
            notes=str(row["notes"] or ""),
            created_at=from_utc_ts(int(row["created_ts"]), tz),
            updated_at=from_utc_ts(int(row["updated_ts"]), tz),
        )
