from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import timedelta, timezone
from pathlib import Path


def _load_dotenv(env_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


@dataclass(frozen=True, slots=True)
class AppConfig:
    """项目运行配置，优先读取系统环境变量，其次读取根目录 .env。"""

    db_path: Path = Path("data/health.db")
    data_dir: Path = Path("data")
    data_env: str = "real"
    raw_dir: Path = Path("data/raw")
    device_name: str = "Xiaomi Watch 6"
    phone_model: str = "Xiaomi / Android Phone"
    timezone_offset_hours: int = 8
    sync_interval_minutes: int = 60
    mi_region: str = "cn"
    mi_account: str | None = None
    mi_user_id: str | None = None
    mi_pass_token: str | None = None
    mi_sync_days: int = 14
    mi_token_path: Path = Path("data/.mi_token.json")

    @property
    def local_tz(self) -> timezone:
        return timezone(timedelta(hours=self.timezone_offset_hours))

    @classmethod
    def from_env(cls, project_root: Path | None = None) -> "AppConfig":
        root = project_root or Path.cwd()
        dotenv = _load_dotenv(root / ".env")

        def get_str(key: str, default: str) -> str:
            return os.environ.get(key, dotenv.get(key, default))

        def get_opt(key: str) -> str | None:
            val = os.environ.get(key, dotenv.get(key, "")).strip()
            return val or None

        def resolve_path(raw: str) -> Path:
            p = Path(raw)
            return p if p.is_absolute() else (root / p)

        db_path = resolve_path(get_str("WATCH_HEALTH_DB_PATH", "data/health.db"))
        raw_data_dir = get_opt("WATCH_HEALTH_DATA_DIR")
        data_dir = resolve_path(raw_data_dir) if raw_data_dir else db_path.parent
        raw_env = get_str("WATCH_HEALTH_ENV", "real").strip().lower()
        data_env = raw_env if raw_env in {"real", "demo"} else "real"

        return cls(
            db_path=db_path,
            data_dir=data_dir,
            data_env=data_env,
            raw_dir=resolve_path(get_str("WATCH_HEALTH_RAW_DIR", "data/raw")),
            device_name=get_str("WATCH_HEALTH_DEVICE_NAME", "Xiaomi Watch 6"),
            phone_model=get_str("WATCH_HEALTH_PHONE_MODEL", "Xiaomi / Android Phone"),
            timezone_offset_hours=int(get_str("WATCH_HEALTH_TZ_OFFSET", "8")),
            sync_interval_minutes=int(get_str("WATCH_HEALTH_SYNC_INTERVAL_MINUTES", "60")),
            mi_region=get_str("MI_FITNESS_REGION", "cn"),
            mi_account=get_opt("MI_FITNESS_ACCOUNT"),
            mi_user_id=get_opt("MI_FITNESS_USER_ID"),
            mi_pass_token=get_opt("MI_FITNESS_PASS_TOKEN"),
            mi_sync_days=int(get_str("MI_FITNESS_SYNC_DAYS", "14")),
            mi_token_path=resolve_path(get_str("MI_FITNESS_TOKEN_PATH", "data/.mi_token.json")),
        )
