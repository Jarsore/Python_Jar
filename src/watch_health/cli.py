from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

from watch_health.analytics.summary import HealthAnalyzer, format_report_text
from watch_health.config import AppConfig
from watch_health.ingest.demo import DemoDataConnector
from watch_health.ingest.mi_fitness_cloud import MiFitnessCloudConnector
from watch_health.ingest.sync_service import SyncService
from watch_health.ingest.xiaomi_export import XiaomiExportConnector
from watch_health.storage.repository import HealthRepository


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="watch-health",
        description="小米 Watch 6 健康数据采集、记录、分析与本地网页看板 CLI",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="覆盖默认 SQLite 数据库路径（默认读取 WATCH_HEALTH_DB_PATH 或 data/health.db）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="初始化本地 SQLite 数据库表结构")

    demo_p = sub.add_parser("seed-demo", help="写入演示健康数据（睡眠/心率/血氧/压力/运动）")
    demo_p.add_argument("--days", type=int, default=14, help="生成天数，默认 14 天")

    imp_p = sub.add_parser("import-export", help="导入小米账号隐私中心导出的 CSV/ZIP 或目录")
    imp_p.add_argument("path", type=Path, help="导出包路径（.zip / .csv / 解压目录）")

    sync_p = sub.add_parser("sync", help="执行一次增量同步")
    sync_p.add_argument(
        "--source",
        choices=("mi_fitness_cloud", "demo"),
        default="mi_fitness_cloud",
        help="数据源类型，默认 mi_fitness_cloud",
    )

    sched_p = sub.add_parser("schedule", help="按固定周期持续执行定期同步")
    sched_p.add_argument(
        "--source",
        choices=("mi_fitness_cloud", "demo"),
        default="mi_fitness_cloud",
        help="数据源类型",
    )
    sched_p.add_argument(
        "--interval-minutes",
        type=int,
        default=None,
        help="同步周期（分钟），默认读取 WATCH_HEALTH_SYNC_INTERVAL_MINUTES",
    )
    sched_p.add_argument(
        "--max-runs",
        type=int,
        default=None,
        help="最多运行次数（不设则持续运行）",
    )

    sum_p = sub.add_parser("summary", help="在终端输出最近 N 天的健康分析摘要")
    sum_p.add_argument("--days", type=int, default=7, help="统计天数，默认 7 天")

    dash_p = sub.add_parser("dashboard", help="启动本地 Streamlit 健康网页看板")
    dash_p.add_argument("--port", type=int, default=8501, help="监听端口，默认 8501")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = AppConfig.from_env()
    db_path = args.db or config.db_path
    repo = HealthRepository(db_path)

    if args.command == "init-db":
        repo.init_db()
        print(f"数据库初始化完成: {db_path}")
        return 0

    repo.init_db()
    sync_service = SyncService(repo)

    if args.command == "seed-demo":
        connector = DemoDataConnector(days=args.days, tz=config.local_tz)
        res = sync_service.run_once(connector, full_refresh=True)
        print(f"[{res.status}] {res.message} -> {db_path}")
        return 0 if res.status == "success" else 1

    if args.command == "import-export":
        connector = XiaomiExportConnector(args.path, device_id=config.device_name)
        res = sync_service.run_once(connector, full_refresh=True)
        print(f"[{res.status}] {res.message}")
        return 0 if res.status == "success" else 1

    if args.command == "sync":
        connector = (
            DemoDataConnector(days=1, tz=config.local_tz)
            if args.source == "demo"
            else MiFitnessCloudConnector(config)
        )
        res = sync_service.run_once(connector)
        print(f"[{res.status}] {res.message}")
        return 0 if res.status == "success" else 1

    if args.command == "schedule":
        interval = args.interval_minutes or config.sync_interval_minutes
        connector = (
            DemoDataConnector(days=1, tz=config.local_tz)
            if args.source == "demo"
            else MiFitnessCloudConnector(config)
        )
        results = sync_service.run_periodic(
            connector, interval_minutes=interval, max_runs=args.max_runs
        )
        for idx, res in enumerate(results, start=1):
            print(f"第 {idx} 次同步 [{res.status}] {res.message}")
        return 0 if all(r.status == "success" for r in results) else 1

    if args.command == "summary":
        analyzer = HealthAnalyzer(repo, tz=config.local_tz)
        report = analyzer.build_report(days=args.days)
        print(format_report_text(report))
        return 0

    if args.command == "dashboard":
        app_file = Path(__file__).resolve().parent / "dashboard" / "app.py"
        cmd = [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            str(app_file),
            "--server.port",
            str(args.port),
            "--browser.gatherUsageStats",
            "false",
        ]
        try:
            return subprocess.call(cmd)
        except FileNotFoundError:
            print("未安装 streamlit，请先运行: pip install -e \".[dashboard]\"")
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
