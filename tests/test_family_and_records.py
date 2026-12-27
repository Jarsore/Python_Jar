from __future__ import annotations

import io
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

from watch_health import cli
from watch_health.analytics.summary import HealthAnalyzer
from watch_health.ingest.demo import DemoDataConnector
from watch_health.ingest.sync_service import SyncService
from watch_health.models import (
    HealthBatch,
    MetricSample,
    MetricType,
    SleepSession,
    SleepStage,
    SleepStageType,
    to_utc_ts,
)
from watch_health.storage.repository import HealthRepository, PersonLookupError


class TestFamilyAndRecords(unittest.TestCase):
    def test_schema_has_no_foreign_keys_across_all_db_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            repo = HealthRepository(Path(tmpdir), env="real")
            repo.init_db()
            repo.add_person(name="妈妈", relation="parent")
            db_files = repo.list_all_db_paths()
            self.assertEqual(len(db_files), 3)  # family.db + person_1.db + person_2.db

            for db_file in db_files:
                conn = sqlite3.connect(db_file)
                conn.row_factory = sqlite3.Row
                try:
                    rows = conn.execute(
                        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND sql IS NOT NULL"
                    ).fetchall()
                    for row in rows:
                        sql = str(row["sql"]).upper()
                        self.assertNotIn(
                            "REFERENCES",
                            sql,
                            f"{db_file.name} 的表 {row['name']} 不应包含外键定义: {row['sql']}",
                        )
                        fk_list = conn.execute(f"PRAGMA foreign_key_list({row['name']})").fetchall()
                        self.assertEqual(fk_list, [])
                finally:
                    conn.close()

    def test_real_and_demo_envs_and_persons_use_separate_files(self) -> None:
        tz = timezone(timedelta(hours=8))
        ts = datetime(2026, 12, 26, 8, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            real_repo = HealthRepository(root, env="real")
            demo_repo = HealthRepository(root, env="demo")
            real_repo.init_db()
            demo_repo.init_db()

            self.assertEqual(real_repo.registry_db_path, root / "real" / "family.db")
            self.assertEqual(demo_repo.registry_db_path, root / "demo" / "family.db")

            real_me = real_repo.get_default_person()
            real_mom = real_repo.add_person(name="妈妈", relation="parent")
            demo_tester = demo_repo.add_person(name="测试账号", relation="other")

            # real 与 demo 成员表完全隔离
            self.assertEqual([p.name for p in real_repo.list_persons()], ["本人", "妈妈"])
            self.assertEqual([p.name for p in demo_repo.list_persons()], ["本人", "测试账号"])

            # 每位成员均有独立 SQLite 文件
            self.assertTrue(real_repo.person_db_path(real_me.id).is_file())
            self.assertTrue(real_repo.person_db_path(real_mom.id).is_file())
            self.assertTrue(demo_repo.person_db_path(demo_tester.id).is_file())

            # 写入 demo 不影响 real；写入 real_mom 不影响 real_me
            demo_repo.upsert_batch(
                HealthBatch(
                    person_id=demo_tester.id,
                    metrics=[
                        MetricSample(
                            metric_type=MetricType.HEART_RATE,
                            timestamp=ts,
                            value=95.0,
                            source="demo_watch6",
                        )
                    ],
                )
            )
            real_repo.upsert_batch(
                HealthBatch(
                    person_id=real_mom.id,
                    metrics=[
                        MetricSample(
                            metric_type=MetricType.HEART_RATE,
                            timestamp=ts,
                            value=76.0,
                            source="mi_fitness_cloud",
                        )
                    ],
                )
            )

            self.assertEqual(real_repo.get_table_counts(person_id=real_me.id)["metric_samples"], 0)
            self.assertEqual(real_repo.get_table_counts(person_id=real_mom.id)["metric_samples"], 1)
            self.assertEqual(demo_repo.get_table_counts(person_id=demo_tester.id)["metric_samples"], 1)
            self.assertEqual(real_repo.get_table_counts()["metric_samples"], 1)

            # 删除成员时直接删除对应的独立数据库文件
            mom_db = real_repo.person_db_path(real_mom.id)
            real_repo.delete_person(real_mom.id)
            self.assertFalse(mom_db.exists())

    def test_legacy_single_db_migrates_to_real_per_person_files_only(self) -> None:
        tz = timezone(timedelta(hours=8))
        ts = datetime(2026, 12, 26, 8, 0, tzinfo=tz)
        ts_sec = to_utc_ts(ts)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "health.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                f"""
                CREATE TABLE metric_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    metric_type TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    value REAL NOT NULL,
                    unit TEXT NOT NULL,
                    source TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    raw_json TEXT,
                    UNIQUE(metric_type, ts, source, device_id)
                );
                CREATE TABLE sleep_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    start_ts INTEGER NOT NULL,
                    end_ts INTEGER NOT NULL,
                    total_minutes INTEGER NOT NULL,
                    deep_minutes INTEGER NOT NULL DEFAULT 0,
                    light_minutes INTEGER NOT NULL DEFAULT 0,
                    rem_minutes INTEGER NOT NULL DEFAULT 0,
                    awake_minutes INTEGER NOT NULL DEFAULT 0,
                    sleep_score INTEGER,
                    source TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    UNIQUE(start_ts, end_ts, source, device_id)
                );
                CREATE TABLE sleep_stages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_id INTEGER NOT NULL,
                    start_ts INTEGER NOT NULL,
                    end_ts INTEGER NOT NULL,
                    stage TEXT NOT NULL,
                    UNIQUE(session_id, start_ts, end_ts)
                );
                CREATE TABLE workouts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    start_ts INTEGER NOT NULL,
                    end_ts INTEGER NOT NULL,
                    workout_type TEXT NOT NULL,
                    duration_seconds INTEGER NOT NULL,
                    distance_meters REAL,
                    calories_kcal REAL,
                    avg_heart_rate REAL,
                    max_heart_rate REAL,
                    avg_pace_sec_per_km REAL,
                    source TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    UNIQUE(start_ts, workout_type, source, device_id)
                );
                CREATE TABLE sync_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source TEXT NOT NULL,
                    started_ts INTEGER NOT NULL,
                    finished_ts INTEGER,
                    status TEXT NOT NULL,
                    records_ingested INTEGER NOT NULL DEFAULT 0,
                    cursor_ts INTEGER,
                    message TEXT NOT NULL DEFAULT ''
                );
                INSERT INTO metric_samples (metric_type, ts, value, unit, source, device_id)
                VALUES ('heart_rate', {ts_sec}, 72, 'bpm', 'mi_fitness_cloud', 'watch');
                INSERT INTO sleep_sessions (start_ts, end_ts, total_minutes, sleep_score, source, device_id)
                VALUES ({ts_sec - 25200}, {ts_sec}, 420, 85, 'mi_fitness_cloud', 'watch');
                INSERT INTO sleep_stages (session_id, start_ts, end_ts, stage)
                VALUES (1, {ts_sec - 25200}, {ts_sec - 18000}, 'deep');
                INSERT INTO workouts (start_ts, end_ts, workout_type, duration_seconds, source, device_id)
                VALUES ({ts_sec}, {ts_sec + 1800}, 'outdoor_running', 1800, 'mi_fitness_cloud', 'watch');
                INSERT INTO sync_runs (source, started_ts, finished_ts, status, records_ingested, cursor_ts, message)
                VALUES ('mi_fitness_cloud', {ts_sec}, {ts_sec + 5}, 'success', 3, {ts_sec}, 'ok');
                """
            )
            conn.commit()
            conn.close()

            real_repo = HealthRepository(db_path, env="real")
            real_repo.init_db()
            demo_repo = HealthRepository(db_path, env="demo")
            demo_repo.init_db()

            default_person = real_repo.get_default_person()
            samples = real_repo.query_metrics(MetricType.HEART_RATE, tz=tz)
            sleeps = real_repo.query_sleep_sessions(tz=tz, include_stages=True)
            workouts = real_repo.query_workouts(tz=tz)
            runs = real_repo.query_sync_runs(tz=tz)

            self.assertEqual(default_person.name, "本人")
            self.assertEqual(len(samples), 1)
            self.assertEqual(samples[0].person_id, default_person.id)
            self.assertEqual(samples[0].timestamp, ts)
            self.assertEqual(samples[0].value, 72.0)
            self.assertEqual(len(sleeps), 1)
            self.assertEqual(len(sleeps[0].stages), 1)
            self.assertEqual(len(workouts), 1)
            self.assertEqual(len(runs), 1)

            # demo 环境不会迁移旧版真实库数据
            self.assertEqual(demo_repo.get_table_counts()["metric_samples"], 0)
            # 原旧库文件保持不动（无损备份）
            self.assertTrue(db_path.is_file())

    def test_legacy_multi_person_single_db_splits_into_per_person_files(self) -> None:
        tz = timezone(timedelta(hours=8))
        ts = datetime(2026, 12, 26, 8, 0, tzinfo=tz)
        ts_sec = to_utc_ts(ts)

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "health.db"
            conn = sqlite3.connect(db_path)
            conn.executescript(
                f"""
                CREATE TABLE persons (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    relation TEXT NOT NULL DEFAULT 'other',
                    sex TEXT NOT NULL DEFAULT '',
                    birth_year INTEGER,
                    notes TEXT NOT NULL DEFAULT '',
                    is_default INTEGER NOT NULL DEFAULT 0,
                    created_ts INTEGER NOT NULL
                );
                CREATE TABLE metric_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person_id INTEGER NOT NULL,
                    metric_type TEXT NOT NULL,
                    ts INTEGER NOT NULL,
                    value REAL NOT NULL,
                    unit TEXT NOT NULL,
                    source TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    raw_json TEXT
                );
                CREATE TABLE medical_records (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    person_id INTEGER NOT NULL,
                    occurred_ts INTEGER NOT NULL,
                    record_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    hospital TEXT NOT NULL DEFAULT '',
                    department TEXT NOT NULL DEFAULT '',
                    doctor TEXT NOT NULL DEFAULT '',
                    chief_complaint TEXT NOT NULL DEFAULT '',
                    diagnosis TEXT NOT NULL DEFAULT '',
                    treatment TEXT NOT NULL DEFAULT '',
                    medications TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ongoing',
                    notes TEXT NOT NULL DEFAULT '',
                    created_ts INTEGER NOT NULL,
                    updated_ts INTEGER NOT NULL
                );
                INSERT INTO persons (id, name, relation, is_default, created_ts)
                VALUES (1, '本人', 'self', 1, {ts_sec}), (2, '妈妈', 'parent', 0, {ts_sec});
                INSERT INTO metric_samples (person_id, metric_type, ts, value, unit, source, device_id)
                VALUES (1, 'heart_rate', {ts_sec}, 68, 'bpm', 'mi_fitness_cloud', 'w1'),
                       (2, 'heart_rate', {ts_sec}, 81, 'bpm', 'mi_fitness_cloud', 'w2');
                INSERT INTO medical_records (person_id, occurred_ts, record_type, title, status, created_ts, updated_ts)
                VALUES (2, {ts_sec}, 'visit', '血压复查', 'ongoing', {ts_sec}, {ts_sec});
                """
            )
            conn.commit()
            conn.close()

            repo = HealthRepository(db_path, env="real")
            repo.init_db()
            self.assertEqual([p.name for p in repo.list_persons()], ["本人", "妈妈"])
            self.assertTrue(repo.person_db_path(1).is_file())
            self.assertTrue(repo.person_db_path(2).is_file())
            self.assertEqual([s.value for s in repo.query_metrics(MetricType.HEART_RATE, person_id=1)], [68.0])
            self.assertEqual([s.value for s in repo.query_metrics(MetricType.HEART_RATE, person_id=2)], [81.0])
            self.assertEqual(len(repo.query_medical_records(person_id=1)), 0)
            self.assertEqual([r.title for r in repo.query_medical_records(person_id=2)], ["血压复查"])

    def test_person_data_and_records_are_isolated(self) -> None:
        tz = timezone(timedelta(hours=8))
        ts = datetime(2026, 12, 26, 8, 0, tzinfo=tz)
        end_dt = datetime(2026, 12, 26, 12, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as tmpdir:
            repo = HealthRepository(Path(tmpdir), env="real")
            repo.init_db()
            me = repo.get_default_person()
            mom = repo.add_person(name="妈妈", relation="parent", sex="female", birth_year=1968)

            repo.upsert_batch(
                HealthBatch(
                    person_id=me.id,
                    metrics=[
                        MetricSample(
                            metric_type=MetricType.HEART_RATE,
                            timestamp=ts,
                            value=70.0,
                            source="mi_fitness_cloud",
                            device_id="watch_me",
                        )
                    ],
                )
            )
            repo.upsert_batch(
                HealthBatch(
                    person_id=mom.id,
                    metrics=[
                        MetricSample(
                            metric_type=MetricType.HEART_RATE,
                            timestamp=ts,
                            value=82.0,
                            source="mi_fitness_cloud",
                            device_id="watch_me",
                        )
                    ],
                )
            )

            analyzer = HealthAnalyzer(repo, tz=tz)
            my_report = analyzer.build_report(days=7, end_time=end_dt, person_id=me.id)
            mom_report = analyzer.build_report(days=7, end_time=end_dt, person_id=mom.id)
            self.assertEqual(my_report.heart_rate.avg_bpm, 70.0)
            self.assertEqual(mom_report.heart_rate.avg_bpm, 82.0)

            my_rec = repo.add_medical_record(person_id=me.id, occurred_at=ts, title="年度体检")
            mom_rec = repo.add_medical_record(
                person_id=mom.id,
                occurred_at=ts,
                title="感冒就诊",
                diagnosis="上呼吸道感染",
                hospital="社区医院",
            )
            # 各自独立库均从 1 自增，传入 person_id 可无歧义操作，不传 person_id 命中多人时报错提醒
            self.assertEqual(my_rec.id, 1)
            self.assertEqual(mom_rec.id, 1)
            with self.assertRaises(ValueError):
                repo.get_medical_record(1)

            updated = repo.update_medical_record(
                mom_rec.id,
                person_id=mom.id,
                status="recovered",
                hospital="  市一院  ",
                notes=None,
            )
            self.assertEqual(updated.status, "recovered")
            self.assertEqual(updated.hospital, "市一院")
            self.assertEqual(updated.notes, "")

            with self.assertRaises(ValueError):
                repo.update_medical_record(mom_rec.id, person_id=mom.id, status="invalid_status")
            with self.assertRaises(ValueError):
                repo.update_medical_record(mom_rec.id, person_id=mom.id, title="   ")
            with self.assertRaises(PersonLookupError):
                repo.resolve_person("不存在的人")
            with self.assertRaises(PersonLookupError):
                repo.upsert_batch(
                    HealthBatch(
                        person_id=0,
                        metrics=[
                            MetricSample(
                                metric_type=MetricType.HEART_RATE,
                                timestamp=ts,
                                value=70.0,
                            )
                        ],
                    )
                )

    def test_person_update_delete_and_validation(self) -> None:
        tz = timezone(timedelta(hours=8))
        ts = datetime(2026, 12, 26, 8, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as tmpdir:
            repo = HealthRepository(Path(tmpdir), env="real")
            repo.init_db()
            me = repo.get_default_person()

            with self.assertRaises(ValueError):
                repo.delete_person(me.id)
            with self.assertRaises(ValueError):
                repo.add_person(name="太爷爷", birth_year=1850)
            with self.assertRaises(ValueError):
                repo.add_person(name="测试", relation="unknown")
            with self.assertRaises(ValueError):
                repo.add_person(name="测试", sex="unknown")

            mom = repo.add_person(name="妈妈", relation="parent", sex="female", birth_year=1968)
            kept = repo.update_person(mom.id, notes="常测血压")
            self.assertEqual(kept.birth_year, 1968)
            cleared = repo.update_person(mom.id, birth_year=None)
            self.assertIsNone(cleared.birth_year)

            num_person = repo.add_person(name="001", relation="other")
            self.assertEqual(repo.resolve_person("001").id, num_person.id)

            repo.upsert_batch(
                HealthBatch(
                    person_id=me.id,
                    sleep_sessions=[
                        SleepSession(
                            start_time=ts - timedelta(hours=7),
                            end_time=ts,
                            total_minutes=420,
                            source="mi_fitness_cloud",
                            stages=(
                                SleepStage(
                                    start_time=ts - timedelta(hours=7),
                                    end_time=ts - timedelta(hours=5),
                                    stage=SleepStageType.DEEP,
                                ),
                            ),
                        )
                    ],
                )
            )
            repo.add_medical_record(person_id=me.id, occurred_at=ts, title="年度体检")
            me_db = repo.person_db_path(me.id)

            repo.delete_person(me.id)
            self.assertIsNone(repo.get_person(me.id))
            self.assertFalse(me_db.exists())
            self.assertEqual(repo.get_table_counts()["sleep_stages"], 0)
            self.assertEqual(repo.get_table_counts()["medical_records"], 0)
            new_default = repo.get_default_person()
            self.assertEqual(new_default.id, mom.id)
            self.assertTrue(new_default.is_default)

    def test_sync_cursor_and_delete_by_source_clean_stages_per_person(self) -> None:
        tz = timezone(timedelta(hours=8))
        anchor = datetime(2026, 12, 26, 20, 0, tzinfo=tz)

        with tempfile.TemporaryDirectory() as tmpdir:
            repo = HealthRepository(Path(tmpdir), env="demo")
            repo.init_db()
            me = repo.get_default_person()
            child = repo.add_person(name="孩子", relation="child")
            service = SyncService(repo)

            first = service.run_once(
                DemoDataConnector(days=3, seed=7, tz=tz),
                until=anchor,
                full_refresh=True,
                person_id=me.id,
            )
            second = service.run_once(
                DemoDataConnector(days=3, seed=99, tz=tz),
                until=anchor,
                full_refresh=True,
                person_id=child.id,
            )
            self.assertEqual(first.status, "success")
            self.assertEqual(second.status, "success")
            self.assertGreater(repo.get_table_counts(person_id=me.id)["sleep_stages"], 0)
            self.assertGreater(repo.get_table_counts(person_id=child.id)["sleep_stages"], 0)
            self.assertIsNotNone(repo.get_last_cursor("demo_watch6", person_id=me.id))
            self.assertIsNotNone(repo.get_last_cursor("demo_watch6", person_id=child.id))

            removed = repo.delete_by_source(DemoDataConnector.source_name, person_id=child.id)
            self.assertGreater(removed, 0)
            self.assertEqual(repo.get_table_counts(person_id=child.id)["sleep_sessions"], 0)
            self.assertEqual(repo.get_table_counts(person_id=child.id)["sleep_stages"], 0)
            self.assertGreater(repo.get_table_counts(person_id=me.id)["sleep_sessions"], 0)
            self.assertGreater(repo.get_table_counts(person_id=me.id)["sleep_stages"], 0)

    def test_cli_env_isolation_demo_routing_and_record_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)

            def run_cli(*argv: str) -> tuple[int, str]:
                buf = io.StringIO()
                with redirect_stdout(buf):
                    code = cli.main(["--db", str(root), *argv])
                return code, buf.getvalue()

            self.assertEqual(run_cli("init-db")[0], 0)
            self.assertEqual(run_cli("--env", "demo", "person-add", "--name", "妈妈", "--relation", "parent")[0], 0)

            # 禁止把演示数据写入 real 环境
            code, out = run_cli("--env", "real", "seed-demo", "--days", "2")
            self.assertEqual(code, 1)
            self.assertIn("污染真实数据", out)

            # seed-demo 默认写入 demo 环境，且不同成员使用不同 seed 生成独立数据
            self.assertEqual(run_cli("seed-demo", "--days", "2")[0], 0)
            self.assertEqual(run_cli("--person", "妈妈", "seed-demo", "--days", "2")[0], 0)

            real_repo = HealthRepository(root, env="real")
            demo_repo = HealthRepository(root, env="demo")
            self.assertEqual(real_repo.get_table_counts()["metric_samples"], 0)
            self.assertEqual([p.name for p in real_repo.list_persons()], ["本人"])

            demo_me = demo_repo.resolve_person("本人")
            demo_mom = demo_repo.resolve_person("妈妈")
            me_hrs = [s.value for s in demo_repo.query_metrics(MetricType.HEART_RATE, person_id=demo_me.id)]
            mom_hrs = [s.value for s in demo_repo.query_metrics(MetricType.HEART_RATE, person_id=demo_mom.id)]
            self.assertTrue(me_hrs and mom_hrs)
            self.assertNotEqual(me_hrs, mom_hrs)

            # clear-demo 默认指向 demo 环境并按成员清理
            code, out = run_cli("--person", "妈妈", "clear-demo")
            self.assertEqual(code, 0)
            self.assertIn("妈妈", out)
            self.assertEqual(demo_repo.get_table_counts(person_id=demo_mom.id)["metric_samples"], 0)
            self.assertGreater(demo_repo.get_table_counts(person_id=demo_me.id)["metric_samples"], 0)

            self.assertEqual(run_cli("clear-demo", "--all-persons")[0], 0)
            self.assertEqual(demo_repo.get_table_counts()["metric_samples"], 0)

            # 真实环境成员与病例管理
            self.assertEqual(run_cli("person-add", "--name", "妈妈", "--relation", "parent")[0], 0)
            code, _ = run_cli(
                "--person",
                "妈妈",
                "record-add",
                "--title",
                "复查",
                "--date",
                "2026-12-20",
                "--department",
                "心内科",
            )
            self.assertEqual(code, 0)
            code, out = run_cli("--person", "妈妈", "record-list")
            self.assertEqual(code, 0)
            self.assertIn("心内科", out)

            real_mom = real_repo.resolve_person("妈妈")
            records = real_repo.query_medical_records(person_id=real_mom.id)
            self.assertEqual(len(records), 1)
            rid = str(records[0].id)

            # 指定 --person 本人 时找不到妈妈名下的病例
            code, _ = run_cli("--person", "本人", "record-delete", rid)
            self.assertEqual(code, 1)

            # 指定 --person 妈妈 时可正常删除
            self.assertEqual(run_cli("--person", "妈妈", "record-delete", rid)[0], 0)
            self.assertEqual(len(real_repo.query_medical_records(person_id=real_mom.id)), 0)


if __name__ == "__main__":
    unittest.main()
