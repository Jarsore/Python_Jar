"""SQLite 数据库表结构定义。"""

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS metric_samples (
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
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_metric_samples_type_ts
    ON metric_samples(metric_type, ts);
    """,
    """
    CREATE TABLE IF NOT EXISTS sleep_sessions (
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
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_sleep_sessions_end_ts
    ON sleep_sessions(end_ts);
    """,
    """
    CREATE TABLE IF NOT EXISTS sleep_stages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        session_id INTEGER NOT NULL REFERENCES sleep_sessions(id) ON DELETE CASCADE,
        start_ts INTEGER NOT NULL,
        end_ts INTEGER NOT NULL,
        stage TEXT NOT NULL,
        UNIQUE(session_id, start_ts, end_ts)
    );
    """,
    """
    CREATE TABLE IF NOT EXISTS workouts (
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
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_workouts_start_ts
    ON workouts(start_ts);
    """,
    """
    CREATE TABLE IF NOT EXISTS sync_runs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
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
    CREATE INDEX IF NOT EXISTS idx_sync_runs_source_started
    ON sync_runs(source, started_ts DESC);
    """,
)
