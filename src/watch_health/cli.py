from __future__ import annotations

import argparse
import asyncio
import getpass
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from watch_health.analytics.summary import HealthAnalyzer, format_report_text
from watch_health.config import AppConfig
from watch_health.ingest.ble_hr import (
    HeartRateReading,
    scan_heart_rate_devices,
    stream_heart_rate,
)
from watch_health.ingest.demo import DemoDataConnector
from watch_health.ingest.mi_crypto import MiCloudError, MiHealthCloudClient, MiSessionToken
from watch_health.ingest.mi_fitness_cloud import MiFitnessCloudConnector
from watch_health.ingest.sync_service import SyncService
from watch_health.ingest.xiaomi_export import XiaomiExportConnector
from watch_health.models import (
    MEDICAL_STATUS_LABELS_ZH,
    MEDICAL_TYPE_LABELS_ZH,
    RELATION_LABELS_ZH,
    format_medical_status_zh,
    format_medical_type_zh,
    format_relation_zh,
    format_sex_zh,
)
from watch_health.storage.repository import (
    VALID_DATA_ENVS,
    HealthRepository,
    PersonLookupError,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="watch-health",
        description="小米 Watch 6 健康数据采集、记录、分析与本地网页看板 CLI",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=None,
        help="覆盖默认数据根目录或旧版数据库路径（默认读取 WATCH_HEALTH_DATA_DIR / data）",
    )
    parser.add_argument(
        "--env",
        choices=VALID_DATA_ENVS,
        default=None,
        help="数据环境：real（真实数据）或 demo（测试演示数据）；seed-demo / clear-demo 默认指向 demo",
    )
    parser.add_argument(
        "--person",
        type=str,
        default=None,
        help="家庭成员姓名或 ID，默认使用当前环境档案中的默认成员（本人）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init-db", help="初始化本地 SQLite 数据库表结构")

    sub.add_parser("person-list", help="列出家庭成员档案")

    person_add = sub.add_parser("person-add", help="新增家庭成员")
    person_add.add_argument("--name", required=True, help="家庭成员姓名")
    person_add.add_argument(
        "--relation",
        choices=tuple(RELATION_LABELS_ZH),
        default="other",
        help="与本人关系，默认 other",
    )
    person_add.add_argument(
        "--sex",
        choices=("", "male", "female", "other"),
        default="",
        help="性别，可选 male / female / other",
    )
    person_add.add_argument("--birth-year", type=int, default=None, help="出生年份")
    person_add.add_argument("--notes", type=str, default="", help="备注")
    person_add.add_argument("--default", action="store_true", help="设为默认家庭成员")

    person_del = sub.add_parser("person-delete", help="删除家庭成员及其健康数据和病例")
    person_del.add_argument("target", help="要删除的家庭成员姓名或 ID")

    record_add = sub.add_parser("record-add", help="为指定家庭成员新增病例记录")
    record_add.add_argument("--title", required=True, help="病例标题，如 感冒就诊")
    record_add.add_argument("--date", required=True, help="就诊或发病日期，格式 YYYY-MM-DD")
    record_add.add_argument(
        "--type",
        dest="record_type",
        choices=tuple(MEDICAL_TYPE_LABELS_ZH),
        default="visit",
        help="记录类型，默认 visit",
    )
    record_add.add_argument("--hospital", default="", help="医院")
    record_add.add_argument("--department", default="", help="科室")
    record_add.add_argument("--doctor", default="", help="医生")
    record_add.add_argument("--complaint", default="", help="主诉 / 症状")
    record_add.add_argument("--diagnosis", default="", help="诊断")
    record_add.add_argument("--treatment", default="", help="处理 / 治疗")
    record_add.add_argument("--medications", default="", help="用药")
    record_add.add_argument(
        "--status",
        choices=tuple(MEDICAL_STATUS_LABELS_ZH),
        default="ongoing",
        help="病程状态，默认 ongoing",
    )
    record_add.add_argument("--notes", default="", help="备注")

    record_list = sub.add_parser("record-list", help="列出病例记录")
    record_list.add_argument(
        "--status",
        choices=tuple(MEDICAL_STATUS_LABELS_ZH),
        default=None,
        help="按病程状态筛选",
    )
    record_list.add_argument(
        "--all-persons",
        action="store_true",
        help="列出全部家庭成员的病例，默认只看 --person 指定成员",
    )

    record_del = sub.add_parser("record-delete", help="按 ID 删除一条病例记录")
    record_del.add_argument("record_id", type=int, help="病例记录 ID")

    demo_p = sub.add_parser("seed-demo", help="写入演示健康数据（睡眠/心率/血氧/压力/运动）")
    demo_p.add_argument("--days", type=int, default=14, help="生成天数，默认 14 天")

    clear_demo_p = sub.add_parser("clear-demo", help="清理数据库中的演示数据（demo_watch6），保留真实数据")
    clear_demo_p.add_argument(
        "--all-persons",
        action="store_true",
        help="清理全部家庭成员的演示数据，默认只清理 --person 指定成员",
    )

    login_p = sub.add_parser("mi-login", help="交互式配置小米账号 userId / passToken 并校验云端登录态")
    login_p.add_argument("--region", type=str, default=None, help="小米账号地区，国内默认 cn")

    sub.add_parser("mi-doctor", help="诊断小米运动健康云端鉴权与接口连通性")

    imp_p = sub.add_parser("import-export", help="导入小米账号隐私中心导出的 CSV/ZIP 或目录")
    imp_p.add_argument("path", type=Path, help="导出包路径（.zip / .csv / 解压目录）")

    sync_p = sub.add_parser("sync", help="执行一次增量同步")
    sync_p.add_argument(
        "--source",
        choices=("mi_fitness_cloud", "demo"),
        default="mi_fitness_cloud",
        help="数据源类型，默认 mi_fitness_cloud",
    )
    sync_p.add_argument("--days", type=int, default=None, help="首次同步或全量刷新时回溯天数，默认 14 天")
    sync_p.add_argument("--full", action="store_true", help="忽略上次增量游标，按回溯天数重新拉取")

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
    ble_p.add_argument("--address", type=str, default=None, help="指定蓝牙设备地址（Windows 为 MAC 地址，macOS 为 CoreBluetooth UUID）")
    ble_p.add_argument("--name", type=str, default=None, help="按设备名称关键词匹配（如 Watch）")
    ble_p.add_argument("--timeout", type=float, default=8.0, help="自动发现超时秒数，默认 8.0 秒")
    ble_p.add_argument("--duration", type=float, default=None, help="采集时长（秒），不设则持续运行直到 Ctrl+C")
    ble_p.add_argument("--no-save", action="store_true", help="仅终端打印实时心率，不写入数据库")

    return parser


def _resolve_command_env(args: argparse.Namespace, config: AppConfig) -> str:
    is_demo_write = args.command == "seed-demo" or (
        args.command in {"sync", "schedule"} and getattr(args, "source", None) == "demo"
    )
    if is_demo_write:
        if args.env == "real":
            raise ValueError("为防止测试数据污染真实数据，演示数据请使用 --env demo（默认即为 demo 环境）。")
        return "demo"
    if args.command == "clear-demo":
        return args.env or "demo"
    return args.env or config.data_env


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = AppConfig.from_env()
    try:
        effective_env = _resolve_command_env(args, config)
    except ValueError as exc:
        print(str(exc))
        return 1

    storage_root = args.db or (
        config.db_path if config.data_dir == config.db_path.parent else config.data_dir
    )
    repo = HealthRepository(storage_root, env=effective_env)

    if args.command == "init-db":
        repo.init_db()
        print(f"数据库初始化完成 [{repo.env}]: {repo.env_dir}")
        return 0

    repo.init_db()
    sync_service = SyncService(repo)

    try:
        current_person = repo.resolve_person(args.person)
    except PersonLookupError as exc:
        print(str(exc))
        return 1

    if args.command == "person-list":
        persons = repo.list_persons()
        env_label = "测试环境" if repo.env == "demo" else "真实环境"
        print(f"[{env_label}] 共 {len(persons)} 位家庭成员（目录：{repo.env_dir}）：")
        for person in persons:
            default_tag = " [默认]" if person.is_default else ""
            birth = str(person.birth_year) if person.birth_year else "-"
            p_file = repo.person_db_path(person.id).name
            print(
                f"  {person.id}. {person.display_name}{default_tag} | "
                f"关系: {format_relation_zh(person.relation)} | "
                f"性别: {format_sex_zh(person.sex)} | 出生年: {birth} | 数据文件: persons/{p_file}"
            )
        return 0

    if args.command == "person-add":
        try:
            person = repo.add_person(
                name=args.name,
                relation=args.relation,
                sex=args.sex,
                birth_year=args.birth_year,
                notes=args.notes,
                make_default=args.default,
            )
        except ValueError as exc:
            print(str(exc))
            return 1
        print(f"已添加家庭成员：{person.id} {person.display_name}")
        return 0

    if args.command == "person-delete":
        try:
            target = repo.resolve_person(args.target)
            repo.delete_person(target.id)
        except (PersonLookupError, ValueError) as exc:
            print(str(exc))
            return 1
        print(f"已删除家庭成员：{target.display_name}")
        return 0

    if args.command == "record-add":
        try:
            occurred = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=config.local_tz)
            record = repo.add_medical_record(
                person_id=current_person.id,
                occurred_at=occurred,
                title=args.title,
                record_type=args.record_type,
                hospital=args.hospital,
                department=args.department,
                doctor=args.doctor,
                chief_complaint=args.complaint,
                diagnosis=args.diagnosis,
                treatment=args.treatment,
                medications=args.medications,
                status=args.status,
                notes=args.notes,
            )
        except ValueError as exc:
            print(f"病例写入失败: {exc}")
            return 1
        print(
            f"已为 {current_person.display_name} 新增病例 #{record.id}："
            f"{record.title}（{record.occurred_at:%Y-%m-%d}）"
        )
        return 0

    if args.command == "record-list":
        person_id = None if args.all_persons else current_person.id
        records = repo.query_medical_records(
            person_id=person_id, status=args.status, tz=config.local_tz
        )
        if not records:
            print("暂无病例记录。")
            return 0
        person_names = {p.id: p.display_name for p in repo.list_persons()}
        print(f"共 {len(records)} 条病例记录：")
        for record in records:
            owner = person_names.get(record.person_id, str(record.person_id))
            print(
                f"  #{record.id} [{record.occurred_at:%Y-%m-%d}] {owner} | "
                f"{format_medical_type_zh(record.record_type)} | {record.title} | "
                f"{format_medical_status_zh(record.status)}"
            )
            if record.diagnosis:
                print(f"      诊断: {record.diagnosis}")
            if record.hospital or record.department:
                location = " ".join(part for part in (record.hospital, record.department) if part)
                print(f"      医院/科室: {location}")
        return 0

    if args.command == "record-delete":
        target_person_id = current_person.id if args.person is not None else None
        try:
            record = repo.get_medical_record(
                args.record_id, tz=config.local_tz, person_id=target_person_id
            )
        except ValueError as exc:
            print(str(exc))
            return 1
        if record is None:
            if args.person is not None:
                print(
                    f"在 {current_person.display_name} 名下找不到病例记录 ID：{args.record_id}"
                )
            else:
                print(f"找不到病例记录 ID：{args.record_id}")
            return 1
        repo.delete_medical_record(args.record_id, person_id=record.person_id)
        print(f"已删除病例 #{args.record_id}：{record.title}")
        return 0

    if args.command == "seed-demo":
        connector = DemoDataConnector(
            days=args.days,
            seed=42 + current_person.id * 101,
            tz=config.local_tz,
        )
        res = sync_service.run_once(connector, full_refresh=True, person_id=current_person.id)
        print(f"[{res.status}] [{repo.env}] {res.message} -> {repo.person_db_path(current_person.id)}")
        return 0 if res.status == "success" else 1

    if args.command == "clear-demo":
        person_id = None if args.all_persons else current_person.id
        removed = repo.delete_by_source(DemoDataConnector.source_name, person_id=person_id)
        scope = "全部家庭成员" if args.all_persons else current_person.display_name
        print(f"[{repo.env}] 已清理 {scope} 的演示数据，共移除 {removed} 条记录。")
        return 0

    if args.command == "mi-login":
        region = (args.region or config.mi_region or "cn").strip().lower()
        print("请从浏览器登录 https://account.xiaomi.com -> F12 -> Application -> Cookies 获取以下字段：")
        user_id = input("请输入小米 userId: ").strip()
        pass_token = getpass.getpass("请输入 passToken（输入时隐藏）: ").strip()
        if not user_id or not pass_token:
            print("userId 和 passToken 均不能为空。")
            return 1
        session = MiSessionToken(user_id=user_id, pass_token=pass_token, region=region)
        client = MiHealthCloudClient(session=session, token_path=config.mi_token_path)
        try:
            saved = client.authenticate()
        except MiCloudError as exc:
            print(f"鉴权失败: {exc}")
            return 1
        print(
            f"登录校验成功！会话已加密缓存至本地 {config.mi_token_path}（地区: {saved.region}）。\n"
            "接下来可运行 `watch-health mi-doctor` 检查接口，或直接运行 `watch-health sync` 同步数据。"
        )
        return 0

    if args.command == "mi-doctor":
        connector = MiFitnessCloudConnector(config)
        diag = connector.doctor()
        status = "OK" if diag.ok else "FAIL"
        print(
            f"[{status}] 地区: {diag.region} | 网关: {diag.host or '-'} | "
            f"账号: {diag.user_id_masked} | 鉴权: {'通过' if diag.auth_ok else '未通过'}"
        )
        print(f"详情: {diag.message}")
        return 0 if diag.ok else 1

    if args.command == "import-export":
        connector = XiaomiExportConnector(args.path, device_id=config.device_name)
        res = sync_service.run_once(connector, full_refresh=True, person_id=current_person.id)
        print(f"[{res.status}] {res.message}")
        return 0 if res.status == "success" else 1

    if args.command == "sync":
        if args.source == "mi_fitness_cloud" and not current_person.is_default:
            print(
                f"提示：小米云端同步使用本地共享登录态（{config.mi_token_path}），"
                f"本次拉取的数据将写入 {current_person.display_name} 名下。"
            )
        lookback = args.days or config.mi_sync_days
        connector = (
            DemoDataConnector(
                days=lookback,
                seed=42 + current_person.id * 101,
                tz=config.local_tz,
            )
            if args.source == "demo"
            else MiFitnessCloudConnector(config, default_lookback_days=lookback)
        )
        res = sync_service.run_once(
            connector, full_refresh=args.full, person_id=current_person.id
        )
        print(f"[{res.status}] [{repo.env}] {res.message}")
        return 0 if res.status == "success" else 1

    if args.command == "schedule":
        if args.source == "mi_fitness_cloud" and not current_person.is_default:
            print(
                f"提示：小米云端同步使用本地共享登录态（{config.mi_token_path}），"
                f"本次定期同步数据将写入 {current_person.display_name} 名下。"
            )
        interval = args.interval_minutes or config.sync_interval_minutes
        connector = (
            DemoDataConnector(
                days=1,
                seed=42 + current_person.id * 101,
                tz=config.local_tz,
            )
            if args.source == "demo"
            else MiFitnessCloudConnector(config, default_lookback_days=config.mi_sync_days)
        )
        results = sync_service.run_periodic(
            connector,
            interval_minutes=interval,
            max_runs=args.max_runs,
            person_id=current_person.id,
        )
        for idx, res in enumerate(results, start=1):
            print(f"第 {idx} 次同步 [{res.status}] {res.message}")
        return 0 if all(r.status == "success" for r in results) else 1

    if args.command == "summary":
        analyzer = HealthAnalyzer(repo, tz=config.local_tz)
        report = analyzer.build_report(days=args.days, person_id=current_person.id)
        print(format_report_text(report, person_name=current_person.display_name))
        records = repo.query_medical_records(person_id=current_person.id, tz=config.local_tz)
        ongoing = [r for r in records if r.status != "recovered"]
        if ongoing:
            print(f"[病例] 未康复/随访中 {len(ongoing)} 条，最近：{ongoing[0].title}（{ongoing[0].occurred_at:%Y-%m-%d}）")
        elif records:
            print(f"[病例] 共 {len(records)} 条，当前无进行中病程。")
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
        child_env = {**os.environ, "WATCH_HEALTH_ENV": effective_env}
        if args.db is not None:
            if args.db.suffix == ".db":
                child_env["WATCH_HEALTH_DB_PATH"] = str(args.db)
                child_env["WATCH_HEALTH_DATA_DIR"] = str(args.db.parent)
            else:
                child_env["WATCH_HEALTH_DATA_DIR"] = str(args.db)
        try:
            return subprocess.call(cmd, env=child_env)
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
                    person_id=current_person.id,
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
