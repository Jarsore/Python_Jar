"""SQLite 数据库表结构定义（按环境与家庭成员分库，无外键约束）。"""

REGISTRY_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS persons (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        relation TEXT NOT NULL DEFAULT 'other',
        sex TEXT NOT NULL DEFAULT '',
        birth_year INTEGER,
        notes TEXT NOT NULL DEFAULT '',
        is_default INTEGER NOT NULL DEFAULT 0,
        created_ts INTEGER NOT NULL
    );
    """,
    """
    CREATE UNIQUE INDEX IF NOT EXISTS idx_persons_name
    ON persons(name);
    """,
)

PERSON_SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS metric_samples (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
        metric_type TEXT NOT NULL,
        ts INTEGER NOT NULL,
        value REAL NOT NULL,
        unit TEXT NOT NULL,
        source TEXT NOT NULL,
        device_id TEXT NOT NULL,
        raw_json TEXT,
        UNIQUE(person_id, metric_type, ts, source, device_id)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_metric_samples_person_type_ts
    ON metric_samples(person_id, metric_type, ts);
    """,
    """
    CREATE TABLE IF NOT EXISTS sleep_sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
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
        UNIQUE(person_id, start_ts, end_ts, source, device_id)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sleep_sessions_person_end_ts
    ON sleep_sessions(person_id, end_ts);
    """,
    """
    CREATE TABLE IF NOT EXISTS sleep_stages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id INTEGER NOT NULL,
        start_ts INTEGER NOT NULL,
        end_ts INTEGER NOT NULL,
        stage TEXT NOT NULL,
        UNIQUE(session_id, start_ts, end_ts)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS workouts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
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
        UNIQUE(person_id, start_ts, workout_type, source, device_id)
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_workouts_person_start_ts
    ON workouts(person_id, start_ts);
    """,
    """
    CREATE TABLE IF NOT EXISTS sync_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        person_id INTEGER NOT NULL,
        source TEXT NOT NULL,
        started_ts INTEGER NOT NULL,
        finished_ts INTEGER,
        status TEXT NOT NULL,
        records_ingested INTEGER NOT NULL DEFAULT 0,
        cursor_ts INTEGER,
        message TEXT NOT NULL DEFAULT ''
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sync_runs_person_source_started
    ON sync_runs(person_id, source, started_ts DESC);
    """,
    """
    CREATE TABLE IF NOT EXISTS medical_records (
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
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_medical_records_person_occurred
    ON medical_records(person_id, occurred_ts DESC);
    """,
)

SCHEMA_STATEMENTS: tuple[str, ...] = REGISTRY_SCHEMA_STATEMENTS + PERSON_SCHEMA_STATEMENTS
