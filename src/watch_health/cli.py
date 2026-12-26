from __future__ import annotations

import argparse
import asyncio
import subprocess
import sys
from pathlib import Path

from watch_health.analytics.summary import HealthAnalyzer, format_report_text
from watch_health.config import AppConfig
from watch_health.ingest.ble_hr import (
    HeartRateReading,
    scan_heart_rate_devices,
    stream_heart_rate,
)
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

    scan_p = sub.add_parser("ble-scan", help="扫描附近开启蓝牙心率广播 (0x180D) 的设备")
    scan_p.add_argument("--timeout", type=float, default=6.0, help="扫描秒数，默认 6.0 秒")
    scan_p.add_argument("--all", action="store_true", dest="show_all", help="显示附近所有 BLE 设备")

    ble_p = sub.add_parser("ble-hr", help="实时订阅手表心率广播 (0x2A37) 并写入本地数据库")
    ble_p.add_argument("--address", type=str, default=None, help="指定蓝牙设备 MAC 地址")
    ble_p.add_argument("--name", type=str, default=None, help="按设备名称关键词匹配（如 Watch）")
    ble_p.add_argument("--timeout", type=float, default=8.0, help="自动发现超时秒数，默认 8.0 秒")
    ble_p.add_argument("--duration", type=float, default=None, help="采集时长（秒），不设则持续运行直到 Ctrl+C")
    ble_p.add_argument("--no-save", action="store_true", help="仅终端打印实时心率，不写入数据库")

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

    if args.command == "ble-scan":
        try:
            devices = asyncio.run(
                scan_heart_rate_devices(timeout=args.timeout, show_all=args.show_all)
            )
        except Exception as exc:
            print(f"BLE 扫描失败: {exc}")
            return 1
        if not devices:
            print("未扫描到心率广播设备。请确认手表已开启“心率广播”，或加 `--all` 查看附近全部 BLE 设备。")
            return 0
        print(f"发现 {len(devices)} 个设备：")
        for idx, dev in enumerate(devices, start=1):
            hr_tag = "[0x180D 心率广播]" if dev.has_hr_service else "[普通 BLE]"
            rssi_str = f"{dev.rssi} dBm" if dev.rssi is not None else "-"
            print(f"  {idx}. {dev.name} | {dev.address} | RSSI: {rssi_str} | {hr_tag}")
        return 0

    if args.command == "ble-hr":
        target_repo = None if args.no_save else repo
        contact_zh = {
            "detected": "已佩戴",
            "not_detected": "未检测到佩戴",
            "unsupported": "未知",
        }

        def _print_reading(local_dt, reading: HeartRateReading) -> None:
            rr_text = f" | RR: {list(reading.rr_intervals_ms)} ms" if reading.rr_intervals_ms else ""
            saved_tag = "" if args.no_save else " [已入库]"
            print(
                f"[{local_dt:%H:%M:%S}] 实时心率: {reading.bpm:>3d} bpm | "
                f"佩戴: {contact_zh.get(reading.contact_status, reading.contact_status)}{rr_text}{saved_tag}",
                flush=True,
            )

        print("正在连接蓝牙心率广播设备（按 Ctrl+C 停止）...")
        try:
            total = asyncio.run(
                stream_heart_rate(
                    repository=target_repo,
                    address=args.address,
                    name_filter=args.name,
                    scan_timeout=args.timeout,
                    duration_seconds=args.duration,
                    tz=config.local_tz,
                    on_reading=_print_reading,
                )
            )
            print(f"采集结束，共收到 {total} 条实时心率。")
            return 0
        except KeyboardInterrupt:
            print("\n已手动停止蓝牙心率接收。")
            return 0
        except Exception as exc:
            print(f"蓝牙心率接收失败: {exc}")
            return 1

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
